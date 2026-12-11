# SPDX-License-Identifier: Apache-2.0
"""Linux /proc, cgroup v2, PSI, and NVML activity reader and Colab contention policy.

Emits `adaptive.foreground-sample.v2`-compatible records without importing Win32
APIs (`desktop/activity.py` imports `ctypes.wintypes`, which is Windows-only).
`LinuxDeltas` reimplements the pure-Python sliding CPU-window math from
`src/adaptive_inference/desktop/activity.py` (`Deltas`) with explicit attribution.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import math
import os
from pathlib import Path
import time
from typing import AbstractSet, Any, Callable, Iterable, Sequence

from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlDeviceSnapshot
from adaptive_inference.colab.posix_process import (
    ProcStat,
    list_cgroup_pids,
    parse_proc_stat,
    read_proc_cgroup,
)
from adaptive_inference.colab.strata_adapter import (
    ContainerMemorySnapshot,
    read_container_memory,
)
from adaptive_inference.handoff import ForegroundPolicy, number

DEFAULT_SUPERVISOR_DAEMONS: frozenset[str] = frozenset(
    {
        "docker-init",
        "jupyter-server",
        "kernel_manager_proxy",
        "colab-fileshim.py",
        "oom_monitor.sh",
        "datalab",
    }
)

DEFAULT_SUPERVISOR_PATH_PREFIXES: tuple[str, ...] = ("/datalab/",)


class LinuxDeltas:
    """Pure-Python host & foreground CPU window deltas.

    Adapted from `Deltas` in `src/adaptive_inference/desktop/activity.py`
    without Win32 `ctypes.wintypes` dependencies. Keeps real observation
    endpoints across a ~1.0s window rather than magnifying single scheduler
    quanta over 100-200ms polling intervals.
    """

    CPU_WINDOW_S = 1.0
    CPU_MAX_SPAN_S = 1.25
    CPU_MAX_GAP_S = 0.5
    CPU_MAX_SAMPLES = 128

    def __init__(self) -> None:
        self.previous_host: tuple[int, int] | None = None
        self.previous_foreground: tuple[float, tuple[int, int], int] | None = None
        self.foreground_history: deque[tuple[float, int]] = deque(maxlen=self.CPU_MAX_SAMPLES)
        self.foreground_window_s: float | None = None

    def host(self, counters: tuple[int, int] | None) -> float | None:
        """Compute host CPU busy fraction from `(idle_ticks, total_ticks)`."""
        old, self.previous_host = self.previous_host, counters
        if old is None or counters is None:
            return None
        prev_idle, prev_total = old
        cur_idle, cur_total = counters
        d_idle = cur_idle - prev_idle
        d_total = cur_total - prev_total
        if d_idle < 0 or d_total <= 0 or d_idle > d_total:
            return None
        return (d_total - d_idle) / d_total

    def foreground(
        self,
        now: float,
        identity: tuple[int, int] | None,
        cpu_100ns: int | None,
    ) -> float | None:
        """Compute foreground CPU cores used across `[CPU_WINDOW_S, CPU_MAX_SPAN_S]`."""
        self.foreground_window_s = None
        if (
            not identity
            or type(now) not in (int, float)
            or not math.isfinite(now)
            or type(cpu_100ns) is not int
            or cpu_100ns < 0
        ):
            self.previous_foreground = None
            self.foreground_history.clear()
            return None
        old = self.previous_foreground
        if (
            old is None
            or old[1] != identity
            or not 0 < now - old[0] <= self.CPU_MAX_GAP_S
            or cpu_100ns < old[2]
        ):
            self.foreground_history.clear()
        self.previous_foreground = (now, identity, cpu_100ns)
        self.foreground_history.append((now, cpu_100ns))
        cutoff = now - self.CPU_WINDOW_S
        while len(self.foreground_history) >= 2 and self.foreground_history[1][0] <= cutoff:
            self.foreground_history.popleft()
        first_time, first_cpu = self.foreground_history[0]
        elapsed = now - first_time
        if not self.CPU_WINDOW_S <= elapsed <= self.CPU_MAX_SPAN_S:
            return None
        self.foreground_window_s = elapsed
        return (cpu_100ns - first_cpu) / 10_000_000 / elapsed


def parse_proc_stat_cpu(raw: str) -> tuple[int, int]:
    """Parse aggregate `cpu ...` line in `/proc/stat` into `(idle_ticks, total_ticks)`."""
    if not isinstance(raw, str):
        raise ValueError("/proc/stat content must be text")
    for line in raw.splitlines():
        if line.startswith("cpu "):
            parts = line.split()
            vals = [int(tok) for tok in parts[1:]]
            if len(vals) < 4:
                raise ValueError("Malformed aggregate cpu line in /proc/stat")
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return idle, total
    raise ValueError("Aggregate cpu line not found in /proc/stat")


def parse_psi_file(raw: str) -> dict[str, dict[str, float | int]]:
    """Parse Linux `/proc/pressure/{cpu,memory}` lines (`some` / `full`)."""
    result: dict[str, dict[str, float | int]] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        kind = parts[0]
        if kind not in ("some", "full"):
            continue
        metrics: dict[str, float | int] = {}
        for item in parts[1:]:
            if "=" not in item:
                continue
            k, v = item.split("=", 1)
            if k == "total":
                metrics[k] = int(v)
            else:
                metrics[k] = float(v)
        result[kind] = metrics
    return result


def read_psi(
    proc_root: Path | str = Path("/proc"),
    *,
    require_psi: bool = False,
) -> dict[str, Any]:
    """Read `/proc/pressure/cpu` and `/proc/pressure/memory`."""
    root = Path(proc_root)
    pressure_dir = root / "pressure"
    cpu_parsed: dict[str, dict[str, float | int]] = {}
    mem_parsed: dict[str, dict[str, float | int]] = {}

    cpu_file = pressure_dir / "cpu"
    if cpu_file.is_file():
        cpu_parsed = parse_psi_file(cpu_file.read_text(encoding="utf-8", errors="replace"))
    elif require_psi:
        raise FileNotFoundError(f"Missing PSI file: {cpu_file}")

    mem_file = pressure_dir / "memory"
    if mem_file.is_file():
        mem_parsed = parse_psi_file(mem_file.read_text(encoding="utf-8", errors="replace"))
    elif require_psi:
        raise FileNotFoundError(f"Missing PSI file: {mem_file}")

    cpu_some = (cpu_parsed.get("some") or {}).get("avg10")
    mem_some = (mem_parsed.get("some") or {}).get("avg10")
    mem_full = (mem_parsed.get("full") or {}).get("avg10")
    return {
        "cpu_some_avg10": float(cpu_some) if cpu_some is not None else None,
        "memory_some_avg10": float(mem_some) if mem_some is not None else None,
        "memory_full_avg10": float(mem_full) if mem_full is not None else None,
        "cpu": cpu_parsed,
        "memory": mem_parsed,
    }


def _read_cmdline_tokens(proc_dir: Path) -> list[str]:
    cmd_path = proc_dir / "cmdline"
    if not cmd_path.is_file():
        return []
    try:
        raw = cmd_path.read_bytes()
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        return []
    if not raw:
        return []
    if b"\x00" in raw:
        return [tok.decode("utf-8", errors="replace") for tok in raw.split(b"\x00") if tok]
    return raw.decode("utf-8", errors="replace").split()


def is_supervisor_process(
    comm: str,
    cmdline: Sequence[str] | str,
    supervisor_names: AbstractSet[str] = DEFAULT_SUPERVISOR_DAEMONS,
) -> bool:
    """Return True if process matches a known idle Colab/Jupyter supervisor daemon."""
    if comm in supervisor_names:
        return True
    match_datalab_prefix = "datalab" in supervisor_names
    tokens = cmdline.split() if isinstance(cmdline, str) else list(cmdline)
    for tok in tokens:
        if not tok or tok.startswith("-"):
            continue
        if match_datalab_prefix:
            norm = tok.replace("\\", "/")
            if any(norm.startswith(prefix) for prefix in DEFAULT_SUPERVISOR_PATH_PREFIXES):
                return True
        base = os.path.basename(tok)
        if base in supervisor_names:
            return True
    return False


class LinuxActivityReader:
    """Headless Linux activity sampler emitting `adaptive.foreground-sample.v2`.

    Reads `/proc/stat`, `/proc/<pid>/stat`, `/proc/<pid>/cmdline`, `/proc/<pid>/cgroup`,
    `/sys/fs/cgroup`, `/proc/pressure/{cpu,memory}`, container-aware `/proc/meminfo` +
    cgroup v2 memory, and `LinuxNvmlReader`. Excludes `ColabHost` PID/PGID, owned
    Strata/tool PGIDs, and idle Colab/Jupyter supervisor daemons while retaining
    active sibling Jupyter kernels, user workloads, and non-owned GPU compute/graphics PIDs.
    """

    def __init__(
        self,
        *,
        proc_root: Path | str = Path("/proc"),
        cgroup_root: Path | str = Path("/sys/fs/cgroup"),
        nvml_reader: LinuxNvmlReader | None = None,
        device_index: int = 0,
        host_pid: int | None = None,
        host_pgid: int | None = None,
        owned_pgids_fn: Callable[[], Iterable[int]] | None = None,
        owned_pids_fn: Callable[[], Iterable[int]] | None = None,
        interactive_active_fn: Callable[[], bool] | None = None,
        restoring_active_fn: Callable[[], bool] | None = None,
        memory_reader_fn: Callable[[], ContainerMemorySnapshot | dict[str, Any]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        clk_tck: int | None = None,
        supervisor_names: Iterable[str] = DEFAULT_SUPERVISOR_DAEMONS,
        initial_idle_s: float = 120.0,
        require_psi: bool = False,
        cpu_activity_floor: float = 0.05,
    ) -> None:
        if not number(cpu_activity_floor) or cpu_activity_floor < 0:
            raise ValueError("cpu_activity_floor must be finite and >= 0")
        self.proc_root = Path(proc_root)
        self.cgroup_root = Path(cgroup_root)
        self.nvml_reader = nvml_reader
        self.device_index = int(device_index)
        self.host_pid = int(host_pid) if host_pid is not None else os.getpid()
        self.host_pgid = host_pgid
        self._owned_pgids_fn = owned_pgids_fn
        self._owned_pids_fn = owned_pids_fn
        self._interactive_active_fn = interactive_active_fn
        self._restoring_active_fn = restoring_active_fn
        self._memory_reader_fn = memory_reader_fn
        self._clock = clock
        if clk_tck is not None:
            self.clk_tck = int(clk_tck)
        elif hasattr(os, "sysconf"):
            try:
                self.clk_tck = int(os.sysconf("SC_CLK_TCK"))
            except (ValueError, OSError):
                self.clk_tck = 100
        else:
            self.clk_tck = 100
        self.supervisor_names = frozenset(supervisor_names)
        self.require_psi = bool(require_psi)
        self.cpu_activity_floor = float(cpu_activity_floor)
        self.deltas = LinuxDeltas()
        self._proc_cpu_prev: dict[tuple[int, int], tuple[float, int]] = {}
        self._proc_cpu_history: dict[tuple[int, int], deque[tuple[float, int]]] = {}
        start_now = float(self._clock())
        self._last_activity_s = start_now - max(0.0, float(initial_idle_s))

    def _ticks_to_100ns(self, ticks: int) -> int:
        return int(round(ticks * (10_000_000 / self.clk_tck)))

    def _host_identity(self, proc_stats: dict[int, ProcStat]) -> tuple[int, int]:
        st = proc_stats.get(self.host_pid)
        if st is not None:
            return self.host_pid, max(1, st.starttime_ticks)
        return self.host_pid, 1

    def _resolve_host_pgid(self, proc_stats: dict[int, ProcStat]) -> int | None:
        if self.host_pgid is not None:
            return int(self.host_pgid)
        st = proc_stats.get(self.host_pid)
        if st is not None and st.pgid > 0:
            return st.pgid
        if hasattr(os, "getpgrp"):
            try:
                return int(os.getpgrp())
            except OSError:
                return None
        return None

    def _collect_proc_table(self) -> tuple[dict[int, ProcStat], dict[int, list[str]]]:
        stats: dict[int, ProcStat] = {}
        cmdlines: dict[int, list[str]] = {}
        candidate_pids: set[int] = set()
        if self.proc_root.is_dir():
            for entry in self.proc_root.iterdir():
                if entry.name.isdigit():
                    pid = int(entry.name)
                    if pid > 0:
                        candidate_pids.add(pid)
        if self.host_pid > 0 and (self.proc_root / str(self.host_pid) / "cgroup").is_file():
            try:
                self_cg = read_proc_cgroup(self.host_pid, proc_root=self.proc_root)
                if self_cg:
                    candidate_pids.update(
                        list_cgroup_pids(self_cg, cgroup_root=self.cgroup_root, recursive=True)
                    )
            except (OSError, ValueError):
                pass
        for pid in sorted(candidate_pids):
            pdir = self.proc_root / str(pid)
            stat_file = pdir / "stat"
            if not stat_file.is_file():
                continue
            try:
                st = parse_proc_stat(stat_file.read_text(encoding="utf-8", errors="replace"))
            except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
                continue
            if st.state == "Z":
                continue
            stats[st.pid] = st
            cmdlines[st.pid] = _read_cmdline_tokens(pdir)
        return stats, cmdlines

    def sample(self) -> dict[str, Any]:
        """Collect one complete `adaptive.foreground-sample.v2` observation."""
        now = float(self._clock())
        errors: list[str] = []

        host_counters: tuple[int, int] | None = None
        stat_path = self.proc_root / "stat"
        try:
            host_counters = parse_proc_stat_cpu(stat_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            errors.append("ProcStatUnavailable")
        host_cpu_busy = self.deltas.host(host_counters)

        ram_gib: float | None = None
        commit_gib: float | None = None
        try:
            if self._memory_reader_fn is not None:
                mem = self._memory_reader_fn()
            else:
                mem = read_container_memory(
                    proc_meminfo_path=self.proc_root / "meminfo",
                    proc_self_cgroup_path=self.proc_root / "self" / "cgroup",
                    cgroup_root=self.cgroup_root,
                    clock=self._clock,
                )
            mem_d = mem.to_dict() if isinstance(mem, ContainerMemorySnapshot) else dict(mem)
            ram_gib = float(mem_d["available_ram_gib"])
            commit_gib = float(mem_d["available_commit_gib"])
        except Exception:
            errors.append("ContainerMemoryUnavailable")

        psi_data: dict[str, Any] = {
            "cpu_some_avg10": None,
            "memory_some_avg10": None,
            "cpu": {},
            "memory": {},
        }
        try:
            psi_data = read_psi(self.proc_root, require_psi=self.require_psi)
        except Exception:
            errors.append("PsiUnavailable")

        proc_stats, cmdlines = self._collect_proc_table()
        host_pgid = self._resolve_host_pgid(proc_stats)
        owned_pgids = {int(g) for g in (self._owned_pgids_fn() if self._owned_pgids_fn else ())}
        if host_pgid is not None:
            owned_pgids.add(host_pgid)
        owned_pids = {int(p) for p in (self._owned_pids_fn() if self._owned_pids_fn else ())}
        owned_pids.add(self.host_pid)

        def _is_excluded(pid: int) -> bool:
            if pid in owned_pids:
                return True
            st = proc_stats.get(pid)
            if st is not None:
                if st.pgid in owned_pgids:
                    return True
                if is_supervisor_process(st.comm, cmdlines.get(pid, ()), self.supervisor_names):
                    return True
            return False

        gpu_snapshot: NvmlDeviceSnapshot | None = None
        gpu_dict: dict[str, Any] = {
            "available": False,
            "gpu_util_pct": 0,
            "mem_util_pct": 0,
            "free_mib": None,
            "used_mib": None,
            "total_mib": None,
            "external_compute_pids": [],
            "external_graphics_pids": [],
        }
        if self.nvml_reader is not None:
            try:
                gpu_snapshot = self.nvml_reader.sample(self.device_index)
                ext_compute = [p for p in gpu_snapshot.compute_pids if not _is_excluded(p)]
                ext_graphics = [p for p in gpu_snapshot.graphics_pids if not _is_excluded(p)]
                gpu_dict = {
                    "available": True,
                    "gpu_util_pct": gpu_snapshot.gpu_util_pct,
                    "mem_util_pct": gpu_snapshot.mem_util_pct,
                    "free_mib": gpu_snapshot.free_mib,
                    "used_mib": gpu_snapshot.used_mib,
                    "total_mib": gpu_snapshot.total_mib,
                    "external_compute_pids": ext_compute,
                    "external_graphics_pids": ext_graphics,
                }
            except Exception:
                errors.append("NvmlUnavailable")

        # Rank non-owned, non-supervisor processes for foreground contention tracking.
        ext_gpu_set = set(gpu_dict["external_compute_pids"]) | set(gpu_dict["external_graphics_pids"])
        contenders: list[tuple[int, float, int, ProcStat]] = []
        active_keys: set[tuple[int, int]] = set()
        one_tick_100ns = max(1, self._ticks_to_100ns(1))
        for pid, st in proc_stats.items():
            if _is_excluded(pid):
                continue
            ident = (pid, max(1, st.starttime_ticks))
            active_keys.add(ident)
            cpu_100ns = self._ticks_to_100ns(st.utime_ticks + st.stime_ticks)
            hist = self._proc_cpu_history.get(ident)
            if hist is None:
                hist = deque(maxlen=self.deltas.CPU_MAX_SAMPLES)
                self._proc_cpu_history[ident] = hist
            elif hist and (
                now < hist[-1][0]
                or cpu_100ns < hist[-1][1]
                or (now - hist[-1][0]) > self.deltas.CPU_MAX_GAP_S * 4
            ):
                hist.clear()
            hist.append((now, cpu_100ns))
            while len(hist) > 2 and (now - hist[0][0]) > self.deltas.CPU_MAX_SPAN_S:
                hist.popleft()
            rate = 0.0
            if len(hist) >= 2:
                ref_t, ref_cpu = hist[0]
                span = now - ref_t
                delta_cpu = cpu_100ns - ref_cpu
                if span > 0 and delta_cpu >= 0:
                    # Guard Linux USER_HZ single-jiffy rounding noise on sub-second polling intervals
                    # (e.g., one 10 ms tick over 0.15 s would otherwise read as 0.0667 cores > 0.05).
                    if span < self.deltas.CPU_WINDOW_S and delta_cpu <= one_tick_100ns:
                        rate = 0.0
                    else:
                        rate = delta_cpu / 10_000_000 / span
            self._proc_cpu_prev[ident] = (now, cpu_100ns)
            is_gpu = 1 if pid in ext_gpu_set else 0
            contenders.append((is_gpu, rate, cpu_100ns, st))

        # Prune stale PID entries from _proc_cpu_prev / _proc_cpu_history to keep memory bounded.
        for stale in list(self._proc_cpu_prev):
            if stale not in active_keys:
                del self._proc_cpu_prev[stale]
        for stale in list(self._proc_cpu_history):
            if stale not in active_keys:
                del self._proc_cpu_history[stale]

        contenders.sort(key=lambda item: (item[0], item[1], item[2], -item[3].pid), reverse=True)

        interactive_active = bool(self._interactive_active_fn()) if self._interactive_active_fn else False
        restoring_active = bool(self._restoring_active_fn()) if self._restoring_active_fn else False
        host_ident = self._host_identity(proc_stats)

        if contenders and (contenders[0][0] == 1 or contenders[0][1] > self.cpu_activity_floor):
            chosen_st = contenders[0][3]
            fg_ident = (chosen_st.pid, max(1, chosen_st.starttime_ticks))
            fg_cpu_100ns = self._ticks_to_100ns(chosen_st.utime_ticks + chosen_st.stime_ticks)
            fg_comm = chosen_st.comm
            fg_cores = self.deltas.foreground(now, fg_ident, fg_cpu_100ns)
            fg_window = self.deltas.foreground_window_s
            has_external_activity = (
                bool(ext_gpu_set)
                or (fg_cores is not None and fg_cores > self.cpu_activity_floor)
                or contenders[0][1] > self.cpu_activity_floor
            )
        elif ext_gpu_set:
            # GPU pid present even if /proc/<pid>/stat vanished mid-sample.
            gpu_pid = sorted(ext_gpu_set)[0]
            fg_ident = (gpu_pid, 1)
            fg_comm = "external-gpu"
            fg_cores = self.deltas.foreground(now, fg_ident, 0)
            fg_window = self.deltas.foreground_window_s
            has_external_activity = True
        else:
            fg_ident = host_ident
            fg_comm = proc_stats[self.host_pid].comm if self.host_pid in proc_stats else "colab-host"
            fg_cores = 0.0
            fg_window = self.deltas.CPU_WINDOW_S
            self.deltas.previous_foreground = None
            self.deltas.foreground_history.clear()
            has_external_activity = False

        if has_external_activity:
            self._last_activity_s = now
            idle_s = 0.0
        elif interactive_active:
            idle_s = 0.0
        else:
            idle_s = max(0.0, now - self._last_activity_s)

        return {
            "schema": "adaptive.foreground-sample.v2",
            "monotonic_s": now,
            "foreground": {
                "pid": fg_ident[0],
                "creation_time_100ns": fg_ident[1],
                "valid": True,
                "cpu_cores_used": fg_cores,
                "cpu_window_s": fg_window,
                "comm": fg_comm,
            },
            "session_input_idle_s": idle_s,
            "host": {
                "cpu_busy_fraction": host_cpu_busy,
                "ram_available_gib": ram_gib,
                "commit_available_gib": commit_gib,
            },
            "psi": psi_data,
            "gpu": gpu_dict,
            "interactive_requests_active": interactive_active,
            "adapter_restoring_active": restoring_active,
            "external_contenders": [
                {
                    "pid": st.pid,
                    "pgid": st.pgid,
                    "comm": st.comm,
                    "cpu_cores_recent": round(rate, 4),
                    "gpu_active": bool(is_gpu),
                }
                for is_gpu, rate, _ticks, st in contenders[:16]
            ],
            "errors": errors,
        }


class ColabContentionPolicy(ForegroundPolicy):
    """Headless Colab contention policy extending `ForegroundPolicy`.

    Enforces priority for:
    - External GPU compute / graphics PIDs (`external_compute_pids`, `external_graphics_pids`)
    - Sustained external foreground CPU (`>= cpu_engage_cores` for `engage_samples=2`)
    - Host memory pressure (`ram_available_gib < min_available_gib`) or Linux PSI memory
      pressure (`psi.memory_some_avg10 >= psi_mem_threshold`)
    - Interactive `/v1` request priority over `/background/v1` (`background_allowed=False`
      without stopping the Strata owner serving `/v1`)
    """

    def __init__(
        self,
        *,
        input_hold_s: float = 60.0,
        cpu_engage_cores: float = 0.15,
        cpu_release_cores: float = 0.05,
        min_available_gib: float = 4.0,
        recovery_s: float = 5.0,
        max_age_s: float = 1.0,
        engage_samples: int = 2,
        psi_mem_threshold: float = 10.0,
        psi_cpu_threshold: float | None = None,
        interactive_cooldown_s: float = 0.0,
        ignored_identities: Iterable[tuple[int, int]] = (),
    ) -> None:
        super().__init__(
            input_hold_s=input_hold_s,
            cpu_engage_cores=cpu_engage_cores,
            cpu_release_cores=cpu_release_cores,
            min_available_gib=min_available_gib,
            recovery_s=recovery_s,
            max_age_s=max_age_s,
            engage_samples=engage_samples,
            ignored_identities=tuple(ignored_identities),
        )
        if not number(psi_mem_threshold) or psi_mem_threshold <= 0:
            raise ValueError("psi_mem_threshold must be a positive finite number")
        if psi_cpu_threshold is not None and (not number(psi_cpu_threshold) or psi_cpu_threshold <= 0):
            raise ValueError("psi_cpu_threshold must be None or a positive finite number")
        if not number(interactive_cooldown_s) or interactive_cooldown_s > 3600:
            raise ValueError("interactive_cooldown_s must be between 0 and 3600")
        self.psi_mem_threshold = float(psi_mem_threshold)
        self.psi_cpu_threshold = float(psi_cpu_threshold) if psi_cpu_threshold is not None else None
        self.interactive_cooldown_s = float(interactive_cooldown_s)
        self.background_allowed = False
        self.background_reason = "awaiting_activity_sample"
        self.interactive_active = False
        self._background_clear_since: float | None = None

    def _invalid(self, reason: str) -> bool:
        self.background_allowed = False
        self.background_reason = reason
        self._background_clear_since = None
        return super()._invalid(reason)

    def allows_class(self, work_class: str) -> bool:
        """Return admission status for `'normal'` vs `'background'` work class."""
        if work_class == "background":
            return bool(self.allowed and self.background_allowed)
        return bool(self.allowed)

    def observe(self, sample: Any, now: float) -> bool:
        if not number(now) or (self.last_now is not None and now < self.last_now):
            return self._invalid("activity_clock_regressed")
        self.last_now = now
        if not isinstance(sample, dict) or sample.get("errors"):
            return self._invalid("activity_unavailable")
        stamp = sample.get("monotonic_s")
        if not number(stamp) or not 0 <= now - stamp <= self.max_age_s:
            return self._invalid("activity_stale")
        if self.last is not None:
            previous = self.last["monotonic_s"]
            if stamp < previous:
                return self._invalid("activity_regressed")
            if stamp == previous:
                if sample != self.last:
                    return self._invalid("activity_conflict")
                return self.allowed
            if stamp - previous > self.max_age_s:
                self._invalid("activity_gap")

        foreground = sample.get("foreground", {})
        host = sample.get("host", {})
        if not isinstance(foreground, dict) or not isinstance(host, dict):
            return self._invalid("activity_unavailable")
        identity = foreground.get("pid"), foreground.get("creation_time_100ns")
        idle = sample.get("session_input_idle_s")
        cpu = foreground.get("cpu_cores_used")
        ram, commit = host.get("ram_available_gib"), host.get("commit_available_gib")
        if (
            foreground.get("valid") is not True
            or any(type(v) is not int or v <= 0 for v in identity)
            or not all(number(v) for v in (idle, ram, commit))
        ):
            return self._invalid("activity_unavailable")
        if cpu is not None and not number(cpu):
            return self._invalid("activity_unavailable")

        ignored = identity in self.ignored
        interactive_v1 = bool(sample.get("interactive_requests_active", False))
        self.interactive_active = interactive_v1
        recent = not ignored and not interactive_v1 and idle <= self.input_hold_s
        if cpu is None and not recent and not ignored:
            return self._invalid("activity_cpu_warming")

        psi = sample.get("psi") if isinstance(sample.get("psi"), dict) else {}
        psi_mem = psi.get("memory_some_avg10")
        psi_mem_full = psi.get("memory_full_avg10")
        psi_cpu = psi.get("cpu_some_avg10")
        if psi_mem is not None and not number(psi_mem):
            return self._invalid("activity_unavailable")
        if psi_mem_full is not None and not number(psi_mem_full):
            return self._invalid("activity_unavailable")
        if psi_cpu is not None and not number(psi_cpu):
            return self._invalid("activity_unavailable")

        gpu = sample.get("gpu") if isinstance(sample.get("gpu"), dict) else {}
        ext_compute = gpu.get("external_compute_pids") or ()
        ext_graphics = gpu.get("external_graphics_pids") or ()
        external_gpu = bool(ext_compute or ext_graphics)

        self.last = deepcopy(sample)

        cpu_busy = not ignored and cpu is not None and cpu >= self.cpu_engage_cores
        ram_pressure = min(ram, commit) < self.min_available_gib
        restoring_active = bool(sample.get("adapter_restoring_active", False))
        abundant_ram = min(ram, commit) >= max(self.min_available_gib * 2.0, self.min_available_gib + 4.0)
        # During a large mmap adapter restore (plus its 15s avg10 decay window) with abundant
        # MemAvailable and zero external contenders, sequential clean file-cache reclaim raises
        # /proc/pressure/memory `some avg10` without real memory contention; gate on `full avg10`
        # (system-wide thrashing) while keeping `ram_pressure` and steady-state `some avg10` strict.
        if restoring_active and abundant_ram and not external_gpu and not cpu_busy and not recent:
            psi_mem_pressure = psi_mem_full is not None and psi_mem_full >= self.psi_mem_threshold
        else:
            psi_mem_pressure = psi_mem is not None and psi_mem >= self.psi_mem_threshold
        psi_cpu_pressure = (
            self.psi_cpu_threshold is not None
            and psi_cpu is not None
            and psi_cpu >= self.psi_cpu_threshold
        )
        busy = recent or cpu_busy or external_gpu or psi_cpu_pressure
        clear = (
            not ram_pressure
            and not psi_mem_pressure
            and not external_gpu
            and not psi_cpu_pressure
            and (ignored or (not recent and cpu is not None and cpu <= self.cpu_release_cores))
        )

        if ram_pressure or psi_mem_pressure or busy:
            self.allowed = False
            self.background_allowed = False
            self.clear_since = None
            self._background_clear_since = None
            self.busy_samples += 1
            if ram_pressure:
                self.reason = "host_memory_pressure"
            elif psi_mem_pressure:
                self.reason = "psi_memory_pressure"
            elif external_gpu:
                self.reason = "external_gpu_contention"
            elif psi_cpu_pressure:
                self.reason = "psi_cpu_pressure"
            else:
                self.reason = "foreground_activity"
            self.background_reason = self.reason
            if ram_pressure or psi_mem_pressure or external_gpu or self.busy_samples >= self.engage_samples:
                self.yield_requested = True
            return False

        self.busy_samples = 0
        if not clear:
            self.allowed = False
            self.background_allowed = False
            self.clear_since = None
            self._background_clear_since = None
            self.reason = "foreground_recovery_margin"
            self.background_reason = self.reason
            return False

        if self.clear_since is None:
            self.clear_since = stamp
        self.allowed = (stamp - self.clear_since) >= self.recovery_s
        self.reason = "foreground_clear" if self.allowed else "foreground_recovery_dwell"
        if self.allowed:
            self.yield_requested = False

        if interactive_v1:
            self.background_allowed = False
            self.background_reason = "interactive_v1_active"
            self._background_clear_since = None
        elif not self.allowed:
            self.background_allowed = False
            self.background_reason = self.reason
            self._background_clear_since = None
        else:
            if self._background_clear_since is None:
                self._background_clear_since = stamp
            self.background_allowed = (stamp - self._background_clear_since) >= self.interactive_cooldown_s
            self.background_reason = (
                "foreground_clear" if self.background_allowed else "interactive_cooldown"
            )

        return self.allowed


__all__ = [
    "ColabContentionPolicy",
    "DEFAULT_SUPERVISOR_DAEMONS",
    "LinuxActivityReader",
    "LinuxDeltas",
    "is_supervisor_process",
    "parse_proc_stat_cpu",
    "parse_psi_file",
    "read_psi",
]
