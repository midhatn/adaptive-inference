# SPDX-License-Identifier: Apache-2.0
"""Linux/POSIX process-group containment, pidfd tracking, and PID-reuse guards.

Linux primitive references (no external code copied):
- pidfd_open(2) & pidfd_send_signal(2):
  https://man7.org/linux/man-pages/man2/pidfd_open.2.html
  https://docs.python.org/3/library/os.html#os.pidfd_open
  https://docs.python.org/3/library/signal.html#signal.pidfd_send_signal
- proc_pid_stat(5) (/proc/<pid>/stat field 22 starttime in clock ticks):
  https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html
- prctl(2) PR_SET_PDEATHSIG (1) & setpgid(2):
  https://man7.org/linux/man-pages/man2/prctl.2.html
  https://man7.org/linux/man-pages/man2/setpgid.2.html
- setrlimit(2) RLIMIT_AS:
  https://man7.org/linux/man-pages/man2/getrlimit.2.html
- cgroups(7) v2 (/sys/fs/cgroup & /proc/<pid>/cgroup):
  https://man7.org/linux/man-pages/man7/cgroups.7.html

This module imports cleanly on Windows and macOS; real Linux syscalls are gated
explicitly at call time unless mocked/injected via PosixOps for portable tests.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import errno
import ipaddress
import math
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable

try:
    import psutil as _psutil
except ImportError:  # pragma: no cover - optional only outside declared deps
    _psutil = None

PR_SET_PDEATHSIG = 1
_TCP_LISTEN_STATE = 0x0A
_SIGTERM = getattr(signal, "SIGTERM", 15)
_SIGKILL = getattr(signal, "SIGKILL", 9)


class UnsupportedPlatformError(RuntimeError):
    """Raised when Linux-only process containment syscalls are called off-Linux."""


class PidReuseError(RuntimeError):
    """Raised when /proc/<pid>/stat starttime no longer matches the owned handle."""


class ProcessContainmentError(RuntimeError):
    """Raised when child PGID/pidfd/cgroup containment cannot be established."""


@dataclass(frozen=True, slots=True)
class ProcStat:
    """Parsed subset of Linux /proc/<pid>/stat."""

    pid: int
    comm: str
    state: str
    ppid: int
    pgid: int
    session: int
    utime_ticks: int
    stime_ticks: int
    starttime_ticks: int


def parse_proc_stat(raw: str) -> ProcStat:
    """Parse /proc/<pid>/stat safely even when comm contains spaces or ')'.

    In proc(5), field 2 is `(comm)` and may contain whitespace and closing
    parentheses. Splitting after the last `')'` yields fields starting at
    field 3 (`state` at index 0), placing field 22 (`starttime`) at index 19.
    """
    if not isinstance(raw, str):
        raise ValueError("proc stat payload must be a string")
    lparen = raw.find("(")
    rparen = raw.rfind(")")
    if lparen <= 0 or rparen <= lparen:
        raise ValueError("Malformed /proc/<pid>/stat header")
    pid = int(raw[:lparen].strip())
    comm = raw[lparen + 1 : rparen]
    fields = raw[rparen + 1 :].split()
    if len(fields) < 20:
        raise ValueError(f"Expected at least 20 trailing /proc/<pid>/stat fields, got {len(fields)}")
    starttime_ticks = int(fields[19])
    if pid <= 0 or starttime_ticks < 0:
        raise ValueError("Invalid pid or starttime in /proc/<pid>/stat")
    return ProcStat(
        pid=pid,
        comm=comm,
        state=fields[0],
        ppid=int(fields[1]),
        pgid=int(fields[2]),
        session=int(fields[3]),
        utime_ticks=int(fields[11]),
        stime_ticks=int(fields[12]),
        starttime_ticks=starttime_ticks,
    )


def read_proc_stat(pid: int, *, proc_root: Path | str = Path("/proc")) -> ProcStat:
    """Read and parse /proc/<pid>/stat for a numeric PID."""
    pid_int = int(pid)
    if pid_int <= 0:
        raise ValueError("PID must be positive")
    stat_path = Path(proc_root) / str(pid_int) / "stat"
    return parse_proc_stat(stat_path.read_text(encoding="utf-8", errors="replace"))


def read_proc_cgroup(pid: int, *, proc_root: Path | str = Path("/proc")) -> str | None:
    """Read the cgroup v2 relative path from /proc/<pid>/cgroup."""
    pid_int = int(pid)
    if pid_int <= 0:
        raise ValueError("PID must be positive")
    cgroup_path = Path(proc_root) / str(pid_int) / "cgroup"
    raw = cgroup_path.read_text(encoding="utf-8", errors="replace")
    fallback: str | None = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        hier_id, controllers, rel = parts
        if hier_id == "0" and controllers == "":
            return rel
        if fallback is None:
            fallback = rel
    return fallback


def _resolve_cgroup_dir(cgroup_rel_path: str, cgroup_root: Path) -> Path:
    root_resolved = cgroup_root.resolve()
    rel = (cgroup_rel_path or "").strip()
    if rel in ("", "/"):
        return root_resolved
    candidate = (root_resolved / rel.lstrip("/")).resolve()
    if candidate != root_resolved and not candidate.is_relative_to(root_resolved):
        raise ValueError(f"Cgroup path {cgroup_rel_path!r} escapes cgroup root")
    return candidate


def list_cgroup_pids(
    cgroup_rel_path: str = "",
    *,
    cgroup_root: Path | str = Path("/sys/fs/cgroup"),
    recursive: bool = True,
) -> set[int]:
    """Enumerate PIDs listed in cgroup v2 cgroup.procs (optionally recursive)."""
    target_dir = _resolve_cgroup_dir(cgroup_rel_path, Path(cgroup_root))
    if not target_dir.is_dir():
        return set()
    pids: set[int] = set()

    def _read_procs_file(procs_file: Path) -> None:
        try:
            text = procs_file.read_text(encoding="utf-8", errors="replace")
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            return
        for token in text.split():
            if token.isdigit():
                val = int(token)
                if val > 0:
                    pids.add(val)

    if not recursive:
        _read_procs_file(target_dir / "cgroup.procs")
        return pids

    for root, _dirs, files in os.walk(target_dir, followlinks=False):
        if "cgroup.procs" in files:
            _read_procs_file(Path(root) / "cgroup.procs")
    return pids


def list_pgid_pids(
    pgid: int,
    *,
    proc_root: Path | str = Path("/proc"),
    include_zombies: bool = False,
) -> set[int]:
    """Enumerate live PIDs whose process group matches `pgid`."""
    pgid_int = int(pgid)
    if pgid_int <= 0:
        raise ValueError("PGID must be positive")
    root = Path(proc_root)
    if not root.is_dir():
        return set()
    matched: set[int] = set()
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            st = parse_proc_stat((entry / "stat").read_text(encoding="utf-8", errors="replace"))
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
            continue
        if st.pgid == pgid_int and (include_zombies or st.state != "Z"):
            matched.add(st.pid)
    return matched


def list_descendant_pids_and_pgids(
    root_pids: Iterable[int],
    *,
    proc_root: Path | str = Path("/proc"),
    include_zombies: bool = False,
) -> tuple[set[int], set[int]]:
    """Walk `/proc/*/stat` PPIDs via BFS from `root_pids` -> `(all_tree_pids, all_tree_pgids)`."""
    roots: set[int] = set()
    for pid in root_pids:
        if isinstance(pid, bool):
            continue
        pid_int = int(pid)
        if pid_int > 0:
            roots.add(pid_int)
    if not roots:
        return set(), set()

    root = Path(proc_root)
    if not root.is_dir():
        return set(), set()

    try:
        entries = list(root.iterdir())
    except OSError:
        return set(), set()

    by_pid: dict[int, ProcStat] = {}
    children_by_ppid: dict[int, list[int]] = {}
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            st = parse_proc_stat((entry / "stat").read_text(encoding="utf-8", errors="replace"))
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
            continue
        if not include_zombies and st.state == "Z":
            continue
        by_pid[st.pid] = st
        children_by_ppid.setdefault(st.ppid, []).append(st.pid)

    all_pids: set[int] = set()
    all_pgids: set[int] = set()
    visited: set[int] = set()
    queue: deque[int] = deque(sorted(roots))
    while queue:
        pid = queue.popleft()
        if pid in visited:
            continue
        visited.add(pid)
        st = by_pid.get(pid)
        if st is not None:
            all_pids.add(st.pid)
            if st.pgid > 0:
                all_pgids.add(st.pgid)
        for child_pid in children_by_ppid.get(pid, ()):
            if child_pid not in visited:
                queue.append(child_pid)
    return all_pids, all_pgids


def _decode_proc_net_ip(hex_ip: str, *, ipv6: bool) -> str:
    if not ipv6:
        if len(hex_ip) != 8:
            raise ValueError(f"Invalid IPv4 hex address: {hex_ip!r}")
        raw = struct.pack("=I", int(hex_ip, 16))
        return socket.inet_ntop(socket.AF_INET, raw)
    if len(hex_ip) != 32:
        raise ValueError(f"Invalid IPv6 hex address: {hex_ip!r}")
    words = [int(hex_ip[i : i + 8], 16) for i in range(0, 32, 8)]
    raw = struct.pack("=4I", *words)
    addr = ipaddress.IPv6Address(raw)
    if addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return str(addr)


def _parse_proc_net_tcp(path: Path, *, ipv6: bool) -> list[tuple[str, int, int]]:
    """Return [(ip, port, state_int), ...] from /proc/net/tcp or tcp6."""
    if not path.is_file():
        return []
    rows: list[tuple[str, int, int]] = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        local_addr, state_hex = parts[1], parts[3]
        if ":" not in local_addr:
            continue
        ip_hex, port_hex = local_addr.split(":", 1)
        try:
            ip = _decode_proc_net_ip(ip_hex, ipv6=ipv6)
            port = int(port_hex, 16)
            state = int(state_hex, 16)
        except ValueError:
            continue
        rows.append((ip, port, state))
    return rows


def _normalize_host(host: str) -> str:
    text = host.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if text == "localhost":
        return "127.0.0.1"
    try:
        addr = ipaddress.ip_address(text)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(addr)
    except ValueError:
        return text


def _host_conflicts(listen_ip: str, target_host: str) -> bool:
    lip = _normalize_host(listen_ip)
    tgt = _normalize_host(target_host)
    if lip == tgt:
        return True
    if lip in ("0.0.0.0", "::") or tgt in ("0.0.0.0", "::"):
        return True
    return False


def is_port_free(
    port: int,
    host: str = "127.0.0.1",
    *,
    proc_net_root: Path | str | None = None,
    connections_fn: Callable[[], list[Any]] | None = None,
) -> bool:
    """Return True iff no TCP LISTEN socket conflicts with `(host, port)`."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"TCP port must be 1..65535, got {port!r}")
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host must be a non-empty string")

    if connections_fn is not None:
        for conn in connections_fn():
            status = getattr(conn, "status", None)
            if status != "LISTEN":
                continue
            laddr = getattr(conn, "laddr", None)
            if laddr is None:
                continue
            c_ip = getattr(laddr, "ip", None) if not isinstance(laddr, tuple) else laddr[0]
            c_port = getattr(laddr, "port", None) if not isinstance(laddr, tuple) else laddr[1]
            if c_port == port and isinstance(c_ip, str) and _host_conflicts(c_ip, host):
                return False
        return True

    if proc_net_root is not None:
        net_dir = Path(proc_net_root)
        entries = _parse_proc_net_tcp(net_dir / "tcp", ipv6=False) + _parse_proc_net_tcp(
            net_dir / "tcp6", ipv6=True
        )
        for ip, listen_port, state in entries:
            if state == _TCP_LISTEN_STATE and listen_port == port and _host_conflicts(ip, host):
                return False
        return True

    default_proc_net = Path("/proc/net")
    if os.name == "posix" and (default_proc_net / "tcp").is_file():
        entries = _parse_proc_net_tcp(default_proc_net / "tcp", ipv6=False) + _parse_proc_net_tcp(
            default_proc_net / "tcp6", ipv6=True
        )
        for ip, listen_port, state in entries:
            if state == _TCP_LISTEN_STATE and listen_port == port and _host_conflicts(ip, host):
                return False
        return True

    if _psutil is not None:
        for conn in _psutil.net_connections(kind="inet"):
            if conn.status == _psutil.CONN_LISTEN and conn.laddr:
                if conn.laddr.port == port and _host_conflicts(conn.laddr.ip, host):
                    return False
        return True

    raise UnsupportedPlatformError("Neither /proc/net/tcp nor psutil is available to inspect ports")


def _default_poll_pidfd(pidfd: int, timeout_s: float) -> bool:
    poller = select.poll()
    poller.register(pidfd, select.POLLIN)
    timeout_ms = max(0, int(math.ceil(timeout_s * 1000.0)))
    events = poller.poll(timeout_ms)
    return any(fd == pidfd and (mask & (select.POLLIN | select.POLLHUP | select.POLLERR)) for fd, mask in events)


def _default_prctl(option: int, arg2: int) -> int:
    import ctypes

    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    libc.prctl.argtypes = [
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    libc.prctl.restype = ctypes.c_int
    rc = libc.prctl(int(option), int(arg2), 0, 0, 0)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return rc


@dataclass
class PosixOps:
    """Injectable Linux syscall & /proc boundary for deterministic cross-OS tests."""

    is_linux: bool = field(default_factory=lambda: sys.platform.startswith("linux"))
    popen: Callable[..., Any] = subprocess.Popen
    pidfd_open: Callable[[int, int], int] | None = field(
        default_factory=lambda: getattr(os, "pidfd_open", None)
    )
    pidfd_send_signal: Callable[[int, int], None] | None = field(
        default_factory=lambda: getattr(signal, "pidfd_send_signal", None)
    )
    poll_pidfd: Callable[[int, float], bool] = _default_poll_pidfd
    close_fd: Callable[[int], None] = os.close
    killpg: Callable[[int, int], None] | None = field(
        default_factory=lambda: getattr(os, "killpg", None)
    )
    getpgid: Callable[[int], int] | None = field(
        default_factory=lambda: getattr(os, "getpgid", None)
    )
    read_stat: Callable[[int], ProcStat] = read_proc_stat
    list_pgid_pids: Callable[[int], set[int]] = list_pgid_pids
    list_descendant_pids_and_pgids: Callable[[Iterable[int]], tuple[set[int], set[int]]] | None = None
    list_cgroup_pids: Callable[[str], set[int]] = list_cgroup_pids
    prctl: Callable[[int, int], int] = _default_prctl
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def __post_init__(self) -> None:
        if self.list_descendant_pids_and_pgids is None:
            if (
                self.is_linux
                and sys.platform.startswith("linux")
                and self.read_stat is read_proc_stat
                and self.list_pgid_pids is list_pgid_pids
            ):
                self.list_descendant_pids_and_pgids = list_descendant_pids_and_pgids
            else:
                self.list_descendant_pids_and_pgids = lambda _root_pids: (set(), set())


def _require_linux_ops(ops: PosixOps) -> None:
    if not ops.is_linux:
        raise UnsupportedPlatformError(
            "PosixJob requires Linux (pidfd_open, /proc/<pid>/stat, PGID containment)"
        )
    if ops.pidfd_open is None or ops.killpg is None or ops.getpgid is None:
        raise UnsupportedPlatformError(
            "Linux pidfd_open, killpg, and getpgid are required for PosixJob"
        )


def make_child_preexec_fn(
    *,
    pdeathsig: int | None = getattr(signal, "SIGKILL", 9),
    memory_limit_bytes: int | None = None,
    set_pgid: bool = False,
    ops: PosixOps | None = None,
) -> Callable[[], None]:
    """Build a child preexec_fn applying PR_SET_PDEATHSIG, PGID, and RLIMIT_AS."""
    active_ops = ops or PosixOps()
    if memory_limit_bytes is not None:
        if isinstance(memory_limit_bytes, bool) or not isinstance(memory_limit_bytes, int) or memory_limit_bytes <= 0:
            raise ValueError("memory_limit_bytes must be a positive integer")

    def _preexec() -> None:
        if set_pgid:
            os.setpgid(0, 0)
        if pdeathsig is not None:
            active_ops.prctl(PR_SET_PDEATHSIG, int(pdeathsig))
        if memory_limit_bytes is not None:
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (memory_limit_bytes, memory_limit_bytes))

    return _preexec


class PosixProcessHandle:
    """Owned Linux child process bound to its PGID, pidfd, and /proc starttime."""

    def __init__(
        self,
        *,
        process: Any,
        pid: int,
        pgid: int,
        pidfd: int | None,
        starttime_ticks: int,
        command: tuple[str, ...] = (),
        label: str = "",
        ops: PosixOps | None = None,
    ) -> None:
        if pid <= 0 or pgid <= 0 or starttime_ticks < 0:
            raise ValueError("Positive pid/pgid and non-negative starttime_ticks are required")
        self.process = process
        self.pid = int(pid)
        self.pgid = int(pgid)
        self.pidfd = pidfd
        self.starttime_ticks = int(starttime_ticks)
        self.command = tuple(command)
        self.label = label
        self._ops = ops or PosixOps()
        self.spawned_at = self._ops.monotonic()
        self.closed = False

    def identity(self) -> dict[str, Any]:
        """Return immutable process identity for verification and audit."""
        return {
            "pid": self.pid,
            "pgid": self.pgid,
            "starttime_ticks": self.starttime_ticks,
            "pidfd_open": self.pidfd is not None and not self.closed,
            "label": self.label,
        }

    def verify_identity(self) -> bool:
        """Return True iff /proc/<pid>/stat still belongs to the exact spawned process."""
        try:
            st = self._ops.read_stat(self.pid)
        except (FileNotFoundError, ProcessLookupError, ValueError):
            return False
        return st.pid == self.pid and st.starttime_ticks == self.starttime_ticks

    def poll(self) -> int | None:
        """Non-blocking check of the child exit code via Popen.poll()."""
        return self.process.poll()

    def wait_pidfd(self, timeout: float = 0.0) -> bool:
        """Wait for pidfd readiness (process exited/waitable) via select.poll."""
        if self.pidfd is None or self.closed:
            return self.poll() is not None
        return bool(self._ops.poll_pidfd(self.pidfd, max(0.0, float(timeout))))

    def wait(self, timeout: float | None = None) -> int:
        """Wait for the child process to exit and be reaped."""
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be non-negative")
        if self.pidfd is not None and not self.closed and timeout is not None:
            self._ops.poll_pidfd(self.pidfd, float(timeout))
        return int(self.process.wait(timeout=timeout))

    def _assert_no_pid_reuse(self) -> bool:
        """Check whether leader PID still matches starttime_ticks.

        Returns True if leader entry is still present and matches, False if
        leader entry has already been reaped/vanished, and raises PidReuseError
        if a different process now holds `self.pid`.
        """
        try:
            st = self._ops.read_stat(self.pid)
        except (FileNotFoundError, ProcessLookupError):
            return False
        if st.starttime_ticks != self.starttime_ticks:
            raise PidReuseError(
                f"PID {self.pid} was reused (expected starttime={self.starttime_ticks}, "
                f"observed={st.starttime_ticks}); refusing group signal"
            )
        return True

    def _safe_killpg(self, sig: int) -> bool:
        if self._ops.killpg is None:
            raise UnsupportedPlatformError("os.killpg is unavailable")
        leader_present = self._assert_no_pid_reuse()
        remaining = self._ops.list_pgid_pids(self.pgid)
        if not leader_present and not remaining:
            return False
        try:
            self._ops.killpg(self.pgid, sig)
            return True
        except ProcessLookupError:
            return False
        except OSError as exc:
            if exc.errno == errno.ESRCH:
                return False
            raise

    def terminate_group(self, grace_s: float = 5.0) -> dict[str, Any]:
        """Terminate the owned PGID (SIGTERM then SIGKILL) with PID-reuse protection."""
        if isinstance(grace_s, bool) or not math.isfinite(grace_s) or grace_s < 0:
            raise ValueError("grace_s must be finite and >= 0")

        sigterm_sent = False
        sigkill_sent = False

        # Always verify identity first even if poll() already exited, in case
        # descendants in the PGID remain or caller probes reused PID.
        leader_present = self._assert_no_pid_reuse()
        initial_pgid_pids = self._ops.list_pgid_pids(self.pgid)
        code = self.poll()

        if code is None or initial_pgid_pids or leader_present:
            if code is None or initial_pgid_pids:
                sigterm_sent = self._safe_killpg(_SIGTERM)
                deadline = self._ops.monotonic() + grace_s
                while True:
                    code = self.poll()
                    remaining = self._ops.list_pgid_pids(self.pgid)
                    if code is not None and not remaining:
                        break
                    now = self._ops.monotonic()
                    if now >= deadline:
                        break
                    slice_s = min(0.05, deadline - now)
                    if code is None and self.pidfd is not None and not self.closed:
                        self._ops.poll_pidfd(self.pidfd, slice_s)
                    else:
                        self._ops.sleep(slice_s)

                code = self.poll()
                remaining = self._ops.list_pgid_pids(self.pgid)
                if code is None or remaining:
                    sigkill_sent = self._safe_killpg(_SIGKILL)
                    if code is None:
                        try:
                            code = int(self.process.wait(timeout=max(1.0, min(5.0, grace_s or 1.0))))
                        except subprocess.TimeoutExpired:
                            code = self.poll()
                    # Brief settle check for kernel cleanup of PGID members after SIGKILL.
                    kill_deadline = self._ops.monotonic() + 1.0
                    while self._ops.list_pgid_pids(self.pgid) and self._ops.monotonic() < kill_deadline:
                        self._ops.sleep(0.02)

        final_code = self.poll() if code is None else code
        remaining_pgid = sorted(self._ops.list_pgid_pids(self.pgid))
        pidfd_exited = True
        if final_code is None and self.pidfd is not None and not self.closed:
            pidfd_exited = bool(self._ops.poll_pidfd(self.pidfd, 0.0))

        return {
            "pid": self.pid,
            "pgid": self.pgid,
            "starttime_ticks": self.starttime_ticks,
            "exited": final_code is not None and not remaining_pgid,
            "returncode": final_code,
            "sigterm_sent": sigterm_sent,
            "sigkill_sent": sigkill_sent,
            "remaining_pgid_pids": remaining_pgid,
            "pidfd_exited": pidfd_exited,
        }

    def close(self) -> None:
        """Close the retained pidfd safely and idempotently."""
        if not self.closed:
            self.closed = True
            if self.pidfd is not None:
                fd = self.pidfd
                self.pidfd = None
                try:
                    self._ops.close_fd(fd)
                except OSError as exc:
                    if exc.errno != errno.EBADF:
                        raise


class PosixJob:
    """Bounded Linux process-group job manager with pidfd and cgroup cleanup proofs."""

    def __init__(
        self,
        name: str = "adaptive-posix-job",
        *,
        cgroup_rel_path: str | None = None,
        ops: PosixOps | None = None,
        cleanup_on_exit: bool = True,
    ) -> None:
        self.name = name
        self.cgroup_rel_path = cgroup_rel_path
        self._ops = ops or PosixOps()
        self.cleanup_on_exit = cleanup_on_exit
        self._handles: list[PosixProcessHandle] = []
        self._descendant_lock = threading.Lock()
        self._tracked_descendants: dict[int, dict[int, int]] = {}

    @property
    def handles(self) -> tuple[PosixProcessHandle, ...]:
        return tuple(self._handles)

    def spawn(
        self,
        args: list[str] | tuple[str, ...],
        *,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        stdin: Any = None,
        stdout: Any = None,
        stderr: Any = None,
        start_new_session: bool = True,
        pdeathsig: int | None = getattr(signal, "SIGKILL", 9),
        memory_limit_bytes: int | None = None,
        pass_fds: tuple[int, ...] = (),
        label: str = "",
    ) -> PosixProcessHandle:
        """Spawn an owned child in its own PGID and bind pidfd + /proc starttime."""
        _require_linux_ops(self._ops)
        cmd = tuple(str(part) for part in args)
        if not cmd:
            raise ValueError("Command arguments must be non-empty")

        preexec = None
        if pdeathsig is not None or memory_limit_bytes is not None or not start_new_session:
            preexec = make_child_preexec_fn(
                pdeathsig=pdeathsig,
                memory_limit_bytes=memory_limit_bytes,
                set_pgid=not start_new_session,
                ops=self._ops,
            )

        popen_kwargs: dict[str, Any] = {
            "cwd": str(cwd) if cwd is not None else None,
            "env": env,
            "stdin": stdin,
            "stdout": stdout,
            "stderr": stderr,
            "start_new_session": start_new_session,
            "close_fds": True,
        }
        if pass_fds:
            popen_kwargs["pass_fds"] = pass_fds
        if preexec is not None:
            popen_kwargs["preexec_fn"] = preexec

        proc = self._ops.popen(list(cmd), **popen_kwargs)
        pidfd: int | None = None
        try:
            pid = int(proc.pid)
            pidfd = self._ops.pidfd_open(pid, 0)
            stat = self._ops.read_stat(pid)
            pgid = int(self._ops.getpgid(pid))
            # Re-read stat after pidfd_open to guarantee pidfd is bound to this exact starttime.
            stat_after = self._ops.read_stat(pid)
            if stat_after.starttime_ticks != stat.starttime_ticks:
                raise PidReuseError(
                    f"PID {pid} starttime changed during attach ({stat.starttime_ticks} -> {stat_after.starttime_ticks})"
                )
            if pgid != pid:
                raise ProcessContainmentError(
                    f"Spawned child {pid} did not enter its own PGID (observed pgid={pgid})"
                )
            handle = PosixProcessHandle(
                process=proc,
                pid=pid,
                pgid=pgid,
                pidfd=pidfd,
                starttime_ticks=stat_after.starttime_ticks,
                command=cmd,
                label=label,
                ops=self._ops,
            )
            self._handles.append(handle)
            return handle
        except BaseException:
            if pidfd is not None:
                try:
                    self._ops.close_fd(pidfd)
                except OSError:
                    pass
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
            except Exception:
                pass
            raise

    def adopt_handle(self, handle: PosixProcessHandle) -> PosixProcessHandle:
        if not isinstance(handle, PosixProcessHandle):
            raise TypeError("handle must be a PosixProcessHandle")
        self._handles.append(handle)
        return handle

    def _record_descendant_identities(
        self,
        desc_pids: Iterable[int],
        desc_pgids: Iterable[int],
        *,
        handle_pgids: set[int] | None = None,
    ) -> None:
        owned_handle_pgids = (
            handle_pgids if handle_pgids is not None else {h.pgid for h in list(self._handles)}
        )
        candidate_pids: set[int] = {int(p) for p in desc_pids if int(p) > 0}
        for pgid in desc_pgids:
            pgid_int = int(pgid)
            if pgid_int > 0 and pgid_int not in owned_handle_pgids:
                try:
                    candidate_pids.update(self._ops.list_pgid_pids(pgid_int))
                except (FileNotFoundError, ProcessLookupError, OSError, ValueError):
                    pass
                candidate_pids.add(pgid_int)

        snapshots: dict[int, dict[int, int]] = {}
        for pid in sorted(candidate_pids):
            try:
                st = self._ops.read_stat(pid)
            except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
                continue
            if st.state == "Z" or st.pgid <= 0 or st.pgid in owned_handle_pgids:
                continue
            snapshots.setdefault(st.pgid, {})[st.pid] = st.starttime_ticks

        if snapshots:
            with self._descendant_lock:
                for pgid, members in snapshots.items():
                    self._tracked_descendants.setdefault(pgid, {}).update(members)

    def _is_descendant_pgid_live(self, pgid: int) -> bool:
        with self._descendant_lock:
            expected = dict(self._tracked_descendants.get(pgid, {}))
        if not expected:
            return False
        for pid, expected_start in expected.items():
            try:
                st = self._ops.read_stat(pid)
            except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
                continue
            if st.starttime_ticks == expected_start and st.pgid == pgid and st.state != "Z":
                return True
        return False

    def _verify_descendant_pgid_identities(
        self,
        pgid: int,
        expected_identities: dict[int, int],
    ) -> bool:
        """Verify recorded PIDs in a descendant PGID still match `starttime_ticks`."""
        verified_live = False
        for pid, expected_start in expected_identities.items():
            try:
                st = self._ops.read_stat(pid)
            except (FileNotFoundError, ProcessLookupError):
                continue
            if st.starttime_ticks != expected_start:
                raise PidReuseError(
                    f"Descendant PID {pid} in PGID {pgid} was reused "
                    f"(expected starttime={expected_start}, observed={st.starttime_ticks}); "
                    "refusing group signal"
                )
            if st.pgid == pgid and st.state != "Z":
                verified_live = True
        return verified_live

    def _safe_killpg_descendant(
        self,
        pgid: int,
        expected_identities: dict[int, int],
        sig: int,
    ) -> bool:
        if self._ops.killpg is None:
            raise UnsupportedPlatformError("os.killpg is unavailable")
        remaining = self._ops.list_pgid_pids(pgid)
        if not remaining:
            return False
        if not self._verify_descendant_pgid_identities(pgid, expected_identities):
            return False
        try:
            self._ops.killpg(pgid, sig)
            return True
        except ProcessLookupError:
            return False
        except OSError as exc:
            if exc.errno == errno.ESRCH:
                return False
            raise

    def _terminate_descendant_pgid(
        self,
        pgid: int,
        expected_identities: dict[int, int],
        grace_s: float,
    ) -> set[int]:
        remaining = self._ops.list_pgid_pids(pgid)
        if not remaining:
            return set()
        if not self._verify_descendant_pgid_identities(pgid, expected_identities):
            return remaining
        self._safe_killpg_descendant(pgid, expected_identities, _SIGTERM)
        deadline = self._ops.monotonic() + grace_s
        while True:
            remaining = self._ops.list_pgid_pids(pgid)
            if not remaining or self._ops.monotonic() >= deadline:
                break
            slice_s = min(0.05, max(0.0, deadline - self._ops.monotonic()))
            self._ops.sleep(slice_s)
        remaining = self._ops.list_pgid_pids(pgid)
        if remaining:
            if self._safe_killpg_descendant(pgid, expected_identities, _SIGKILL):
                kill_deadline = self._ops.monotonic() + 1.0
                while self._ops.list_pgid_pids(pgid) and self._ops.monotonic() < kill_deadline:
                    self._ops.sleep(0.02)
            remaining = self._ops.list_pgid_pids(pgid)
        return remaining

    def owned_pgids(self) -> set[int]:
        """Return PGIDs of live owned handles plus any descendant process PGIDs."""
        live_handles = [h for h in list(self._handles) if h.poll() is None]
        if not live_handles:
            return set()
        pgids = {h.pgid for h in live_handles}
        if self._ops.list_descendant_pids_and_pgids is not None:
            desc_pids, desc_pgids = self._ops.list_descendant_pids_and_pgids(
                [h.pid for h in live_handles]
            )
            self._record_descendant_identities(
                desc_pids,
                desc_pgids,
                handle_pgids={h.pgid for h in list(self._handles)},
            )
            pgids.update(g for g in desc_pgids if g > 0)
        return pgids

    def owned_tree_pids(self) -> set[int]:
        """Return live PIDs across owned handles, their PGIDs, and descendant trees."""
        live_handles = [h for h in list(self._handles) if h.poll() is None]
        if not live_handles:
            return set()
        pids = {h.pid for h in live_handles}
        for handle in live_handles:
            pids.update(self._ops.list_pgid_pids(handle.pgid))
        if self._ops.list_descendant_pids_and_pgids is not None:
            desc_pids, desc_pgids = self._ops.list_descendant_pids_and_pgids(
                [h.pid for h in live_handles]
            )
            self._record_descendant_identities(
                desc_pids,
                desc_pgids,
                handle_pgids={h.pgid for h in list(self._handles)},
            )
            pids.update(p for p in desc_pids if p > 0)
            for pgid in desc_pgids:
                if pgid > 0:
                    pids.update(self._ops.list_pgid_pids(pgid))
        return pids

    def active_pids(self) -> set[int]:
        """Return live PIDs across owned handles, their PGIDs, descendants, and optional cgroup."""
        pids: set[int] = set()
        live_roots: list[int] = []
        for handle in self._handles:
            if handle.poll() is None:
                pids.add(handle.pid)
                live_roots.append(handle.pid)
            pids.update(self._ops.list_pgid_pids(handle.pgid))
        if live_roots and self._ops.list_descendant_pids_and_pgids is not None:
            desc_pids, desc_pgids = self._ops.list_descendant_pids_and_pgids(live_roots)
            self._record_descendant_identities(
                desc_pids,
                desc_pgids,
                handle_pgids={h.pgid for h in list(self._handles)},
            )
            pids.update(p for p in desc_pids if p > 0)
            for pgid in desc_pgids:
                if pgid > 0:
                    pids.update(self._ops.list_pgid_pids(pgid))
        if self.cgroup_rel_path is not None:
            pids.update(self._ops.list_cgroup_pids(self.cgroup_rel_path))
        return pids

    def terminate_all(self, grace_s: float = 5.0) -> dict[str, Any]:
        """Terminate all owned PGIDs (including new-session descendants) and verify cleanup."""
        if isinstance(grace_s, bool) or not math.isfinite(grace_s) or grace_s < 0:
            raise ValueError("grace_s must be finite and >= 0")

        handle_pgids = {h.pgid for h in self._handles}
        live_roots = [h.pid for h in self._handles if h.poll() is None]
        if live_roots and self._ops.list_descendant_pids_and_pgids is not None:
            desc_pids, desc_pgids = self._ops.list_descendant_pids_and_pgids(live_roots)
            self._record_descendant_identities(
                desc_pids,
                desc_pgids,
                handle_pgids=handle_pgids,
            )

        results: list[dict[str, Any]] = []
        remaining_pgid_pids: set[int] = set()
        for handle in self._handles:
            proof = handle.terminate_group(grace_s=grace_s)
            results.append(proof)
            remaining_pgid_pids.update(proof["remaining_pgid_pids"])

        with self._descendant_lock:
            tracked_descendants = {
                pgid: dict(members)
                for pgid, members in self._tracked_descendants.items()
                if pgid not in handle_pgids
            }

        for desc_pgid in sorted(tracked_descendants):
            leftover = self._terminate_descendant_pgid(
                desc_pgid,
                tracked_descendants[desc_pgid],
                grace_s=grace_s,
            )
            if leftover:
                remaining_pgid_pids.update(leftover)
            else:
                with self._descendant_lock:
                    self._tracked_descendants.pop(desc_pgid, None)

        remaining_cgroup_pids: set[int] = set()
        if self.cgroup_rel_path is not None:
            remaining_cgroup_pids = self._ops.list_cgroup_pids(self.cgroup_rel_path)
            # Filter out current process if job tracks a shared test cgroup explicitly;
            # callers using a dedicated child cgroup expect it to be empty.
            remaining_cgroup_pids.discard(os.getpid())
        confirmed_exits = sum(1 for row in results if row["exited"])
        cleanup_confirmed = (
            confirmed_exits == len(results)
            and not remaining_pgid_pids
            and not remaining_cgroup_pids
        )
        return {
            "job": self.name,
            "retained_total": len(results),
            "confirmed_exits": confirmed_exits,
            "handles": results,
            "descendant_pgids": sorted(tracked_descendants),
            "remaining_pgid_pids": sorted(remaining_pgid_pids),
            "remaining_cgroup_pids": sorted(remaining_cgroup_pids),
            "cleanup_confirmed": cleanup_confirmed,
        }

    def close(self) -> None:
        for handle in self._handles:
            handle.close()

    def __enter__(self) -> PosixJob:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.cleanup_on_exit and self._handles:
                self.terminate_all()
        finally:
            self.close()
