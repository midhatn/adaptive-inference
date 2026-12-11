# SPDX-License-Identifier: Apache-2.0
"""Headless persistent Colab host composing Gateway, DemandRegistry, Mailbox, and Strata.

Explicitly avoids Windows-only `desktop/*` modules (`LoadAwareController`,
`load_feasibility.preview()`, Win32 `owned_job`, Tk GUI). Uses `ColabCapacityController`
for container RAM, NVML VRAM, and disk capacity gating with structured
`waiting_reason="insufficient_resources"` and `capacity_deficit` reporting,
authenticated `0600` bearer-token loopback control API, and unclean-crash
orphan-PGID + `TaskStore` reconciliation recovery.
"""
from __future__ import annotations

import asyncio
import contextlib
from copy import deepcopy
from datetime import datetime, timezone
import errno
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import socket
import stat
import threading
import time
from typing import Any, Callable
import uuid
from urllib.parse import urlsplit

from aiohttp import web

from adaptive_inference.colab.boot_state import (
    assert_local_posix_storage,
    observe_linux_boot,
    open_local_task_store,
    restore_state_snapshot,
    sync_state_snapshot,
)
from adaptive_inference.colab.linux_activity import (
    ColabContentionPolicy,
    LinuxActivityReader,
)
from adaptive_inference.colab.posix_process import (
    PosixOps,
    PosixProcessHandle,
    is_port_free,
    list_pgid_pids,
)
from adaptive_inference.colab.llamacpp_adapter import (
    DEFAULT_LLAMACPP_HOST,
    DEFAULT_LLAMACPP_PORT,
    LlamaCppLinuxAdapter,
)
from adaptive_inference.colab.strata_adapter import (
    DEFAULT_STRATA_HOST,
    DEFAULT_STRATA_PORT,
    StrataLinuxAdapter,
)
from adaptive_inference.config import Config
from adaptive_inference.control_mailbox import COMMANDS, ControlBlocked, Mailbox
from adaptive_inference.demand import (
    NAMESPACE as DEMAND_NAMESPACE,
    DemandIdentity,
    DemandRegistry,
    Registration,
)
from adaptive_inference.gateway import GATEWAY, create_app
from adaptive_inference.handoff import HandoffController, ToolRequirements, number
from adaptive_inference.scheduler import AdmissionError
from adaptive_inference.task_store import ReconciliationRequired, TaskStore

_GIB = 1024 * 1024 * 1024
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
SUPPORTED_COLAB_BACKENDS: frozenset[str] = frozenset({"llamacpp", "strata"})


def _validate_loopback_host(host: Any) -> str:
    if not isinstance(host, str):
        raise ValueError(
            f"ColabHost control_host must be loopback (127.0.0.1, ::1, or localhost), got {host!r}"
        )
    normalized = host.strip().lower()
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if normalized not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"ColabHost control_host must be loopback (127.0.0.1, ::1, or localhost), got {host!r}"
        )
    return normalized


class ColabHostError(RuntimeError):
    """Base error for ColabHost lifecycle and recovery failures."""


class UnrelatedPortOwnerError(ColabHostError):
    """Raised when backend port is held by an unrelated unverified listener."""


class HostLockError(ColabHostError):
    """Raised when another ColabHost already owns the local state directory."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class _AdvisoryDirLock:
    """Exclusive non-blocking lock file for a ColabHost local state directory."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        self.held = False
        self.pid = os.getpid()
        try:
            os.set_inheritable(self.fd, False)
            if os.fstat(self.fd).st_size == 0:
                os.write(self.fd, b"0")
            os.lseek(self.fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.held = True
        except OSError as exc:
            os.close(self.fd)
            raise HostLockError(f"Another ColabHost already owns {self.path.parent}") from exc

    def close(self) -> None:
        if self.held:
            self.held = False
            try:
                if self.pid != os.getpid():
                    return
                os.lseek(self.fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)


def _create_or_load_bearer_token(token_path: Path) -> str:
    """Create or load a `0600` bearer token file without world/group permissions."""
    token_path.parent.mkdir(parents=True, exist_ok=True)
    if token_path.exists():
        if os.name != "nt":
            mode = stat.S_IMODE(token_path.stat().st_mode)
            if mode & 0o077:
                os.chmod(token_path, 0o600)
        existing = token_path.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing

    token = secrets.token_urlsafe(32)
    tmp = token_path.with_name(f".{token_path.name}.tmp.{uuid.uuid4().hex}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(token + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    os.replace(tmp, token_path)
    if os.name != "nt":
        os.chmod(token_path, 0o600)
    return token


class ColabCapacityController(HandoffController):
    """Linux/Colab capacity-gating `HandoffController` without Windows LoadAwareController.

    Checks container `available_ram_gib`, `available_commit_gib`, NVML `available_vram_mib`,
    and optional `disk_free_gib` against `restore_requirements` and `ToolRequirements`.
    When insufficient, sets `waiting_reason = "insufficient_resources"` and records
    structured `capacity_deficit` without spinning or weakening quality.
    """

    def __init__(
        self,
        adapter: Any,
        policy: ColabContentionPolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        demand: DemandRegistry | None = None,
        idle_grace_s: float = 30.0,
        demand_max_age_s: float = 1.0,
        restore_requirements: ToolRequirements | None = None,
        restore_disk_gib: float = 0.0,
        disk_path: Path | str | None = None,
        disk_usage_fn: Callable[[Path | str], Any] = shutil.disk_usage,
        on_verified_owner: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(
            adapter,
            policy or ColabContentionPolicy(),
            clock=clock,
            demand=demand,
            idle_grace_s=idle_grace_s,
            demand_max_age_s=demand_max_age_s,
            restore_requirements=restore_requirements,
            on_verified_owner=on_verified_owner,
        )
        if not number(restore_disk_gib):
            raise ValueError("restore_disk_gib must be finite and >= 0")
        self.restore_disk_gib = float(restore_disk_gib)
        self.disk_path = Path(disk_path) if disk_path is not None else None
        self._disk_usage_fn = disk_usage_fn
        self.waiting_reason: str | None = None
        self.capacity_deficit: dict[str, Any] | None = None
        self._tool_pgid_lock = threading.Lock()
        self._active_tool_pgids: dict[str, set[int]] = {}

    def register_active_tool_pgid(self, grant_token: str, pgid: int) -> None:
        """Register an active managed tool child PGID for LinuxActivityReader exclusion."""
        if not isinstance(grant_token, str) or not grant_token.strip():
            raise ValueError("Non-empty grant_token required")
        if type(pgid) is not int or pgid <= 0:
            raise ValueError(f"Positive integer PGID required, got {pgid!r}")
        with self._tool_pgid_lock:
            self._active_tool_pgids.setdefault(grant_token, set()).add(pgid)

    def unregister_active_tool_pgid(self, grant_token: str, pgid: int | None = None) -> None:
        """Unregister one PGID or all PGIDs associated with `grant_token`."""
        with self._tool_pgid_lock:
            if pgid is None:
                self._active_tool_pgids.pop(grant_token, None)
                return
            bucket = self._active_tool_pgids.get(grant_token)
            if bucket is None:
                return
            bucket.discard(pgid)
            if not bucket:
                self._active_tool_pgids.pop(grant_token, None)

    def clear_active_tool_pgids(self) -> None:
        """Clear all registered active tool PGIDs (used on host shutdown)."""
        with self._tool_pgid_lock:
            self._active_tool_pgids.clear()

    def active_tool_pgids(self) -> set[int]:
        """Return a thread-safe snapshot of currently registered managed tool PGIDs."""
        with self._tool_pgid_lock:
            out: set[int] = set()
            for pgids in self._active_tool_pgids.values():
                out.update(pgids)
            return out

    def owned_pgids(self) -> set[int]:
        """Return the union of Strata adapter-owned PGIDs and active managed tool PGIDs."""
        owned: set[int] = set()
        adapter_fn = getattr(self.adapter, "owned_pgids", None)
        if callable(adapter_fn):
            owned.update(int(p) for p in adapter_fn())
        owned.update(self.active_tool_pgids())
        return owned

    def complete_tool(self, grant: Any, *, owned_processes_exited: bool) -> None:
        super().complete_tool(grant, owned_processes_exited=owned_processes_exited)
        self.unregister_active_tool_pgid(grant.token)

    def _read_disk_free_gib(self, sample: dict[str, Any]) -> float | None:
        if "available_disk_gib" in sample and number(sample["available_disk_gib"]):
            return float(sample["available_disk_gib"])
        if self.disk_path is None:
            return None
        try:
            usage = self._disk_usage_fn(self.disk_path)
            free_bytes = getattr(usage, "free", None)
            if free_bytes is None and isinstance(usage, tuple) and len(usage) >= 3:
                free_bytes = usage[2]
            if free_bytes is None:
                return None
            return float(free_bytes) / _GIB
        except OSError:
            return None

    def _evaluate_capacity(
        self,
        sample: Any,
        requirements: ToolRequirements,
    ) -> tuple[bool, dict[str, Any] | None]:
        if not isinstance(sample, dict) or sample.get("complete") is not True:
            return False, {
                "required": {
                    "ram_gib": requirements.ram_gib,
                    "commit_gib": requirements.commit_gib,
                    "vram_mib": requirements.vram_mib,
                },
                "available": {},
                "deficit": {},
                "reason": "capacity_sample_incomplete",
                "unit": "MiB|GiB",
            }
        stamp = sample.get("sampled_at")
        if not number(stamp) or not 0 <= self.clock() - stamp <= self.policy.max_age_s:
            return False, {
                "required": {
                    "ram_gib": requirements.ram_gib,
                    "commit_gib": requirements.commit_gib,
                    "vram_mib": requirements.vram_mib,
                },
                "available": {},
                "deficit": {},
                "reason": "capacity_sample_stale",
                "unit": "MiB|GiB",
            }

        req_disk_gib = float(getattr(requirements, "disk_gib", 0.0) or 0.0)
        if requirements is self.restore_requirements and self.restore_disk_gib > req_disk_gib:
            req_disk_gib = self.restore_disk_gib

        required: dict[str, float] = {
            "ram_gib": float(requirements.ram_gib),
            "commit_gib": float(requirements.commit_gib),
            "vram_mib": float(requirements.vram_mib),
        }
        available: dict[str, float | None] = {
            "ram_gib": sample.get("available_ram_gib"),
            "commit_gib": sample.get("available_commit_gib"),
            "vram_mib": sample.get("available_vram_mib"),
        }
        deficit: dict[str, float] = {}

        for key in ("ram_gib", "commit_gib", "vram_mib"):
            val = available[key]
            floor = required[key]
            if not number(val):
                deficit[key] = floor
            elif val < floor:
                deficit[key] = round(float(floor) - float(val), 6)

        if req_disk_gib > 0:
            required["disk_gib"] = req_disk_gib
            disk_free = self._read_disk_free_gib(sample)
            available["disk_gib"] = disk_free
            if not number(disk_free):
                deficit["disk_gib"] = req_disk_gib
            elif disk_free < req_disk_gib:
                deficit["disk_gib"] = round(req_disk_gib - float(disk_free), 6)

        if deficit:
            return False, {
                "required": required,
                "available": available,
                "deficit": deficit,
                "unit": "MiB|GiB",
                "units": {
                    "ram_gib": "GiB",
                    "commit_gib": "GiB",
                    "vram_mib": "MiB",
                    "disk_gib": "GiB",
                },
            }
        return True, None

    def _capacity_fits(self, sample: Any, requirements: ToolRequirements) -> bool:
        fits, deficit_info = self._evaluate_capacity(sample, requirements)
        if not fits:
            self.waiting_reason = "insufficient_resources"
            self.capacity_deficit = deficit_info
            return False
        self.waiting_reason = None
        self.capacity_deficit = None
        return True

    def check_capacity_requirements(
        self,
        sample: dict[str, Any],
        requirements: ToolRequirements,
    ) -> dict[str, Any]:
        """Evaluate capacity against `requirements` and update waiting_reason / deficit."""
        fits, deficit_info = self._evaluate_capacity(sample, requirements)
        if not fits:
            self.waiting_reason = "insufficient_resources"
            self.capacity_deficit = deficit_info
        else:
            self.waiting_reason = None
            self.capacity_deficit = None
        return {
            "fits": fits,
            "waiting_reason": self.waiting_reason,
            "capacity_deficit": deepcopy(self.capacity_deficit),
        }

    def status(self) -> dict[str, Any]:
        base = super().status()
        base["waiting_reason"] = self.waiting_reason
        base["capacity_deficit"] = deepcopy(self.capacity_deficit)
        base["active_tool_pgids"] = sorted(self.active_tool_pgids())
        return base


class ColabHost:
    """Headless persistent controller host for Google Colab T4 & L4 runtimes."""

    def __init__(
        self,
        gateway_config: Config,
        *,
        local_dir: Path | str,
        adapter: StrataLinuxAdapter,
        policy: ColabContentionPolicy | None = None,
        reader: LinuxActivityReader | None = None,
        persist_dir: Path | str | None = None,
        restore_requirements: ToolRequirements | None = None,
        restore_disk_gib: float = 0.0,
        idle_grace_s: float = 30.0,
        demand_max_age_s: float = 1.0,
        control_host: str = "127.0.0.1",
        control_port: int = 0,
        control_socket_path: Path | str | None = None,
        runtime_timing: bool = False,
        owner_label: str = "colab-host",
        posix_ops: PosixOps | None = None,
        port_free_fn: Callable[[int, str], bool] | None = None,
        boot_observer_fn: Callable[[], dict[str, Any]] | None = None,
        proc_mounts_path: Path | str = Path("/proc/mounts"),
        statfs_fn: Callable[[Path], str] | None = None,
        verify_local_posix: bool = True,
        disk_usage_fn: Callable[[Path | str], Any] = shutil.disk_usage,
        clock: Callable[[], float] = time.monotonic,
        sample_interval_s: float = 0.15,
        step_interval_s: float = 0.1,
        runner_factory: Callable[..., Any] = web.AppRunner,
        tcp_site_factory: Callable[..., Any] = web.TCPSite,
        unix_site_factory: Callable[..., Any] | None = None,
    ) -> None:
        gateway_config.validate()
        if gateway_config.backend_kind not in SUPPORTED_COLAB_BACKENDS:
            raise ValueError(
                f"ColabHost requires gateway backend_kind in {sorted(SUPPORTED_COLAB_BACKENDS)}, got {gateway_config.backend_kind!r}"
            )
        self.config = gateway_config
        self.local_dir = Path(local_dir).expanduser().resolve()
        self.persist_dir = Path(persist_dir).expanduser().resolve() if persist_dir is not None else None
        self.adapter = adapter
        self.policy = policy or ColabContentionPolicy()
        self.reader = reader
        self.restore_requirements = restore_requirements or ToolRequirements(ram_gib=4.0, commit_gib=4.0, vram_mib=2048.0)
        self.restore_disk_gib = float(restore_disk_gib)
        self.control_host = _validate_loopback_host(control_host)
        self.control_port = int(control_port)
        self.control_socket_path = Path(control_socket_path) if control_socket_path is not None else None
        self.owner_label = owner_label
        self._ops = posix_ops or adapter._ops
        self._port_free_fn = port_free_fn or getattr(adapter, "_port_free_fn", is_port_free)
        self._boot_observer_fn = boot_observer_fn
        self._proc_mounts_path = Path(proc_mounts_path)
        self._statfs_fn = statfs_fn
        self._verify_local_posix = bool(verify_local_posix)
        self._disk_usage_fn = disk_usage_fn
        self._clock = clock
        self.sample_interval_s = float(sample_interval_s)
        self.step_interval_s = float(step_interval_s)
        self._runner_factory = runner_factory
        self._tcp_site_factory = tcp_site_factory
        self._unix_site_factory = unix_site_factory or getattr(web, "UnixSite", None)

        self._requester_capability = object()
        self.store: TaskStore | None = None
        self.registrations: dict[str, Registration] = {}
        self.mailboxes: dict[str, Mailbox] = {}
        self.demand: DemandRegistry | None = None
        self.reconciliation_tasks: list[dict[str, Any]] = []
        self.orphan_recovery: dict[str, Any] | None = None
        self.boot_info: dict[str, Any] | None = None

        self.controller = ColabCapacityController(
            adapter,
            self.policy,
            clock=self._clock,
            demand=None,
            idle_grace_s=idle_grace_s,
            demand_max_age_s=demand_max_age_s,
            restore_requirements=self.restore_requirements,
            restore_disk_gib=self.restore_disk_gib,
            disk_path=self.local_dir,
            disk_usage_fn=self._disk_usage_fn,
        )
        self.app = create_app(gateway_config, capacity=self.controller, runtime_timing=runtime_timing)
        self.gateway = self.app[GATEWAY]
        if runtime_timing:
            self.controller.on_verified_owner = self.gateway.activate_runtime
        self.controller.bind_scheduler(self.gateway.scheduler)
        if callable(getattr(self.adapter, "bind_scheduler_probe", None)):
            self.adapter.bind_scheduler_probe(self.gateway.scheduler.status)
        self._last_restoring_s: float | None = None
        if isinstance(self.reader, LinuxActivityReader) and self.reader._restoring_active_fn is None:
            self.reader._restoring_active_fn = self.adapter_restoring_active
        self._install_background_priority_gate()

        self.control_app: web.Application | None = None
        self.control_token: str | None = None
        self.control_token_path: Path | None = None
        self.bound_control_url: str | None = None
        self.bound_gateway_url: str | None = None

        self._dir_lock: _AdvisoryDirLock | None = None
        self._gateway_runner: web.AppRunner | None = None
        self._gateway_site: Any = None
        self._control_runner: web.AppRunner | None = None
        self._control_site: Any = None
        self._activity_thread: threading.Thread | None = None
        self._activity_stop = threading.Event()
        self._demand_task: asyncio.Task[Any] | None = None
        self._drive_task: asyncio.Task[Any] | None = None
        self._close_lock = asyncio.Lock()

        self.phase = "created"
        self.closing = False
        self.closed = False
        self.started_at: float | None = None
        self.activity: dict[str, Any] | None = None
        self.activity_error: str | None = None
        self.demand_error: str | None = None
        self.primary_error: dict[str, Any] | None = None
        self.close_result: dict[str, Any] | None = None

    def _install_background_priority_gate(self) -> None:
        """Ensure `/background/v1` defers when `/v1` interactive or contention blocks background."""
        scheduler = self.gateway.scheduler
        orig_acquire = scheduler.acquire

        async def _priority_acquire(
            request_class: str,
            predicted_s: float | None,
            disconnected: Callable[[], bool] = lambda: False,
            *,
            wait: bool = True,
        ) -> Any:
            def _bg_blocked() -> bool:
                return (not self.policy.allows_class("background")) or self.interactive_requests_active()

            if request_class == "background" and _bg_blocked():
                if not wait:
                    async with scheduler.condition:
                        scheduler.deferred += 1
                    raise AdmissionError(
                        "admission_deferred",
                        "Background admission deferred while interactive /v1 or contention is active",
                    )
                deadline = self._clock() + self.config.queue_timeout_s
                while _bg_blocked():
                    if disconnected():
                        raise AdmissionError("client_disconnected", "Client disconnected before dispatch", 499)
                    if scheduler.closing or scheduler.uncertain:
                        raise AdmissionError("backend_unavailable", "Gateway is stopping or uncertain")
                    if self._clock() >= deadline:
                        raise AdmissionError("queue_timeout", "Background priority wait expired", 504)
                    await asyncio.sleep(0.05)
            return await orig_acquire(request_class, predicted_s, disconnected, wait=wait)

        scheduler.acquire = _priority_acquire  # type: ignore[method-assign]

    def interactive_requests_active(self) -> bool:
        """Return True if any normal `/v1` request is currently active or queued."""
        sched = self.gateway.scheduler
        if sched.active is not None and sched.active.request_class == "normal":
            return True
        return any(t.request_class == "normal" for t in sched.pending.values())

    def adapter_restoring_active(self, *, decay_s: float = 15.0) -> bool:
        """Return True while the controller is restoring the adapter or within the PSI avg10 decay window."""
        now = float(self._clock())
        if self.controller.state == "restoring":
            self._last_restoring_s = now
            return True
        if self._last_restoring_s is not None and 0.0 <= (now - self._last_restoring_s) <= decay_s:
            return True
        return False

    def _backend_host_port(self) -> tuple[str, int]:
        parsed = urlsplit(self.config.backend_url)
        host = parsed.hostname or DEFAULT_LLAMACPP_HOST
        port = parsed.port or DEFAULT_LLAMACPP_PORT
        return host, port

    def _observe_boot(self) -> dict[str, Any]:
        if self._boot_observer_fn is not None:
            return self._boot_observer_fn()
        if Path("/proc/sys/kernel/random/boot_id").is_file():
            return observe_linux_boot()
        return {
            "source": "portable-host-fallback.v1",
            "boot_id": "00000000-0000-4000-8000-000000000000",
            "btime": 1,
            "hostname": socket.gethostname() or "localhost",
            "colab_release_tag": os.environ.get("COLAB_RELEASE_TAG"),
            "cgroup": None,
        }

    def _recover_orphans_and_port(self, *, allow_live_adapter: bool = False) -> dict[str, Any]:
        """Verify persisted runtime owner; terminate only verified owned orphan PGIDs."""
        backend_host, backend_port = self._backend_host_port()
        owner_file = self.local_dir / "runtime-owner.json"
        live_handle = getattr(self.adapter, "_handle", None) if allow_live_adapter else None
        result: dict[str, Any] = {
            "checked_at": time.time(),
            "persisted_record_found": owner_file.is_file(),
            "orphan_terminated": False,
            "orphan_exited_or_reused": False,
            "unrelated_port_owner": False,
            "port_free": None,
            "details": None,
        }

        if owner_file.is_file():
            try:
                rec = json.loads(owner_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ColabHostError(f"Corrupt runtime-owner.json at {owner_file}: {exc}") from exc

            if isinstance(rec, dict) and rec.get("active") is True:
                pid = rec.get("pid")
                pgid = rec.get("pgid")
                starttime = rec.get("starttime_ticks")
                if (
                    live_handle is not None
                    and live_handle.pid == pid
                    and live_handle.pgid == pgid
                    and live_handle.starttime_ticks == starttime
                    and live_handle.poll() is None
                ):
                    result["port_free"] = bool(self._port_free_fn(backend_port, backend_host))
                    result["details"] = {"live_adapter_attached": True, "pid": pid}
                    self.orphan_recovery = result
                    return result
                if (
                    type(pid) is int
                    and pid > 0
                    and type(pgid) is int
                    and pgid > 0
                    and type(starttime) is int
                    and starttime >= 0
                ):
                    try:
                        st = self._ops.read_stat(pid)
                        if st.starttime_ticks == starttime and st.pgid == pgid:
                            pidfd = None
                            if self._ops.pidfd_open is not None:
                                with contextlib.suppress(OSError):
                                    pidfd = self._ops.pidfd_open(pid, 0)
                            handle = PosixProcessHandle(
                                process=_OrphanProcessShim(pid, pgid, self._ops),
                                pid=pid,
                                pgid=pgid,
                                pidfd=pidfd,
                                starttime_ticks=starttime,
                                label="recovered-orphan",
                                ops=self._ops,
                            )
                            try:
                                proof = handle.terminate_group(grace_s=5.0)
                                result["orphan_terminated"] = bool(proof["exited"])
                                result["details"] = proof
                            finally:
                                handle.close()
                            rec["active"] = False
                            rec["recovered_orphan"] = True
                            owner_file.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
                        else:
                            result["orphan_exited_or_reused"] = True
                            rec["active"] = False
                            rec["orphan_note"] = "pid_reused_mismatch"
                            owner_file.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
                    except (FileNotFoundError, ProcessLookupError, ValueError):
                        result["orphan_exited_or_reused"] = True
                        rec["active"] = False
                        rec["orphan_note"] = "process_absent"
                        owner_file.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")

        port_free = bool(self._port_free_fn(backend_port, backend_host))
        result["port_free"] = port_free
        if not port_free:
            result["unrelated_port_owner"] = True
            self.orphan_recovery = result
            raise UnrelatedPortOwnerError(
                f"Backend port {backend_host}:{backend_port} is occupied by an unrelated or unverified listener"
            )
        self.orphan_recovery = result
        return result

    def _scan_and_register_store_tasks(self) -> None:
        assert self.store is not None
        self.registrations.clear()
        self.mailboxes.clear()
        self.reconciliation_tasks.clear()

        with self.store._connection() as db:
            rows = db.execute("SELECT task_id FROM tasks ORDER BY task_id").fetchall()
            task_ids = [row[0] for row in rows if not str(row[0]).startswith("control.")]

        for task_id in task_ids:
            cp = self.store.load(task_id)
            if cp.operation is not None or cp.requires_reconciliation:
                self.reconciliation_tasks.append(
                    {
                        "task_id": cp.task_id,
                        "revision": cp.revision,
                        "requires_reconciliation": True,
                        "operation": deepcopy(cp.operation),
                    }
                )
            decl = cp.metadata.get(DEMAND_NAMESPACE)
            if isinstance(decl, dict) and {"registration_id", "task_id", "owner_id", "arrived_at_utc"} <= decl.keys():
                ident = DemandIdentity(
                    registration_id=decl["registration_id"],
                    task_id=decl["task_id"],
                    owner_id=decl["owner_id"],
                    arrived_at_utc=decl["arrived_at_utc"],
                )
                reg = Registration(self.store, ident)
                self.registrations[task_id] = reg
                self.mailboxes[task_id] = Mailbox(
                    DemandRegistry([reg]),
                    ident.registration_id,
                    requester_capability=self._requester_capability,
                )

        self._rebuild_demand_registry_sync()

    def _rebuild_demand_registry_sync(self) -> None:
        registry = DemandRegistry(self.registrations.values())
        self.demand = registry
        self.controller.demand = registry
        self.controller._demand_rows = ()
        self.controller._demand_stamp = None
        self.controller._demand_valid = False
        self.controller._demand_revisions = {}
        self.controller._idle_since = None

    async def _rebuild_demand_registry_locked(self) -> None:
        async with self.controller.lock, self.controller._demand_lock:
            self._rebuild_demand_registry_sync()

    def _sync_snapshot_sync(self) -> dict[str, Any] | None:
        if self.persist_dir is None:
            return None
        return sync_state_snapshot(
            self.local_dir,
            self.persist_dir,
            proc_mounts_path=self._proc_mounts_path,
            statfs_fn=self._statfs_fn,
            verify_local_posix=self._verify_local_posix,
        )

    async def sync_snapshot(self) -> dict[str, Any] | None:
        if self.persist_dir is None:
            return None
        return await asyncio.to_thread(self._sync_snapshot_sync)

    async def new_task(
        self,
        task_id: str,
        prompt: str,
        *,
        max_attempts: int = 3,
        metadata: dict[str, Any] | None = None,
        initial_demand: str = "waiting",
    ) -> dict[str, Any]:
        """Create a durable task in local `TaskStore` and register demand + mailbox."""
        if self.store is None:
            raise ColabHostError("ColabHost has not started")
        if initial_demand not in ("active", "waiting", "paused"):
            raise ValueError("initial_demand must be active, waiting, or paused")

        reg_id = f"reg-{task_id}"
        ident = DemandIdentity(
            registration_id=reg_id,
            task_id=task_id,
            owner_id=self.owner_label,
            arrived_at_utc=_utc_now_iso(),
        )
        merged_meta = dict(metadata or {})
        merged_meta[DEMAND_NAMESPACE] = ident.metadata()
        cp = self.store.create(task_id, prompt, max_attempts=max_attempts, metadata=merged_meta)
        reg = Registration(self.store, ident)
        single_reg = DemandRegistry([reg])
        with self.store.claim(task_id, expected_revision=cp.revision, owner_id=self.owner_label) as owned:
            cp = single_reg.transition(
                reg_id,
                owned,
                initial_demand,
                expected_revision=owned.checkpoint.revision,
                updated_at_utc=_utc_now_iso(),
                reason="task_created",
            )
        mailbox = Mailbox(single_reg, reg_id, requester_capability=self._requester_capability)
        self.registrations[task_id] = reg
        self.mailboxes[task_id] = mailbox
        await self._rebuild_demand_registry_locked()
        await self.controller.refresh_demand()
        await self.sync_snapshot()
        return {
            "task_id": task_id,
            "registration_id": reg_id,
            "revision": cp.revision,
            "demand_state": initial_demand,
        }

    def _get_mailbox(self, task_id: str) -> Mailbox:
        if task_id not in self.mailboxes:
            raise KeyError(f"Unknown task_id: {task_id!r}")
        return self.mailboxes[task_id]

    async def _submit_control(
        self,
        task_id: str,
        command: str,
        *,
        request_id: str | None = None,
        consume_if_unclaimed: bool = True,
    ) -> dict[str, Any]:
        if self.store is None:
            raise ColabHostError("ColabHost has not started")
        mailbox = self._get_mailbox(task_id)
        req_id = request_id or f"{command}-{uuid.uuid4().hex[:12]}"
        receipt = mailbox.submit(self._requester_capability, req_id, command)
        if not isinstance(receipt, dict):
            return {"recorded": False, "reason": getattr(receipt, "reason", "not_recorded"), "request_id": req_id}

        if consume_if_unclaimed:
            cp = self.store.load(task_id)
            if cp.owner_epoch is None and cp.operation is None and not cp.requires_reconciliation and cp.state["status"] == "pending":
                with self.store.claim(task_id, expected_revision=cp.revision, owner_id=self.owner_label) as owned:
                    mailbox.consume(owned, updated_at_utc=_utc_now_iso())
                receipt = mailbox.status(req_id)

        await self.controller.refresh_demand()
        await self.sync_snapshot()
        return receipt

    async def pause_task(self, task_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        return await self._submit_control(task_id, "pause", request_id=request_id)

    async def resume_task(self, task_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        return await self._submit_control(task_id, "resume", request_id=request_id)

    async def cancel_task(self, task_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        return await self._submit_control(task_id, "cancel", request_id=request_id)

    async def continue_task(
        self,
        task_id: str,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Continue a paused/waiting task; refuses tasks awaiting crash reconciliation."""
        if self.store is None:
            raise ColabHostError("ColabHost has not started")
        cp = self.store.load(task_id)
        if cp.requires_reconciliation or cp.operation is not None:
            raise ReconciliationRequired(
                f"Task {task_id!r} requires explicit reconciliation before continuation"
            )
        return await self._submit_control(task_id, "resume", request_id=request_id)

    def _effective_host_phase(self) -> tuple[str, str | None]:
        if self.primary_error is not None or self.controller.fault is not None:
            return "fault", "fault"
        if self.closed:
            return "closed", None
        if self.closing:
            return "stopping", "stop_requested"
        state = self.controller.state
        if state == "uninitialized":
            return "starting", "initializing"
        if state in ("draining", "releasing", "restoring"):
            return state, self.controller.waiting_reason or "transitioning"
        if self.controller():
            return "ready", None
        if self.controller.waiting_reason == "insufficient_resources":
            return "parked", "insufficient_resources"
        reason = self.policy.reason
        if reason in (
            "host_memory_pressure",
            "psi_memory_pressure",
            "psi_cpu_pressure",
            "activity_unavailable",
            "activity_stale",
        ):
            return "parked", "insufficient_resources" if reason.endswith("pressure") else reason
        if reason in (
            "foreground_activity",
            "external_gpu_contention",
            "foreground_recovery_margin",
            "foreground_recovery_dwell",
        ):
            return "parked", "foreground"
        if state == "parked":
            return "parked", self.controller.waiting_reason or "awaiting_demand"
        return state, self.controller.waiting_reason

    def snapshot(self) -> dict[str, Any]:
        host_phase, waiting_reason = self._effective_host_phase()
        tasks_summary: list[dict[str, Any]] = []
        if self.store is not None:
            for tid, reg in self.registrations.items():
                try:
                    cp = self.store.load(tid)
                    obs = self.demand.observe(reg.identity.registration_id) if self.demand else None
                    tasks_summary.append(
                        {
                            "task_id": tid,
                            "revision": cp.revision,
                            "status": cp.state["status"],
                            "attempts": cp.state["attempts"],
                            "requires_reconciliation": cp.requires_reconciliation,
                            "inflight": cp.operation is not None,
                            "demand_state": obs.state if obs else None,
                            "demand_reason": obs.reason if obs else None,
                        }
                    )
                except Exception:
                    continue

        return {
            "schema": "adaptive.colab-host.v1",
            "observed_at": time.time(),
            "host_pid": os.getpid(),
            "running": not self.closed,
            "host_phase": host_phase,
            "waiting_reason": waiting_reason,
            "capacity_deficit": deepcopy(self.controller.capacity_deficit),
            "controller": self.controller.status(),
            "scheduler": self.gateway.scheduler.status(),
            "activity": deepcopy(self.activity),
            "activity_error": self.activity_error,
            "demand_error": self.demand_error,
            "primary_error": deepcopy(self.primary_error),
            "tasks": tasks_summary,
            "requires_reconciliation": deepcopy(self.reconciliation_tasks),
            "orphan_recovery": deepcopy(self.orphan_recovery),
            "boot": deepcopy(self.boot_info),
            "gateway_url": self.bound_gateway_url,
            "control_url": self.bound_control_url,
            "owner_id": (self.controller.identity or {}).get("owner_id"),
        }

    def _build_control_app(self, token: str) -> web.Application:
        @web.middleware
        async def _auth(request: web.Request, handler: Callable[[web.Request], Any]) -> web.StreamResponse:
            if request.headers.get("Origin"):
                return web.json_response(
                    {"error": {"code": "origin_not_allowed", "message": "Origin header rejected"}},
                    status=403,
                )
            supplied = request.headers.get("Authorization", "")
            expected = f"Bearer {token}"
            if not hmac.compare_digest(supplied, expected):
                return web.json_response(
                    {"error": {"code": "unauthorized", "message": "Valid bearer token required"}},
                    status=401,
                )
            return await handler(request)

        app = web.Application(middlewares=[_auth])

        async def _status(_request: web.Request) -> web.Response:
            snap = self.snapshot()
            snap["waiting_insufficient_resources"] = snap["waiting_reason"] == "insufficient_resources"
            return web.json_response(snap)

        async def _read_body(request: web.Request) -> dict[str, Any]:
            raw = await request.read()
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        async def _new_task(request: web.Request) -> web.Response:
            try:
                body = await _read_body(request)
                res = await self.new_task(
                    body["task_id"],
                    body["prompt"],
                    max_attempts=int(body.get("max_attempts", 3)),
                    metadata=body.get("metadata"),
                    initial_demand=body.get("initial_demand", "waiting"),
                )
                return web.json_response(res, status=201)
            except (KeyError, ValueError, TypeError) as exc:
                return web.json_response({"error": {"code": "invalid_request", "message": str(exc)}}, status=400)

        async def _task_cmd(command: str, request: web.Request) -> web.Response:
            try:
                body = await _read_body(request)
                task_id = body["task_id"]
                req_id = body.get("request_id")
                if command == "pause":
                    res = await self.pause_task(task_id, request_id=req_id)
                elif command == "resume":
                    res = await self.resume_task(task_id, request_id=req_id)
                elif command == "cancel":
                    res = await self.cancel_task(task_id, request_id=req_id)
                elif command == "continue":
                    res = await self.continue_task(task_id, request_id=req_id)
                else:
                    raise ValueError(f"Unsupported command: {command}")
                return web.json_response(res)
            except ReconciliationRequired as exc:
                return web.json_response(
                    {"error": {"code": "reconciliation_required", "message": str(exc)}},
                    status=409,
                )
            except KeyError as exc:
                return web.json_response({"error": {"code": "not_found", "message": str(exc)}}, status=404)
            except (ValueError, TypeError, ControlBlocked) as exc:
                return web.json_response({"error": {"code": "invalid_request", "message": str(exc)}}, status=400)

        async def _stop(request: web.Request) -> web.Response:
            asyncio.create_task(self.close())
            return web.json_response({"stopping": True, "host_phase": "stopping"})

        def _make_task_handler(command: str) -> Callable[[web.Request], Any]:
            async def _handler(request: web.Request) -> web.Response:
                return await _task_cmd(command, request)
            return _handler

        app.router.add_get("/control/status", _status)
        app.router.add_post("/control/new_task", _new_task)
        app.router.add_post("/control/pause", _make_task_handler("pause"))
        app.router.add_post("/control/resume", _make_task_handler("resume"))
        app.router.add_post("/control/cancel", _make_task_handler("cancel"))
        app.router.add_post("/control/continue", _make_task_handler("continue"))
        app.router.add_post("/control/stop", _stop)
        return app

    def _start_activity_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        if self.reader is None:
            return

        def deliver(sample: dict[str, Any]) -> None:
            if not self.closed:
                self.activity = sample
                self.controller.observe(sample)

        def run() -> None:
            try:
                while not self._activity_stop.is_set():
                    sample = self.reader.sample()
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(deliver, sample)
                    self._activity_stop.wait(self.sample_interval_s)
            except BaseException as exc:
                self.activity_error = type(exc).__name__
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(deliver, {"errors": [self.activity_error]})

        self._activity_thread = threading.Thread(target=run, name="colab-activity", daemon=True)
        self._activity_thread.start()

    async def _observe_demand(self) -> None:
        try:
            while not self.closing:
                await self.controller.refresh_demand()
                await asyncio.sleep(self.step_interval_s)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            self.demand_error = type(exc).__name__
            self.controller._demand_valid = False
            raise

    async def _drive_controller(self) -> None:
        try:
            while not self.closing:
                await self.controller.step()
                await asyncio.sleep(self.step_interval_s)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            self.primary_error = {
                "type": type(exc).__name__,
                "message": str(exc),
            }
            raise

    async def start(self, *, parked: bool = True, timeout_s: float = 30.0) -> dict[str, Any]:
        """Start ColabHost: restore snapshot, recover orphans, bind gateway & control API."""
        if self.started_at is not None:
            raise RuntimeError("ColabHost may only be started once")
        if not 0.5 <= timeout_s <= 600:
            raise ValueError("timeout_s must be between 0.5 and 600")

        self.started_at = self._clock()
        self.phase = "starting"
        self.local_dir.mkdir(parents=True, exist_ok=True)
        if self._verify_local_posix:
            assert_local_posix_storage(
                self.local_dir,
                proc_mounts_path=self._proc_mounts_path,
                statfs_fn=self._statfs_fn,
            )

        self._dir_lock = _AdvisoryDirLock(self.local_dir / "host.lock")
        try:
            if (
                self.persist_dir is not None
                and not (self.local_dir / "tasks.sqlite3").exists()
                and (self.persist_dir / "LATEST").is_file()
            ):
                restore_state_snapshot(
                    self.persist_dir,
                    self.local_dir,
                    proc_mounts_path=self._proc_mounts_path,
                    statfs_fn=self._statfs_fn,
                    verify_local_posix=self._verify_local_posix,
                )

            self.boot_info = self._observe_boot()
            self._recover_orphans_and_port(allow_live_adapter=not parked)

            self.store = open_local_task_store(
                self.local_dir / "tasks.sqlite3",
                proc_mounts_path=self._proc_mounts_path,
                statfs_fn=self._statfs_fn,
            ) if self._verify_local_posix else TaskStore(self.local_dir / "tasks.sqlite3")
            self._scan_and_register_store_tasks()

            loop = asyncio.get_running_loop()
            self._start_activity_loop(loop)

            await asyncio.wait_for(self.controller.initialize(parked=parked), timeout=timeout_s)

            # Bind Gateway HTTP server
            self._gateway_runner = self._runner_factory(self.app, shutdown_timeout=30)
            await self._gateway_runner.setup()
            self._gateway_site = self._tcp_site_factory(
                self._gateway_runner,
                self.config.host,
                self.config.port,
            )
            await self._gateway_site.start()
            gw_port = self._actual_site_port(self._gateway_site, self.config.port)
            self.bound_gateway_url = f"http://{self.config.host}:{gw_port}/v1"

            # Bind authenticated Control API (0600 bearer token file)
            self.control_token_path = self.local_dir / "control.token"
            self.control_token = _create_or_load_bearer_token(self.control_token_path)
            self.control_app = self._build_control_app(self.control_token)
            self._control_runner = self._runner_factory(self.control_app, shutdown_timeout=10)
            await self._control_runner.setup()
            if self.control_socket_path is not None and self._unix_site_factory is not None and os.name != "nt":
                if self.control_socket_path.exists():
                    self.control_socket_path.unlink()
                self._control_site = self._unix_site_factory(
                    self._control_runner,
                    str(self.control_socket_path),
                )
                await self._control_site.start()
                os.chmod(self.control_socket_path, 0o600)
                self.bound_control_url = f"unix://{self.control_socket_path}"
            else:
                self._control_site = self._tcp_site_factory(
                    self._control_runner,
                    self.control_host,
                    self.control_port,
                )
                await self._control_site.start()
                ctrl_port = self._actual_site_port(self._control_site, self.control_port)
                host_part = f"[{self.control_host}]" if ":" in self.control_host else self.control_host
                self.bound_control_url = f"http://{host_part}:{ctrl_port}"

            self._demand_task = asyncio.create_task(self._observe_demand(), name="colab-demand")
            self._drive_task = asyncio.create_task(self._drive_controller(), name="colab-controller")
            self.phase = "running"
            return self.snapshot()
        except BaseException as exc:
            self.primary_error = {"type": type(exc).__name__, "message": str(exc)}
            self.phase = "fault"
            await self.close(timeout_s=10.0)
            raise

    def owned_pgids(self) -> set[int]:
        """Return all PGIDs owned by Strata and active managed tools on this host."""
        return self.controller.owned_pgids()

    @staticmethod
    def _actual_site_port(site: Any, fallback: int) -> int:
        server = getattr(site, "_server", None)
        sockets = getattr(server, "sockets", None)
        if sockets:
            return int(sockets[0].getsockname()[1])
        return int(fallback)

    async def close(self, *, timeout_s: float = 30.0) -> dict[str, Any]:
        """Cleanly stop gateway, control API, controller, Strata adapter, and sync snapshot."""
        async with self._close_lock:
            if self.closed and self.close_result is not None:
                return deepcopy(self.close_result)
            self.closing = True
            self.phase = "closing"
            deadline = self._clock() + timeout_s

            await self.gateway.scheduler.close()
            if self.controller.tool is not None:
                self.controller.tool.interruption.set()

            for task in (self._demand_task, self._drive_task):
                if task is not None and not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await asyncio.wait_for(task, timeout=max(0.1, deadline - self._clock()))

            if self._control_site is not None:
                with contextlib.suppress(Exception):
                    await self._control_site.stop()
                self._control_site = None
            if self._control_runner is not None:
                with contextlib.suppress(Exception):
                    await self._control_runner.cleanup()
                self._control_runner = None

            if self._gateway_site is not None:
                with contextlib.suppress(Exception):
                    await self._gateway_site.stop()
                self._gateway_site = None
            if self._gateway_runner is not None:
                with contextlib.suppress(Exception):
                    await self._gateway_runner.cleanup()
                self._gateway_runner = None

            self._activity_stop.set()
            if self._activity_thread is not None:
                await asyncio.to_thread(self._activity_thread.join, 2.0)

            release_proof = None
            try:
                status = await self.adapter.status()
                if status.get("running") is True and self.controller.identity is not None:
                    release_proof = await self.adapter.stop(self.controller.identity)
            except Exception as exc:
                self.primary_error = self.primary_error or {
                    "type": type(exc).__name__,
                    "message": str(exc),
                }

            with contextlib.suppress(Exception):
                await self.adapter.close()

            if self.persist_dir is not None and self.store is not None:
                with contextlib.suppress(Exception):
                    await self.sync_snapshot()

            if self._dir_lock is not None:
                self._dir_lock.close()
                self._dir_lock = None

            self.controller.clear_active_tool_pgids()
            self.closed = True
            self.phase = "closed"
            self.close_result = {
                "closed": True,
                "release": release_proof,
                "primary_error": deepcopy(self.primary_error),
                "controller_fault": self.controller.fault,
                "reconciliation_tasks": deepcopy(self.reconciliation_tasks),
            }
            return deepcopy(self.close_result)


class _OrphanProcessShim:
    """Minimal Popen-like wrapper used only for verified orphan PGID termination."""

    def __init__(self, pid: int, pgid: int, ops: PosixOps) -> None:
        self.pid = int(pid)
        self.pgid = int(pgid)
        self._ops = ops
        self._returncode: int | None = None

    def poll(self) -> int | None:
        if self._returncode is not None:
            return self._returncode
        try:
            st = self._ops.read_stat(self.pid)
        except (FileNotFoundError, ProcessLookupError, ValueError):
            self._returncode = 0
            return 0
        if st.state == "Z" or self.pid not in self._ops.list_pgid_pids(self.pgid):
            self._returncode = 0
            return 0
        return None

    def wait(self, timeout: float | None = None) -> int:
        deadline = self._ops.monotonic() + (timeout or 0.0)
        while True:
            code = self.poll()
            if code is not None:
                return code
            if timeout is None or self._ops.monotonic() >= deadline:
                raise TimeoutError("Orphan process wait timed out")
            self._ops.sleep(0.02)


__all__ = [
    "ColabCapacityController",
    "ColabHost",
    "ColabHostError",
    "HostLockError",
    "UnrelatedPortOwnerError",
]
