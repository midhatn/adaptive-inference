# SPDX-License-Identifier: Apache-2.0
"""Black-box acceptance tests for the Colab T4/L4 always-on stack.

SCOPE LABEL: Component / simulated integration tests using real loopback HTTP
(`aiohttp` gateway, control API, and loopback mock Strata HTTP server), real
`TaskStore` SQLite `DELETE`-journal persistence, real `LinuxActivityReader`,
and injected fake `PosixOps` / `LinuxNvmlReader` / `subprocess_runner`
boundaries. Portable across Windows Python 3.11.9 and Linux CI with zero skips.
"""
from __future__ import annotations

import asyncio
import contextlib
from copy import deepcopy
import ctypes as C
import hashlib
import json
from pathlib import Path
import signal
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import unittest

from aiohttp import ClientSession, web

from adaptive_inference.colab.boot_state import (
    LINUX_BOOT_SOURCE,
    NonLocalStorageError,
    assert_local_posix_storage,
    boot_digest,
    classify_persist_dir,
    create_linux_budget,
    observe_linux_boot,
    reopen_linux_budget,
    sync_state_snapshot,
    tighten_linux_budget,
)
from adaptive_inference.colab.colab_host import (
    ColabHost,
    UnrelatedPortOwnerError,
)
from adaptive_inference.colab.hermes_bridge import (
    HermesSessionAdapter,
    reconcile_colab_operation,
)
from adaptive_inference.colab.linux_activity import (
    ColabContentionPolicy,
    LinuxActivityReader,
)
from adaptive_inference.colab.linux_recipes import (
    COLAB_COMFY_IMAGE_REQUIREMENTS,
    COLAB_COMFY_VIDEO_REQUIREMENTS,
    COLAB_CPP_REQUIREMENTS_T4,
    COMFYUI_TARGET_VERSION,
    CPP_RECIPE_ID,
    CPP_TEST_NAME,
    MINIMAX_H3_VIDEO_SPEC,
    TURBO_IMAGE_SPEC,
    ComfyMediaConfig,
    InsufficientHardwareCapacityError,
    LinuxCompilerSettings,
    LinuxExecutable,
    MediaValidationTolerances,
    evaluate_audio_review_preflight,
    preflight_comfy_media_stage,
    prepare_linux_cpp_recipe,
    run_linux_cpp_recipe,
    validate_media_output,
    verify_linux_cpp_artifacts,
)
from adaptive_inference.colab.nvml_linux import (
    NVML_ERROR_NOT_FOUND,
    NVML_SUCCESS,
    LinuxNvmlReader,
)
from adaptive_inference.colab.posix_process import PosixJob, PosixOps, parse_proc_stat
from adaptive_inference.colab.profile import ColabProfile, validate_hardware_envelope
from adaptive_inference.colab.strata_adapter import (
    StrataLaunchSpec,
    StrataLinuxAdapter,
    StrataVramError,
    compute_launch_attestation,
)
from adaptive_inference.config import Config
from adaptive_inference.desktop.execution_budget import BudgetError
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_spec import BUDGET, COMPILER_SCHEMA, TaskSpec
from adaptive_inference.task_store import ReconciliationRequired, TaskStore

_GIB = 1024 * 1024 * 1024
_MIB = 1024 * 1024
_NS = 1_000_000_000
_UTC0 = 1_793_568_000 * _NS


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stat_line(
    pid: int,
    comm: str = "strata",
    *,
    pgid: int | None = None,
    utime: int = 1,
    stime: int = 1,
    starttime: int = 50000,
) -> str:
    pg = pid if pgid is None else pgid
    trailing = [
        "S", "1", str(pg), str(pg), "0", "-1", "4194304",
        "10", "0", "0", "0", str(utime), str(stime), "0",
        "0", "20", "0", "2", "0", str(starttime),
        "100000", "512",
    ]
    return f"{pid} ({comm}) " + " ".join(trailing) + "\n"


class _FakeNvmlLib:
    def __init__(self, *, name: bytes = b"Tesla T4", total_mib: int = 15360, used_mib: int = 8000) -> None:
        self.name = name
        self.total_bytes = total_mib * _MIB
        self.used_bytes = used_mib * _MIB
        self.gpu_util = 5
        self.mem_util = 5
        self.compute_procs: list[tuple[int, int]] = []
        self.graphics_procs: list[tuple[int, int]] = []

    def nvmlInit_v2(self) -> int:
        return NVML_SUCCESS

    def nvmlShutdown(self) -> int:
        return NVML_SUCCESS

    def nvmlDeviceGetCount_v2(self, count_ptr) -> int:
        count_ptr.contents.value = 1
        return NVML_SUCCESS

    def nvmlDeviceGetHandleByIndex_v2(self, index: int, handle_ptr) -> int:
        if index != 0:
            return NVML_ERROR_NOT_FOUND
        handle_ptr.contents.value = 0x1001
        return NVML_SUCCESS

    def nvmlDeviceGetName(self, handle, buf, length: int) -> int:
        C.memmove(buf, self.name, len(self.name))
        buf[len(self.name)] = b"\x00"
        return NVML_SUCCESS

    def nvmlDeviceGetMemoryInfo(self, handle, mem_ptr) -> int:
        mem_ptr.contents.total = self.total_bytes
        mem_ptr.contents.used = self.used_bytes
        mem_ptr.contents.free = self.total_bytes - self.used_bytes
        return NVML_SUCCESS

    def nvmlDeviceGetUtilizationRates(self, handle, util_ptr) -> int:
        util_ptr.contents.gpu = self.gpu_util
        util_ptr.contents.memory = self.mem_util
        return NVML_SUCCESS

    def _fill(self, procs: list[tuple[int, int]], count_ptr, buf) -> int:
        count_ptr.contents.value = len(procs)
        for idx, (pid, mem) in enumerate(procs):
            buf[idx].pid = pid
            buf[idx].usedGpuMemory = mem
            buf[idx].gpuInstanceId = 0xFFFFFFFF
            buf[idx].computeInstanceId = 0xFFFFFFFF
        return NVML_SUCCESS

    def nvmlDeviceGetComputeRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        return self._fill(self.compute_procs, count_ptr, buf)

    def nvmlDeviceGetGraphicsRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        return self._fill(self.graphics_procs, count_ptr, buf)


class _FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("proc", timeout or 0)
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


class _LoopbackMockStrata:
    """Real loopback HTTP mock Strata v0.2.28 server for black-box tests."""

    def __init__(self, nvml_lib: _FakeNvmlLib, total_mib: int = 15360) -> None:
        self.nvml_lib = nvml_lib
        self.total_mib = total_mib
        self.instance_id: str = "inst-0"
        self.launch_attestation: str = ""
        self.loaded: bool = True
        self.dispatch_order: list[str] = []
        self.vram_posts: list[dict] = []
        self.gates: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.port: int = 0

    def arm_gate(self, tag: str) -> tuple[asyncio.Event, asyncio.Event]:
        entered = asyncio.Event()
        release = asyncio.Event()
        self.gates[tag] = (entered, release)
        return entered, release

    async def start(self) -> int:
        app = web.Application()

        async def _telemetry(_req: web.Request) -> web.Response:
            return web.json_response(
                {
                    "instance": {
                        "id": self.instance_id,
                        "launch_attestation": self.launch_attestation,
                    }
                }
            )

        async def _status(_req: web.Request) -> web.Response:
            return web.json_response(
                {
                    "loaded": self.loaded,
                    "context": {"native": 65536},
                    "inference_scheduling": {"enabled": True},
                }
            )

        async def _vram(req: web.Request) -> web.Response:
            payload = await req.json()
            self.vram_posts.append(dict(payload))
            reserve = payload.get("reserve_mib")
            if reserve is None or reserve == 0:
                self.nvml_lib.used_bytes = 8000 * _MIB
            else:
                new_used = max(2048, self.total_mib - int(reserve))
                self.nvml_lib.used_bytes = new_used * _MIB
            return web.json_response({"ok": True, **payload})

        async def _chat(req: web.Request) -> web.Response:
            body = await req.json()
            tag = str(body["messages"][0]["content"])
            self.dispatch_order.append(tag)
            if tag in self.gates:
                entered, release = self.gates[tag]
                entered.set()
                await release.wait()
            return web.json_response(
                {
                    "id": f"chatcmpl-{tag}",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": f"ok:{tag}:owner={self.instance_id}",
                            },
                        }
                    ],
                }
            )

        app.router.add_get("/v1/telemetry", _telemetry)
        app.router.add_get("/v1/status", _status)
        app.router.add_post("/v1/vram", _vram)
        app.router.add_post("/v1/chat/completions", _chat)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await self._site.start()
        self.port = int(self._site._server.sockets[0].getsockname()[1])
        return self.port

    async def stop(self) -> None:
        if self._site is not None:
            with contextlib.suppress(Exception):
                await self._site.stop()
        if self._runner is not None:
            with contextlib.suppress(Exception):
                await self._runner.cleanup()


def _create_iq3s_assets(root: Path) -> tuple[Path, dict[str, Path]]:
    pack = root / "packs" / "iq3_s"
    (pack / "tokenizer").mkdir(parents=True, exist_ok=True)
    (pack / "dense.bin").write_bytes(b"dense")
    (pack / "index.txt").write_text("0\n", encoding="utf-8")
    (pack / "native_experts.txt").write_text("0\n", encoding="utf-8")
    (pack / "conversions.json").write_text('{"format":"iq3_s"}\n', encoding="utf-8")
    (pack / "tokenizer" / "tok.json").write_text("{}\n", encoding="utf-8")

    shard = root / "models" / "shard.gguf"
    shard.parent.mkdir(parents=True, exist_ok=True)
    shard.write_bytes(b"gguf")
    mmproj = root / "models" / "mmproj.gguf"
    mmproj.write_bytes(b"mmproj")

    cfg_path = root / "strata.json"
    cfg_path.write_text(
        json.dumps(
            {
                "idle_unload_s": 0,
                "max_context": 65536,
                "max_tokens": 10923,
                "reasoning_effort": "high",
                "reasoning_budget_tokens": 8192,
                "vram_elastic": True,
                "args": [
                    "--pack", str(pack),
                    "--native", str(shard),
                    "--max-context", "65536",
                    "--ple-io", "direct",
                    "--vram-elastic",
                ],
                "sampling": {"experimental_speed_projection": False},
                "vision": {"mmproj": str(mmproj)},
            }
        ),
        encoding="utf-8",
    )
    return cfg_path, {"pack": pack, "shard": shard, "mmproj": mmproj}


def _setup_fake_proc_and_cgroup(root: Path, *, ram_gib: float = 18.0) -> tuple[Path, Path]:
    proc = root / "proc"
    cg = root / "cgroup"
    (proc / "pressure").mkdir(parents=True, exist_ok=True)
    (proc / "self").mkdir(parents=True, exist_ok=True)
    (cg / "jupyter-children").mkdir(parents=True, exist_ok=True)
    (proc / "self" / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")
    (proc / "meminfo").write_text(
        f"MemTotal: {int(24 * 1024 * 1024)} kB\n"
        f"MemAvailable: {int(ram_gib * 1024 * 1024)} kB\n"
        "SwapTotal: 0 kB\nSwapFree: 0 kB\n",
        encoding="utf-8",
    )
    (proc / "stat").write_text("cpu  100 0 50 1000 0 0 0 0 0 0\nbtime 1793560000\n", encoding="utf-8")
    (proc / "pressure" / "cpu").write_text("some avg10=0.10 avg60=0.05 avg300=0.02 total=1\n", encoding="utf-8")
    (proc / "pressure" / "memory").write_text("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n", encoding="utf-8")
    return proc, cg


def _write_proc_pid(
    proc: Path,
    pid: int,
    comm: str,
    *,
    pgid: int | None = None,
    utime: int = 1,
    stime: int = 1,
    starttime: int = 50000,
    cmdline: list[str] | None = None,
) -> None:
    pdir = proc / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "stat").write_text(
        _stat_line(pid, comm, pgid=pgid, utime=utime, stime=stime, starttime=starttime),
        encoding="utf-8",
    )
    tokens = cmdline or [comm]
    (pdir / "cmdline").write_bytes(b"\x00".join(t.encode("utf-8") for t in tokens) + b"\x00")
    (pdir / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")


class _SteppedActivityReader:
    """Thread-safe wrapper advancing a virtual monotonic clock per LinuxActivityReader sample."""

    def __init__(
        self,
        inner: LinuxActivityReader,
        *,
        clock_box: list[float],
        clock_lock: threading.Lock,
        proc_root: Path,
        step_s: float = 0.25,
        on_tick=None,
    ) -> None:
        self._inner = inner
        self._clock_box = clock_box
        self._lock = clock_lock
        self._sample_lock = threading.Lock()
        self._proc_root = proc_root
        self._step_s = step_s
        self._on_tick = on_tick
        self._ticks = 0
        self._clock_cap: float | None = None
        self._last_sample: dict | None = None

    def set_clock_cap(self, cap: float | None) -> None:
        with self._lock:
            self._clock_cap = cap

    def sample(self) -> dict:
        with self._sample_lock:
            with self._lock:
                if (
                    self._clock_cap is not None
                    and self._clock_box[0] + self._step_s > self._clock_cap
                    and self._last_sample is not None
                ):
                    return deepcopy(self._last_sample)
                self._clock_box[0] += self._step_s
                now = self._clock_box[0]
            self._ticks += 1
            idle = 1000 + self._ticks * 20
            total_line = f"cpu  {100 + self._ticks} 0 50 {idle} 0 0 0 0 0 0\nbtime 1793560000\n"
            (self._proc_root / "stat").write_text(total_line, encoding="utf-8")
            if self._on_tick is not None:
                self._on_tick(self._ticks, now)
            sample = self._inner.sample()
            self._last_sample = deepcopy(sample)
            return sample


class _FakeSessionDB:
    """SQLite-backed fake SessionDB implementing Hermes v0.23.6 contract on local disk."""

    def __init__(self, db_path: Path, *, read_only: bool = True) -> None:
        self.db_path = Path(db_path)
        self.read_only = read_only
        self.leases: dict[str, str] = {}
        if not self.db_path.exists():
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS messages ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "session_id TEXT NOT NULL, role TEXT NOT NULL, "
                "content TEXT NOT NULL, tool_name TEXT, tool_call_id TEXT)"
            )
            conn.commit()
            conn.close()
        else:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS messages ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "session_id TEXT NOT NULL, role TEXT NOT NULL, "
                "content TEXT NOT NULL, tool_name TEXT, tool_call_id TEXT)"
            )
            conn.commit()
            conn.close()

    def resolve_resume_session_id(self, session_id: str) -> str:
        return session_id

    def get_messages_as_conversation(self, session_id: str, *, include_row_ids: bool = False) -> list[dict]:
        conn = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            rows = conn.execute(
                "SELECT id, role, content, tool_name, tool_call_id FROM messages WHERE session_id=? ORDER BY id",
                (session_id,),
            ).fetchall()
        finally:
            conn.close()
        out: list[dict] = []
        for row_id, role, content, tool_name, tool_call_id in rows:
            item: dict = {"role": role, "content": content}
            if tool_name:
                item["tool_name"] = tool_name
            if tool_call_id:
                item["tool_call_id"] = tool_call_id
            if include_row_ids:
                item["row_id"] = row_id
            out.append(item)
        return out

    def acquire_session_turn_lease(self, session_id: str, holder: str, *, wait_seconds: float = 0.0) -> bool:
        if session_id in self.leases and self.leases[session_id] != holder:
            return False
        self.leases[session_id] = holder
        return True

    def release_session_turn_lease(self, session_id: str, holder: str) -> None:
        if self.leases.get(session_id) == holder:
            del self.leases[session_id]

    def append_message(
        self,
        session_id: str,
        role: str,
        *,
        content: str,
        tool_name: str = "",
        tool_call_id: str = "",
        turn_lease_holder: str = "",
    ) -> None:
        if self.read_only:
            raise RuntimeError("SessionDB opened read-only")
        if self.leases.get(session_id) != turn_lease_holder:
            raise RuntimeError("Session turn lease not held")
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_name, tool_call_id) VALUES (?,?,?,?,?)",
                (session_id, role, content, tool_name, tool_call_id),
            )
            conn.commit()
        finally:
            conn.close()


class ColabAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    """Black-box acceptance tests covering Scenarios 1-6 (component/simulated integration)."""

    def _boot_record(self, boot_id: str, btime: int) -> dict:
        return {
            "source": LINUX_BOOT_SOURCE,
            "boot_id": boot_id,
            "btime": btime,
            "hostname": "colab-acceptance-vm",
            "colab_release_tag": "release-colab-20261208",
            "cgroup": "/jupyter-children",
        }

    def _build_adapter_and_ops(
        self,
        root: Path,
        *,
        mock_strata: _LoopbackMockStrata,
        nvml_lib: _FakeNvmlLib,
        proc_root: Path,
        clock_box: list[float],
        clock_lock: threading.Lock,
        vram_elastic: bool = True,
    ):
        cfg_path, _assets = _create_iq3s_assets(root)
        ready_file = root / "ready.json"
        procs: dict[int, _FakeProcess] = {}
        stats: dict[int, object] = {}
        pgid_members: dict[int, set[int]] = {}
        signals_sent: list[tuple[int, int]] = []
        closed_fds: list[int] = []
        port_free = [True]

        def read_clock() -> float:
            with clock_lock:
                return clock_box[0]

        def popen(cmd, **kwargs):
            pid = 900 + len(procs)
            proc = _FakeProcess(pid)
            procs[pid] = proc
            st = parse_proc_stat(_stat_line(pid, comm="strata-q4-lite", pgid=pid, starttime=70000 + pid))
            stats[pid] = st
            pgid_members[pid] = {pid}
            _write_proc_pid(proc_root, pid, "strata-q4-lite", pgid=pid, starttime=70000 + pid)
            port_free[0] = False

            attest_hex = kwargs["env"]["STRATA_OWNER_ATTEST_KEY"]
            expected = compute_launch_attestation(bytes.fromhex(attest_hex), cfg_path.read_bytes(), cmd[1:])
            mock_strata.instance_id = f"inst-{pid}"
            mock_strata.launch_attestation = expected
            ready_file.write_text(json.dumps({"pid": pid, "instance_id": f"inst-{pid}"}), encoding="utf-8")
            return proc

        def killpg(pgid: int, sig: int) -> None:
            signals_sent.append((pgid, sig))
            if pgid in procs:
                procs[pgid].returncode = -sig
            for member in list(pgid_members.get(pgid, ())):
                stats.pop(member, None)
            pgid_members.get(pgid, set()).clear()
            port_free[0] = True

        def poll_pidfd(fd: int, dt: float) -> bool:
            return any(p.returncode is not None for p in procs.values())

        def read_stat(pid: int):
            if pid not in stats:
                raise FileNotFoundError(pid)
            return stats[pid]

        ops = PosixOps(
            is_linux=True,
            popen=popen,
            pidfd_open=lambda pid, flags: 100 + pid,
            pidfd_send_signal=lambda fd, sig: None,
            poll_pidfd=poll_pidfd,
            close_fd=lambda fd: closed_fds.append(fd),
            killpg=killpg,
            getpgid=lambda pid: stats[pid].pgid,
            read_stat=read_stat,
            list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
            list_cgroup_pids=lambda rel: set(),
            prctl=lambda o, a: 0,
            monotonic=read_clock,
            sleep=lambda dt: None,
        )
        job = PosixJob("colab-acceptance-strata", ops=ops, cleanup_on_exit=False)
        spec = StrataLaunchSpec(
            executable="strata",
            config_path=cfg_path,
            ready_file=ready_file,
            port=mock_strata.port,
            mode="strata_cli",
            profile="iq3_s",
            vram_elastic=vram_elastic,
            low_ram_t4=True,
        )
        nvml = LinuxNvmlReader(library=nvml_lib, clock=read_clock)

        async def _async_sleep(dt: float) -> None:
            with clock_lock:
                clock_box[0] += dt
            await asyncio.sleep(0)

        adapter = StrataLinuxAdapter(
            spec,
            job=job,
            posix_ops=ops,
            nvml_reader=nvml,
            proc_meminfo_path=proc_root / "meminfo",
            port_free_fn=lambda p, h: port_free[0],
            pipe_fn=lambda: (40, 41),
            close_fd_fn=lambda fd: closed_fds.append(fd),
            clock=read_clock,
            async_sleep=_async_sleep,
            state_dir=root / "local_state",
        )
        return adapter, ops, stats, pgid_members, signals_sent, closed_fds, port_free, nvml

    # ------------------------------------------------------------------
    # Scenario 1: End-to-End Interactive Priority + Contention Yield + Hysteresis Resume
    # ------------------------------------------------------------------
    async def test_scenario1_interactive_priority_contention_yield_and_hysteresis_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proc_root, cg_root = _setup_fake_proc_and_cgroup(root, ram_gib=18.0)
            host_pid, host_start = 100, 10
            _write_proc_pid(proc_root, host_pid, "colab-host", pgid=host_pid, starttime=host_start)

            clock_box = [100.0]
            clock_lock = threading.Lock()
            nvml_lib = _FakeNvmlLib(total_mib=15360, used_mib=6000)
            mock_strata = _LoopbackMockStrata(nvml_lib, total_mib=15360)
            await mock_strata.start()

            try:
                adapter, ops, stats, pgids, signals_sent, closed_fds, port_free, nvml = self._build_adapter_and_ops(
                    root,
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )

                def read_clock() -> float:
                    with clock_lock:
                        return clock_box[0]

                policy = ColabContentionPolicy(
                    ignored_identities=[(host_pid, host_start)],
                    engage_samples=2,
                    recovery_s=5.0,
                    max_age_s=1.0,
                )
                host_ref: list[ColabHost] = []

                inner_reader = LinuxActivityReader(
                    proc_root=proc_root,
                    cgroup_root=cg_root,
                    nvml_reader=nvml,
                    host_pid=host_pid,
                    host_pgid=host_pid,
                    owned_pgids_fn=lambda: {h.pgid for h in adapter.job.handles},
                    interactive_active_fn=lambda: bool(host_ref and host_ref[0].interactive_requests_active()),
                    clock=read_clock,
                    clk_tck=100,
                    initial_idle_s=120.0,
                )

                # Optional simulated CPU contender state updated on each sample tick
                cpu_contender_active = [False]
                ext_cpu_pid = 8888

                def on_tick(_ticks: int, _now: float) -> None:
                    if cpu_contender_active[0]:
                        pdir = proc_root / str(ext_cpu_pid)
                        prev_utime = 0
                        if (pdir / "stat").is_file():
                            prev_utime = parse_proc_stat((pdir / "stat").read_text(encoding="utf-8")).utime_ticks
                        # +25 ticks per 0.25s = 1.0 CPU core
                        _write_proc_pid(
                            proc_root,
                            ext_cpu_pid,
                            "python3",
                            pgid=ext_cpu_pid,
                            utime=prev_utime + 25,
                            starttime=88880,
                            cmdline=["python3", "-m", "ipykernel_launcher"],
                        )

                reader = _SteppedActivityReader(
                    inner_reader,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                    proc_root=proc_root,
                    step_s=0.25,
                    on_tick=on_tick,
                )

                gw_cfg = Config(
                    host="127.0.0.1",
                    port=_free_tcp_port(),
                    backend_kind="strata",
                    backend_url=f"http://127.0.0.1:{mock_strata.port}/v1",
                    normal_boost_s=10.0,
                    queue_timeout_s=30.0,
                )
                host = ColabHost(
                    gw_cfg,
                    local_dir=root / "local_state",
                    adapter=adapter,
                    policy=policy,
                    reader=reader,
                    restore_requirements=ToolRequirements(ram_gib=4.0, commit_gib=4.0, vram_mib=2048.0),
                    idle_grace_s=120.0,
                    demand_max_age_s=2.0,
                    boot_observer_fn=lambda: self._boot_record("11111111-2222-4333-8444-555555555555", 1793560000),
                    verify_local_posix=False,
                    clock=read_clock,
                    sample_interval_s=0.015,
                    step_interval_s=0.015,
                )
                host_ref.append(host)

                first_owner = await adapter.start()
                await host.start(parked=False)
                try:
                    await host.new_task("task-always-on", "Assist user continuously", initial_demand="waiting")

                    # Wait for initial 5.0s clear recovery_s dwell so both normal & background open
                    for _ in range(120):
                        if host.controller() and policy.allows_class("background"):
                            break
                        await asyncio.sleep(0.02)
                    self.assertTrue(host.controller(), f"Host failed to open: {host.snapshot()}")
                    self.assertTrue(policy.allows_class("background"))

                    # 1a. Interactive /v1 preempts queued /background/v1 ordering
                    bg_hold_entered, bg_hold_release = mock_strata.arm_gate("bg-hold-0")
                    fg_drain_entered, fg_drain_release = mock_strata.arm_gate("fg-drain")

                    async with ClientSession() as client:
                        gw_v1 = host.bound_gateway_url
                        gw_bg = gw_v1.replace("/v1", "/background/v1")

                        req_bg_hold = asyncio.create_task(
                            client.post(gw_bg + "/chat/completions", json={"model": "iq3_s", "messages": [{"role": "user", "content": "bg-hold-0"}]})
                        )
                        await asyncio.wait_for(bg_hold_entered.wait(), timeout=5.0)

                        # Queue a background request while backend is busy
                        req_bg_queued = asyncio.create_task(
                            client.post(gw_bg + "/chat/completions", json={"model": "iq3_s", "messages": [{"role": "user", "content": "bg-queued-1"}]})
                        )
                        for _ in range(100):
                            if host.gateway.scheduler.status()["background_pending"] == 1:
                                break
                            await asyncio.sleep(0.01)
                        self.assertEqual(host.gateway.scheduler.status()["background_pending"], 1)

                        # Interactive /v1 arrives while bg-queued-1 is pending -> must jump ahead in dispatch order
                        req_fg_preempt = asyncio.create_task(
                            client.post(gw_v1 + "/chat/completions", json={"model": "iq3_s", "messages": [{"role": "user", "content": "fg-preempt-1"}]})
                        )
                        for _ in range(100):
                            if host.gateway.scheduler.status()["normal_pending"] == 1:
                                break
                            await asyncio.sleep(0.01)
                        self.assertEqual(host.gateway.scheduler.status()["normal_pending"], 1)

                        # Immediate /background/v1 admission must also defer cleanly while /v1 is active/pending
                        async with client.post(
                            gw_bg + "/chat/completions",
                            json={"model": "iq3_s", "messages": [{"role": "user", "content": "bg-imm-never-dispatched"}]},
                            headers={"X-Adaptive-Admission": "immediate", "X-Adaptive-Attempt-Id": "bg-imm-1"},
                        ) as resp_imm:
                            self.assertEqual(resp_imm.status, 503)
                            self.assertEqual(resp_imm.headers.get("X-Adaptive-Dispatch"), "not-dispatched")

                        bg_hold_release.set()
                        r0, r_fg, r_bg = await asyncio.gather(req_bg_hold, req_fg_preempt, req_bg_queued)
                        self.assertEqual(r0.status, 200)
                        self.assertEqual(r_fg.status, 200)
                        self.assertEqual(r_bg.status, 200)
                        await r0.release()
                        await r_fg.release()
                        await r_bg.release()

                        self.assertEqual(
                            mock_strata.dispatch_order,
                            ["bg-hold-0", "fg-preempt-1", "bg-queued-1"],
                        )

                        # 1b. Start an active inference request, then inject external GPU PID + sustained CPU contention
                        req_drain = asyncio.create_task(
                            client.post(gw_v1 + "/chat/completions", json={"model": "iq3_s", "messages": [{"role": "user", "content": "fg-drain"}]})
                        )
                        await asyncio.wait_for(fg_drain_entered.wait(), timeout=5.0)

                        # Inject external GPU compute PID (7777) AND sustained CPU contender (8888)
                        ext_gpu_pid = 7777
                        _write_proc_pid(
                            proc_root,
                            ext_gpu_pid,
                            "cuda-workload",
                            pgid=ext_gpu_pid,
                            utime=100,
                            starttime=77770,
                            cmdline=["python3", "train_user.py"],
                        )
                        nvml_lib.compute_procs = [(ext_gpu_pid, 2048 * _MIB)]
                        cpu_contender_active[0] = True

                        # Background closes immediately and controller enters draining (never aborts active inference)
                        for _ in range(100):
                            if policy.yield_requested and host.controller.state == "draining":
                                break
                            await asyncio.sleep(0.02)
                        self.assertFalse(policy.allows_class("background"))
                        self.assertTrue(policy.yield_requested)
                        self.assertEqual(host.controller.state, "draining")
                        self.assertEqual(signals_sent, [])
                        self.assertFalse(port_free[0])

                        # Release active inference -> drains cleanly -> verified Tier-2 stop
                        fg_drain_release.set()
                        resp_drain = await req_drain
                        self.assertEqual(resp_drain.status, 200)
                        await resp_drain.release()

                        for _ in range(120):
                            if host.controller.state == "parked":
                                break
                            await asyncio.sleep(0.02)
                        self.assertEqual(host.controller.state, "parked")
                        self.assertTrue(port_free[0])
                        self.assertGreaterEqual(len(signals_sent), 1)
                        release_events = [ev["release"] for ev in host.controller.events if "release" in ev]
                        self.assertEqual(len(release_events), 1)
                        self.assertTrue(release_events[0]["port_free"])
                        self.assertGreaterEqual(release_events[0]["confirmed_process_exits"], 1)

                        # 1c. Clear contention -> hysteresis recovery_s=5.0 prevents early start, then restores distinct owner
                        with reader._sample_lock:
                            reader.set_clock_cap(read_clock() + 3.5)
                            nvml_lib.compute_procs = []
                            cpu_contender_active[0] = False
                            for p_del in (ext_gpu_pid, ext_cpu_pid):
                                pdir = proc_root / str(p_del)
                                if pdir.is_dir():
                                    for child in pdir.iterdir():
                                        for attempt in range(10):
                                            try:
                                                child.unlink()
                                                break
                                            except PermissionError:
                                                if attempt == 9:
                                                    raise
                                                time.sleep(0.01)
                                    for attempt in range(10):
                                        try:
                                            pdir.rmdir()
                                            break
                                        except PermissionError:
                                            if attempt == 9:
                                                raise
                                            time.sleep(0.01)

                        # Wait until clear_since begins, then confirm it stays parked while < recovery_s (5.0s)
                        for _ in range(100):
                            if policy.clear_since is not None:
                                break
                            await asyncio.sleep(0.01)
                        await asyncio.sleep(0.05)
                        self.assertIsNotNone(policy.clear_since)
                        self.assertLess(read_clock() - policy.clear_since, 4.5)
                        self.assertEqual(host.controller.state, "parked")
                        reader.set_clock_cap(None)

                        for _ in range(200):
                            if host.controller.state == "ready":
                                break
                            await asyncio.sleep(0.02)
                        self.assertEqual(host.controller.state, "ready")
                        self.assertIsNotNone(host.controller.identity)
                        self.assertNotEqual(host.controller.identity["owner_id"], first_owner["owner_id"])
                        self.assertFalse(port_free[0])

                        # Restored owner serves inference cleanly
                        async with client.post(
                            gw_v1 + "/chat/completions",
                            json={"model": "iq3_s", "messages": [{"role": "user", "content": "post-resume"}]},
                        ) as resp_after:
                            self.assertEqual(resp_after.status, 200)
                            body_after = await resp_after.json()
                            self.assertIn(host.controller.identity["telemetry"]["instance"]["id"], body_after["choices"][0]["message"]["content"])
                            self.assertNotIn(first_owner["telemetry"]["instance"]["id"], body_after["choices"][0]["message"]["content"])
                finally:
                    await host.close()
            finally:
                await mock_strata.stop()

    # ------------------------------------------------------------------
    # Scenario 2: Tier-1 Elastic Shrink vs Tier-2 Full Park Separation
    # ------------------------------------------------------------------
    async def test_scenario2_tier1_elastic_shrink_vs_tier2_full_park_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proc_root, cg_root = _setup_fake_proc_and_cgroup(root, ram_gib=18.0)
            host_pid, host_start = 100, 10
            _write_proc_pid(proc_root, host_pid, "colab-host", pgid=host_pid, starttime=host_start)

            clock_box = [100.0]
            clock_lock = threading.Lock()
            nvml_lib = _FakeNvmlLib(total_mib=15360, used_mib=10000)
            mock_strata = _LoopbackMockStrata(nvml_lib, total_mib=15360)
            await mock_strata.start()

            try:
                adapter, _ops, _stats, _pgids, signals_sent, _closed_fds, port_free, nvml = self._build_adapter_and_ops(
                    root,
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                    vram_elastic=True,
                )
                def read_clock() -> float:
                    with clock_lock:
                        return clock_box[0]
                policy = ColabContentionPolicy(ignored_identities=[(host_pid, host_start)], recovery_s=0.0)
                inner_reader = LinuxActivityReader(
                    proc_root=proc_root,
                    cgroup_root=cg_root,
                    nvml_reader=nvml,
                    host_pid=host_pid,
                    host_pgid=host_pid,
                    owned_pgids_fn=lambda: {h.pgid for h in adapter.job.handles},
                    clock=read_clock,
                    clk_tck=100,
                )
                reader = _SteppedActivityReader(
                    inner_reader,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                    proc_root=proc_root,
                    step_s=0.2,
                )
                gw_cfg = Config(
                    host="127.0.0.1",
                    port=_free_tcp_port(),
                    backend_kind="strata",
                    backend_url=f"http://127.0.0.1:{mock_strata.port}/v1",
                )
                host = ColabHost(
                    gw_cfg,
                    local_dir=root / "local_state",
                    adapter=adapter,
                    policy=policy,
                    reader=reader,
                    boot_observer_fn=lambda: self._boot_record("11111111-2222-4333-8444-555555555555", 1793560000),
                    verify_local_posix=False,
                    clock=read_clock,
                    sample_interval_s=0.02,
                    step_interval_s=0.02,
                )
                owner_identity = await adapter.start()
                await host.start(parked=False)
                for _ in range(50):
                    if host.controller():
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(host.controller())

                # 2a. Active request on gateway FIFO must refuse Tier-1 shrink_vram
                fifo_entered, fifo_release = mock_strata.arm_gate("tier1-fifo-busy")
                async with ClientSession() as client:
                    req = asyncio.create_task(
                        client.post(
                            host.bound_gateway_url + "/chat/completions",
                            json={"model": "iq3_s", "messages": [{"role": "user", "content": "tier1-fifo-busy"}]},
                        )
                    )
                    await asyncio.wait_for(fifo_entered.wait(), timeout=5.0)
                    with self.assertRaisesRegex(StrataVramError, "FIFO"):
                        await adapter.shrink_vram(9000)
                    self.assertEqual(mock_strata.vram_posts, [])

                    fifo_release.set()
                    resp = await req
                    self.assertEqual(resp.status, 200)
                    await resp.release()

                # 2b. With FIFO idle, Tier-1 shrink_vram calls POST /v1/vram and checks NVML free VRAM
                # without faking stop(), port_free, or confirmed_process_exits
                shrink_receipt = await adapter.shrink_vram(9000)
                self.assertEqual(shrink_receipt["tier"], "tier1_elastic_vram_shrink")
                self.assertTrue(shrink_receipt["applied"])
                self.assertGreaterEqual(shrink_receipt["observed_free_mib"], 9000.0)
                self.assertFalse(shrink_receipt["stopped"])
                self.assertFalse(shrink_receipt["released"])
                self.assertFalse(shrink_receipt["port_free"])
                self.assertEqual(shrink_receipt["confirmed_process_exits"], 0)
                self.assertEqual(mock_strata.vram_posts[-1], {"reserve_mib": 9000, "device": 0})
                self.assertFalse(port_free[0])
                self.assertEqual(signals_sent, [])
                self.assertTrue((await adapter.status())["ready"])

                # 2c. Tier-1 restore_vram clears reserve_mib=0, still without stopping Strata
                restore_receipt = await adapter.restore_vram()
                self.assertEqual(restore_receipt["tier"], "tier1_elastic_vram_restore")
                self.assertFalse(restore_receipt["stopped"])
                self.assertFalse(restore_receipt["port_free"])
                self.assertEqual(mock_strata.vram_posts[-1], {"reserve_mib": 0, "device": 0})

                # 2d. Tier-2 full park/close actually stops Strata, frees port, and confirms process exit
                close_res = await host.close()
                release_proof = close_res["release"]
                self.assertIsNotNone(release_proof)
                self.assertEqual(release_proof["owner_id"], owner_identity["owner_id"])
                self.assertTrue(release_proof["released"])
                self.assertTrue(release_proof["port_free"])
                self.assertGreaterEqual(release_proof["confirmed_process_exits"], 1)
                self.assertTrue(port_free[0])
                self.assertGreaterEqual(len(signals_sent), 1)
            finally:
                await mock_strata.stop()

    # ------------------------------------------------------------------
    # Scenario 3: Active-Tool Interruption + Effect Reconciliation + No Duplicate Execution
    # ------------------------------------------------------------------
    async def test_scenario3_active_tool_interruption_reconciliation_and_no_duplicate_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tools_dir = root / "bin"
            tools_dir.mkdir()

            def _exe(name: str) -> LinuxExecutable:
                p = tools_dir / name
                p.write_bytes(f"#!/bin/sh\n# {name}\n".encode("utf-8"))
                return LinuxExecutable(path=p, sha256=_sha256_bytes(p.read_bytes()))

            settings = LinuxCompilerSettings(
                cmake=_exe("cmake"),
                ctest=_exe("ctest"),
                compiler=_exe("g++"),
                requirements=COLAB_CPP_REQUIREMENTS_T4,
            )
            spec = TaskSpec(
                {
                    "schema": COMPILER_SCHEMA,
                    "prompt": "Compile C++17 binary and print 23 units.",
                    "inputs": [],
                    "outputs": [],
                    "budget": dict(BUDGET),
                    "validation": {"validator": None},
                    "compiler": {
                        "recipe_id": CPP_RECIPE_ID,
                        "expected_stdout": "23 units",
                        "max_source_chars": 4096,
                        "max_runs": 4,
                    },
                }
            )
            cpp_args = {
                "recipe_id": CPP_RECIPE_ID,
                "source": '#include <iostream>\nint main(){std::cout<<"23 units";}\n',
            }

            clock = [500.0]
            original_deadline = clock[0] + 120.0
            stats: dict[int, object] = {}
            pgids: dict[int, set[int]] = {}
            procs: dict[int, _FakeProcess] = {}
            signals_sent: list[tuple[int, int]] = []
            unrelated_pgid = 99123
            stats[unrelated_pgid] = parse_proc_stat(_stat_line(unrelated_pgid, comm="user-browser", pgid=unrelated_pgid, starttime=11))
            pgids[unrelated_pgid] = {unrelated_pgid}

            # Local TaskStore + local SessionDB
            store = TaskStore(root / "tasks.sqlite3")
            session_id = "sess-cpp-acceptance-1"
            session_db = _FakeSessionDB(root / "hermes_sessions.db", read_only=False)
            initial_history = [
                {"role": "user", "content": spec.prompt},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-cpp-1",
                            "type": "function",
                            "function": {"name": "build_and_test", "arguments": '{"recipe_id":"cpp17-stdout.v1"}'},
                        }
                    ],
                },
            ]
            # Seed SessionDB with initial conversation
            conn = sqlite3.connect(session_db.db_path)
            for row in initial_history:
                conn.execute(
                    "INSERT INTO messages (session_id, role, content) VALUES (?,?,?)",
                    (session_id, row["role"], json.dumps(row)),
                )
            conn.commit()
            conn.close()
            seeded_history = session_db.get_messages_as_conversation(session_id, include_row_ids=True)

            cp0 = store.create("task-cpp-1", spec.prompt, max_attempts=4, metadata=spec.metadata())
            state_op1 = {
                "status": "pending",
                "messages": [{"role": "user", "content": spec.prompt}],
                "attempts": 1,
                "feedback": [],
                "output": "",
                "phase": "tool_running",
                "session_id": session_id,
                "native_history": seeded_history,
                "tools": [],
            }
            with store.claim("task-cpp-1", expected_revision=cp0.revision, owner_id="hermes-worker") as owned:
                cp1 = owned.begin_operation(
                    "effect",
                    details={
                        "name": "build_and_test",
                        "tool_call_id": "call-cpp-1",
                        "recipe_id": CPP_RECIPE_ID,
                        "session_id": session_id,
                    },
                    state=state_op1,
                    expected_revision=owned.checkpoint.revision,
                )
                op1 = cp1.operation["id"]

            # Prepare recipe1 and wire controller where contention injects grant.interruption mid-ctest
            ops_root = root / "ops"
            ops_root.mkdir()
            recipe1 = prepare_linux_cpp_recipe(settings, spec=spec, args=cpp_args, operation_id=op1, root=ops_root)

            # Build fake _GrantController whose ToolGrant interruption is triggered by poll_pidfd during ctest
            class _GrantController:
                def __init__(self) -> None:
                    self.tool = None
                    self.grants = []

                async def acquire_tool(self, requirements: ToolRequirements, *, timeout_s: float = 120.0):
                    from adaptive_inference.handoff import ToolGrant

                    grant = ToolGrant(token=f"grant-{len(self.grants) + 1}", requirements=requirements, deadline=clock[0] + timeout_s, granted=True)
                    self.tool = grant
                    self.grants.append(grant)
                    return grant

                def complete_tool(self, grant, *, owned_processes_exited: bool) -> None:
                    assert owned_processes_exited is True
                    self.tool = None

            controller = _GrantController()
            tool_executions = [0]
            recipe_retry_holder: list = []

            def popen(cmd, **kwargs):
                tool_executions[0] += 1
                pid = 5100 + len(procs)
                proc = _FakeProcess(pid)
                procs[pid] = proc
                is_attempt1 = len(procs) <= 3  # configure, build, ctest (interrupted during ctest!)
                if cmd[0] == str(settings.cmake.path) and "--build" in cmd:
                    target_recipe = recipe1 if is_attempt1 else recipe_retry_holder[0]
                    target_recipe.build.mkdir(parents=True, exist_ok=True)
                    (target_recipe.build / "program").write_bytes(b"\x7fELFprogram")
                if cmd[0] == str(settings.ctest.path) and is_attempt1:
                    # Stay alive in PGID until grant.interruption fires!
                    stats[pid] = parse_proc_stat(_stat_line(pid, comm="ctest", pgid=pid, starttime=1000 + pid))
                    stats[pid + 1] = parse_proc_stat(_stat_line(pid + 1, comm="program", pgid=pid, starttime=1001 + pid))
                    pgids[pid] = {pid, pid + 1}
                    return proc
                if cmd[0] == str(settings.ctest.path) and not is_attempt1:
                    target_recipe = recipe_retry_holder[0]
                    (target_recipe.build / "program.stdout").write_bytes(b"23 units")
                    (target_recipe.build / "program.exit").write_bytes(b"0")
                    (target_recipe.run / "tests.xml").write_text(
                        f'<testsuite tests="1"><testcase name="{CPP_TEST_NAME}"/></testsuite>',
                        encoding="utf-8",
                    )
                stats[pid] = parse_proc_stat(_stat_line(pid, comm="cmake", pgid=pid, starttime=1000 + pid))
                pgids[pid] = set()
                proc.returncode = 0
                return proc

            def killpg(pgid: int, sig: int) -> None:
                signals_sent.append((pgid, sig))
                if sig == getattr(signal, "SIGKILL", 9):
                    if pgid in procs:
                        procs[pgid].returncode = -9
                    for m in list(pgids.get(pgid, ())):
                        stats.pop(m, None)
                    pgids[pgid].clear()

            ctest_polls = [0]

            def poll_pidfd(fd: int, dt: float) -> bool:
                clock[0] += 0.05
                # Trigger interruption while ctest (pid 5102) is running
                if 5102 in procs and procs[5102].returncode is None:
                    ctest_polls[0] += 1
                    if ctest_polls[0] == 2 and controller.tool is not None:
                        controller.tool.interruption.set()
                return any(p.returncode is not None for p in procs.values())

            def read_stat(pid: int):
                if pid not in stats:
                    raise FileNotFoundError(pid)
                return stats[pid]

            posix_ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 700 + pid,
                poll_pidfd=poll_pidfd,
                close_fd=lambda fd: None,
                killpg=killpg,
                getpgid=lambda pid: read_stat(pid).pgid,
                read_stat=read_stat,
                list_pgid_pids=lambda pgid: set(pgids.get(pgid, ())),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda o, a: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )

            async def _asleep(dt: float) -> None:
                clock[0] += dt
                await asyncio.sleep(0)

            # Run attempt 1 -> interrupted mid-ctest
            receipt1 = await run_linux_cpp_recipe(
                controller,
                recipe1,
                task_deadline=original_deadline,
                posix_ops=posix_ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
                interrupt_grace_s=0.1,
            )
            self.assertEqual(receipt1["status"], "interrupted")
            self.assertFalse(receipt1["passed"])
            self.assertTrue(receipt1["owned_processes_exited"])
            self.assertEqual(receipt1["interrupted_pgids"], [5102])
            self.assertTrue(all(pgid == 5102 for pgid, _sig in signals_sent))
            self.assertEqual(pgids[unrelated_pgid], {unrelated_pgid})
            self.assertTrue(receipt1["durable_feedback"]["retry_allowed"])

            # Reconcile interrupted op1 -> durable feedback in TaskStore + SessionDB
            session_adapter = HermesSessionAdapter(session_db, read_only=False)
            cp_after_crash = store.load("task-cpp-1")
            self.assertTrue(cp_after_crash.requires_reconciliation)
            with store.claim("task-cpp-1", expected_revision=cp_after_crash.revision, owner_id="reconciler") as owned:
                rec1 = reconcile_colab_operation(
                    owned,
                    session_adapter,
                    expected_operation_id=op1,
                    receipt_path=recipe1.run / "receipt.json",
                )
            self.assertEqual(rec1["resolution"], "not_performed")
            self.assertTrue(rec1["retry_permitted"])
            self.assertFalse(rec1["requires_reconciliation"])
            cp_reconciled_1 = store.load("task-cpp-1")
            self.assertEqual(len(cp_reconciled_1.state["feedback"]), 1)
            self.assertEqual(len(cp_reconciled_1.state["tools"]), 0)

            # Begin retry operation op2 within the SAME original_deadline
            state_op2 = dict(cp_reconciled_1.state)
            state_op2["attempts"] = 2
            with store.claim("task-cpp-1", expected_revision=cp_reconciled_1.revision, owner_id="hermes-worker-2") as owned:
                cp2 = owned.begin_operation(
                    "effect",
                    details={
                        "name": "build_and_test",
                        "tool_call_id": "call-cpp-2",
                        "recipe_id": CPP_RECIPE_ID,
                        "session_id": session_id,
                    },
                    state=state_op2,
                    expected_revision=owned.checkpoint.revision,
                )
                op2 = cp2.operation["id"]

            recipe2 = prepare_linux_cpp_recipe(settings, spec=spec, args=cpp_args, operation_id=op2, root=ops_root)
            recipe_retry_holder.append(recipe2)
            receipt2 = await run_linux_cpp_recipe(
                controller,
                recipe2,
                task_deadline=original_deadline,
                posix_ops=posix_ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
            )
            self.assertEqual(receipt2["status"], "passed")
            self.assertTrue(receipt2["passed"])
            self.assertLess(clock[0], original_deadline)
            verified = verify_linux_cpp_artifacts(ops_root, spec=spec, args=cpp_args, operation_id=op2, result=receipt2)
            self.assertEqual(verified["stdout_sha256"], _sha256_bytes(b"23 units"))

            # Reconcile completed op2
            cp_pre_rec2 = store.load("task-cpp-1")
            with store.claim("task-cpp-1", expected_revision=cp_pre_rec2.revision, owner_id="reconciler") as owned:
                rec2 = reconcile_colab_operation(
                    owned,
                    session_adapter,
                    expected_operation_id=op2,
                    receipt_path=recipe2.run / "receipt.json",
                )
            self.assertEqual(rec2["resolution"], "completed")
            self.assertFalse(rec2["retry_permitted"])
            self.assertFalse(rec2["requires_reconciliation"])

            final_cp = store.load("task-cpp-1")
            self.assertEqual(len(final_cp.state["tools"]), 1)
            self.assertEqual(final_cp.state["tools"][0]["operation_id"], op2)

            # Verify TaskSpec oracle accepts [interrupted, passed]
            oracle = spec.compiler_completion(
                [
                    {
                        "operation_id": op1,
                        "tool_call_id": "call-cpp-1",
                        "spec_sha256": spec.sha256,
                        "recipe_id": CPP_RECIPE_ID,
                        "source_sha256": verified["source_sha256"],
                        "status": "interrupted",
                        "owned_processes_exited": True,
                    },
                    {
                        "operation_id": op2,
                        "tool_call_id": "call-cpp-2",
                        "spec_sha256": spec.sha256,
                        "recipe_id": CPP_RECIPE_ID,
                        "source_sha256": verified["source_sha256"],
                        "status": "passed",
                        "owned_processes_exited": True,
                        "stdout_sha256": receipt2["stdout_sha256"],
                        "artifact_sha256": receipt2["artifact_sha256"],
                        "test_report_sha256": receipt2["test_report_sha256"],
                    },
                ]
            )
            self.assertTrue(oracle["qualified"])

            # Repeated reconcile_colab_operation NEVER replays the completed tool or mutates SessionDB
            executions_before = tool_executions[0]
            msg_count_before = len(session_db.get_messages_as_conversation(session_id))
            with store.claim("task-cpp-1", expected_revision=final_cp.revision, owner_id="reconciler-repeat") as owned:
                with self.assertRaises(ReconciliationRequired):
                    reconcile_colab_operation(
                        owned,
                        session_adapter,
                        expected_operation_id=op2,
                        receipt_path=recipe2.run / "receipt.json",
                    )
            self.assertEqual(tool_executions[0], executions_before)
            self.assertEqual(len(session_db.get_messages_as_conversation(session_id)), msg_count_before)
            with self.assertRaises(FileExistsError):
                prepare_linux_cpp_recipe(settings, spec=spec, args=cpp_args, operation_id=op2, root=ops_root)

    # ------------------------------------------------------------------
    # Scenario 4: Insufficient-Resource Waiting + Capacity Deficit (R1/R3)
    # ------------------------------------------------------------------
    async def test_scenario4_insufficient_resource_waiting_and_capacity_deficit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            py_exe = root / "python3"
            py_exe.write_bytes(b"#!/bin/sh\n")
            comfy_cfg = ComfyMediaConfig(
                comfy_root=root / "ComfyUI",
                python_exe=LinuxExecutable(path=py_exe, sha256=_sha256_bytes(py_exe.read_bytes())),
                output_dir=root / "out",
                comfy_version=COMFYUI_TARGET_VERSION,
            )

            # T4 envelope: 11.27 GiB RAM, 0 swap, 15 GiB VRAM (15360 MiB / 14913 MiB free)
            for stage, bundle_gib, expected_model in (
                ("image", 16, TURBO_IMAGE_SPEC),
                ("video", 22, MINIMAX_H3_VIDEO_SPEC),
            ):
                with self.subTest(stage=stage):
                    with self.assertRaises(InsufficientHardwareCapacityError) as exc_ctx:
                        preflight_comfy_media_stage(
                            comfy_cfg,
                            stage=stage,
                            available_ram_gib=11.27,
                            available_commit_gib=11.27,
                            available_vram_mib=14913.0,
                            available_disk_gib=152.0,
                            bundle_bytes=bundle_gib * _GIB,
                            strata_parked_verified=True,
                        )
                    rep = exc_ctx.exception.deficit_report
                    self.assertFalse(rep["fits"])
                    self.assertEqual(rep["waiting_reason"], "insufficient_resources")
                    self.assertFalse(rep["quant_downgrade_permitted"])
                    self.assertEqual(rep["model"], expected_model)
                    self.assertIn("ram_gib", rep["capacity_deficit"]["deficit"])

            # Profile envelope confirms T4 is not comfy_media_capable
            t4_profile = ColabProfile.t4_preset()
            env_check = validate_hardware_envelope(
                t4_profile,
                available_ram_gib=11.27,
                total_vram_mib=15360.0,
                available_disk_gib=152.0,
                gpu_name="Tesla T4",
            )
            self.assertFalse(env_check["comfy_media_capable"])

            # ColabHost on T4 envelope surfaces waiting_insufficient_resources + capacity_deficit
            proc_root, cg_root = _setup_fake_proc_and_cgroup(root, ram_gib=11.27)
            host_pid, host_start = 100, 10
            _write_proc_pid(proc_root, host_pid, "colab-host", pgid=host_pid, starttime=host_start)
            clock_box = [100.0]
            clock_lock = threading.Lock()
            nvml_lib = _FakeNvmlLib(total_mib=15360, used_mib=447)
            mock_strata = _LoopbackMockStrata(nvml_lib, total_mib=15360)
            await mock_strata.start()

            try:
                adapter, _ops, _stats, _pgids, _sigs, _fds, _pf, nvml = self._build_adapter_and_ops(
                    root,
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )
                def read_clock() -> float:
                    with clock_lock:
                        return clock_box[0]
                inner_reader = LinuxActivityReader(
                    proc_root=proc_root,
                    cgroup_root=cg_root,
                    nvml_reader=nvml,
                    host_pid=host_pid,
                    host_pgid=host_pid,
                    clock=read_clock,
                    clk_tck=100,
                )
                reader = _SteppedActivityReader(
                    inner_reader,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                    proc_root=proc_root,
                    step_s=0.2,
                )
                gw_cfg = Config(
                    host="127.0.0.1",
                    port=_free_tcp_port(),
                    backend_kind="strata",
                    backend_url=f"http://127.0.0.1:{mock_strata.port}/v1",
                )
                host = ColabHost(
                    gw_cfg,
                    local_dir=root / "local_state",
                    adapter=adapter,
                    policy=ColabContentionPolicy(ignored_identities=[(host_pid, host_start)], recovery_s=0.0),
                    reader=reader,
                    restore_requirements=COLAB_COMFY_VIDEO_REQUIREMENTS,
                    boot_observer_fn=lambda: self._boot_record("11111111-2222-4333-8444-555555555555", 1793560000),
                    verify_local_posix=False,
                    clock=read_clock,
                    sample_interval_s=0.02,
                    step_interval_s=0.02,
                )
                await host.start(parked=True)
                token = (root / "local_state" / "control.token").read_text(encoding="utf-8").strip()
                headers = {"Authorization": f"Bearer {token}"}

                async with ClientSession() as client:
                    async with client.post(
                        host.bound_control_url + "/control/new_task",
                        json={"task_id": "t4-media-wait", "prompt": "Run MiniMax-H3 Ref2VA Q8"},
                        headers=headers,
                    ) as r_new:
                        self.assertEqual(r_new.status, 201)

                    for _ in range(50):
                        snap = host.snapshot()
                        if snap["waiting_reason"] == "insufficient_resources":
                            break
                        await asyncio.sleep(0.02)

                    async with client.get(host.bound_control_url + "/control/status", headers=headers) as r_st:
                        self.assertEqual(r_st.status, 200)
                        st = await r_st.json()
                        self.assertEqual(st["host_phase"], "parked")
                        self.assertTrue(st["waiting_insufficient_resources"])
                        self.assertEqual(st["waiting_reason"], "insufficient_resources")
                        self.assertGreater(st["capacity_deficit"]["deficit"]["ram_gib"], 12.0)
                        self.assertGreater(st["capacity_deficit"]["deficit"]["vram_mib"], 3000.0)
                        self.assertEqual(st["tasks"][0]["task_id"], "t4-media-wait")
                        self.assertEqual(st["tasks"][0]["status"], "pending")
                        self.assertEqual(st["tasks"][0]["demand_state"], "waiting")

                await host.close()
            finally:
                await mock_strata.stop()

    # ------------------------------------------------------------------
    # Scenario 5: Process Restart & Persisted Boot-ID Transition + Crash Orphan Recovery (M5)
    # ------------------------------------------------------------------
    async def test_scenario5_boot_id_transition_snapshot_restore_and_crash_orphan_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mounts = root / "mounts"
            mounts.write_text(
                "overlay / overlay rw,relatime 0 0\n"
                "drivefs /content/drive fuse.drivefs rw,relatime 0 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(NonLocalStorageError):
                assert_local_posix_storage("/content/drive/MyDrive/state/tasks.sqlite3", proc_mounts_path=mounts)
            self.assertEqual(
                classify_persist_dir("/content/drive/MyDrive/state", proc_mounts_path=mounts)["persistence"],
                "persistent",
            )

            proc_boot_a = root / "proc_boot_a"
            proc_boot_b = root / "proc_boot_b"
            for p_dir, b_id, btime in (
                (proc_boot_a, "11111111-2222-4333-8444-555555555555", 1793560000),
                (proc_boot_b, "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", 1793569000),
            ):
                (p_dir / "sys" / "kernel" / "random").mkdir(parents=True, exist_ok=True)
                (p_dir / "self").mkdir(parents=True, exist_ok=True)
                (p_dir / "sys" / "kernel" / "random" / "boot_id").write_text(b_id + "\n", encoding="utf-8")
                (p_dir / "stat").write_text(f"cpu  100 0 50 1000 0 0 0 0 0 0\nbtime {btime}\n", encoding="utf-8")
                (p_dir / "self" / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")

            boot_a = observe_linux_boot(proc_root=proc_boot_a, hostname_fn=lambda: "colab-m5")
            boot_b = observe_linux_boot(proc_root=proc_boot_b, hostname_fn=lambda: "colab-m5")

            # 5a. Start Host A in local_a with persist_dir, write confirmed reads/tools + SessionDB + Linux budget
            local_a = root / "local_a"
            local_b = root / "local_b"
            persist_dir = root / "persist_drive"
            proc_root, _cg = _setup_fake_proc_and_cgroup(root, ram_gib=18.0)
            clock_box = [100.0]
            clock_lock = threading.Lock()
            nvml_lib = _FakeNvmlLib()
            mock_strata = _LoopbackMockStrata(nvml_lib)
            await mock_strata.start()

            try:
                adapter_a, *_ = self._build_adapter_and_ops(
                    root / "h_a",
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )
                host_a = ColabHost(
                    Config(host="127.0.0.1", port=_free_tcp_port(), backend_kind="strata", backend_url=f"http://127.0.0.1:{mock_strata.port}/v1"),
                    local_dir=local_a,
                    persist_dir=persist_dir,
                    adapter=adapter_a,
                    boot_observer_fn=lambda: boot_a,
                    statfs_fn=lambda _p: "overlay",
                    verify_local_posix=True,
                )
                await host_a.start(parked=True)
                await host_a.new_task("task-m5", "Verify restart survival", initial_demand="waiting")
                cp_a = host_a.store.load("task-m5")
                next_state = dict(cp_a.state)
                next_state["output"] = "confirmed-read-v1"
                next_state["tools"] = [{"operation_id": "a" * 32, "status": "passed", "name": "read_file"}]
                with host_a.store.claim("task-m5", expected_revision=cp_a.revision, owner_id="host-a") as owned:
                    host_a.store.load("task-m5")
                    owned.save_checkpoint(next_state, expected_revision=owned.checkpoint.revision)

                sdb_a = _FakeSessionDB(local_a / "hermes_sessions.db", read_only=False)
                sa_a = HermesSessionAdapter(sdb_a, read_only=False)
                self.assertTrue(sa_a.acquire_turn_lease("sess-m5", "host-a"))
                sa_a.append_tool_message(
                    "sess-m5",
                    content='{"status":"passed","read":"confirmed"}',
                    tool_name="read_file",
                    tool_call_id="call-m5-1",
                    turn_lease_holder="host-a",
                )
                sa_a.release_turn_lease("sess-m5", "host-a")

                obs0 = {"utc_ns": _UTC0, "qpc_before": 100.0, "qpc_after": 102.0}
                budget = create_linux_budget(boot_info=boot_a, deadline=1000.0, observation=obs0)
                obs_stop = {"utc_ns": _UTC0 + 200 * _NS, "qpc_before": 300.0, "qpc_after": 302.0}
                stopped_budget = tighten_linux_budget(budget, boot_info=boot_a, observation=obs_stop)
                self.assertTrue(stopped_budget["clean_stop"])

                # Sync snapshot and cleanly close Host A
                await host_a.close()
                sync_state_snapshot(local_a, persist_dir, statfs_fn=lambda _p: "overlay")
                self.assertTrue((persist_dir / "LATEST").is_file())

                # Unclean budget across boot_id change must be refused, while clean_stop tightens
                obs_reopen = {"utc_ns": _UTC0 + 300 * _NS, "qpc_before": 10.0, "qpc_after": 12.0}
                with self.assertRaisesRegex(BudgetError, "clean Stop"):
                    reopen_linux_budget(budget, boot_info=boot_b, observation=obs_reopen)

                reopened_budget = reopen_linux_budget(stopped_budget, boot_info=boot_b, observation=obs_reopen)
                self.assertEqual(reopened_budget["episode"]["index"], 1)
                self.assertEqual(reopened_budget["episode"]["boot_id"], boot_digest(boot_b))
                self.assertEqual(reopened_budget["remaining_cap_ns"], 596 * _NS)

                # Boot Host B into fresh empty local_b across simulated boot_id transition
                adapter_b, *_ = self._build_adapter_and_ops(
                    root / "h_b",
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )
                host_b = ColabHost(
                    Config(host="127.0.0.1", port=_free_tcp_port(), backend_kind="strata", backend_url=f"http://127.0.0.1:{mock_strata.port}/v1"),
                    local_dir=local_b,
                    persist_dir=persist_dir,
                    adapter=adapter_b,
                    boot_observer_fn=lambda: boot_b,
                    statfs_fn=lambda _p: "overlay",
                    verify_local_posix=True,
                )
                startup_b = await host_b.start(parked=True)
                self.assertEqual(startup_b["boot"]["boot_id"], boot_b["boot_id"])
                restored_cp = host_b.store.load("task-m5")
                self.assertEqual(restored_cp.state["output"], "confirmed-read-v1")
                self.assertEqual(len(restored_cp.state["tools"]), 1)

                sa_b = HermesSessionAdapter.open(local_b / "hermes_sessions.db", session_db_cls=_FakeSessionDB, read_only=True, verify_local_posix=False)
                restored_hist = sa_b.native_history("sess-m5")
                self.assertEqual(len(restored_hist), 1)
                self.assertEqual(restored_hist[0]["tool_call_id"], "call-m5-1")
                await host_b.close()

                # 5b. Unclean Host Crash & Orphan Recovery
                local_c = root / "local_c"
                local_c.mkdir()
                adapter_c, _ops_c, stats_c, pgids_c, signals_c, _fds_c, port_free_c, _nvml_c = self._build_adapter_and_ops(
                    root / "h_c",
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )
                orphan_pid, orphan_start = 6400, 91919
                stats_c[orphan_pid] = parse_proc_stat(_stat_line(orphan_pid, comm="strata-q4-lite", pgid=orphan_pid, starttime=orphan_start))
                pgids_c[orphan_pid] = {orphan_pid}
                port_free_c[0] = False
                (local_c / "runtime-owner.json").write_text(
                    json.dumps(
                        {
                            "active": True,
                            "owner_id": "crashed-owner",
                            "pid": orphan_pid,
                            "pgid": orphan_pid,
                            "starttime_ticks": orphan_start,
                            "port": mock_strata.port,
                        }
                    ),
                    encoding="utf-8",
                )
                store_c = TaskStore(local_c / "tasks.sqlite3")
                from adaptive_inference.demand import NAMESPACE as DEMAND_NS, DemandIdentity

                ident_c = DemandIdentity("reg-c", "task-ambig", "colab-host", "2026-12-08T00:00:00Z")
                cp_c = store_c.create("task-ambig", "Run ambiguous tool", metadata={DEMAND_NS: ident_c.metadata()})
                with store_c.claim("task-ambig", expected_revision=cp_c.revision, owner_id="dead-worker") as owned:
                    owned.begin_operation("effect", details={"cmd": "ctest"}, expected_revision=owned.checkpoint.revision)

                host_c = ColabHost(
                    Config(host="127.0.0.1", port=_free_tcp_port(), backend_kind="strata", backend_url=f"http://127.0.0.1:{mock_strata.port}/v1"),
                    local_dir=local_c,
                    adapter=adapter_c,
                    boot_observer_fn=lambda: boot_b,
                    verify_local_posix=False,
                )
                startup_c = await host_c.start(parked=True)
                self.assertTrue(startup_c["orphan_recovery"]["orphan_terminated"])
                self.assertTrue(port_free_c[0])
                self.assertEqual(signals_c[0][0], orphan_pid)
                self.assertEqual([t["task_id"] for t in startup_c["requires_reconciliation"]], ["task-ambig"])

                token_c = (local_c / "control.token").read_text(encoding="utf-8").strip()
                async with ClientSession() as client:
                    async with client.post(
                        host_c.bound_control_url + "/control/continue",
                        json={"task_id": "task-ambig"},
                        headers={"Authorization": f"Bearer {token_c}"},
                    ) as resp_cont:
                        self.assertEqual(resp_cont.status, 409)
                        self.assertEqual((await resp_cont.json())["error"]["code"], "reconciliation_required")
                await host_c.close()

                # Reused PID mismatch + occupied port refuses without killing unrelated PID
                local_d = root / "local_d"
                local_d.mkdir()
                adapter_d, _ops_d, stats_d, _pgids_d, signals_d, _fds_d, port_free_d, _nvml_d = self._build_adapter_and_ops(
                    root / "h_d",
                    mock_strata=mock_strata,
                    nvml_lib=nvml_lib,
                    proc_root=proc_root,
                    clock_box=clock_box,
                    clock_lock=clock_lock,
                )
                stats_d[7771] = parse_proc_stat(_stat_line(7771, comm="other-proc", pgid=7771, starttime=999999))
                port_free_d[0] = False
                (local_d / "runtime-owner.json").write_text(
                    json.dumps(
                        {
                            "active": True,
                            "owner_id": "old-owner",
                            "pid": 7771,
                            "pgid": 7771,
                            "starttime_ticks": 11111,
                            "port": mock_strata.port,
                        }
                    ),
                    encoding="utf-8",
                )
                host_d = ColabHost(
                    Config(host="127.0.0.1", port=_free_tcp_port(), backend_kind="strata", backend_url=f"http://127.0.0.1:{mock_strata.port}/v1"),
                    local_dir=local_d,
                    adapter=adapter_d,
                    boot_observer_fn=lambda: boot_b,
                    verify_local_posix=False,
                )
                with self.assertRaises(UnrelatedPortOwnerError):
                    await host_d.start(parked=True)
                self.assertEqual(signals_d, [])
            finally:
                await mock_strata.stop()

    # ------------------------------------------------------------------
    # Scenario 6: Autonomous Media Validation Gate (R3)
    # ------------------------------------------------------------------
    def test_scenario6_autonomous_media_validation_gate_and_audio_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            media_path = Path(tmp) / "minimax_h3_out.mp4"
            media_path.write_bytes(b"mp4-fixture")
            tol = MediaValidationTolerances()

            valid_probe = json.dumps(
                {
                    "streams": [
                        {
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 960,
                            "height": 544,
                            "nb_read_frames": "141",
                            "avg_frame_rate": "24/1",
                            "start_time": "0.000000",
                            "duration": "5.875000",
                        },
                        {
                            "codec_type": "audio",
                            "codec_name": "aac",
                            "start_time": "0.000000",
                            "duration": "5.875000",
                        },
                    ],
                    "format": {"duration": "5.875000"},
                }
            ).encode("utf-8")

            sr = 16000
            tone = struct.pack("<h", 9000)
            frame_sz = 160 * 90
            good_frames = bytearray()
            for i in range(141):
                val = 15 if i < 2 else (15 + (i % 6) * 25)
                good_frames.extend(bytes([val]) * frame_sz)

            # 1. Valid coherent media passes end-to-end ffprobe/ffmpeg pipeline
            good_pcm = (b"\x00\x00" * int(0.1 * sr)) + (tone * int(5.775 * sr))

            def good_runner(cmd, **kwargs):
                if "ffprobe" in cmd[0]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=valid_probe, stderr=b"")
                if "s16le" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=good_pcm, stderr=b"")
                if "rawvideo" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=bytes(good_frames), stderr=b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            good_res = validate_media_output(media_path, tolerances=tol, subprocess_runner=good_runner)
            self.assertTrue(good_res["passed"], good_res)
            self.assertEqual(good_res["errors"], [])

            # 2. Faulty fixture A: Timestamp offset (audio start_time=0.45s != video 0.0s)
            ts_offset_probe = json.dumps(
                {
                    "streams": [
                        json.loads(valid_probe)["streams"][0],
                        {**json.loads(valid_probe)["streams"][1], "start_time": "0.450000"},
                    ],
                    "format": {"duration": "5.875000"},
                }
            ).encode("utf-8")

            def ts_offset_runner(cmd, **kwargs):
                if "ffprobe" in cmd[0]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=ts_offset_probe, stderr=b"")
                return good_runner(cmd, **kwargs)

            ts_res = validate_media_output(media_path, tolerances=tol, subprocess_runner=ts_offset_runner)
            self.assertFalse(ts_res["passed"])
            self.assertTrue(any("timestamp_offset_exceeded" in err for err in ts_res["errors"]), ts_res["errors"])

            # 3. Faulty fixture B: Content-delayed audio WITH valid matching timestamps (0.0s / 5.875s)
            delayed_pcm = (b"\x00\x00" * int(1.6 * sr)) + (tone * int(4.275 * sr))

            def delayed_runner(cmd, **kwargs):
                if "s16le" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=delayed_pcm, stderr=b"")
                return good_runner(cmd, **kwargs)

            delayed_res = validate_media_output(media_path, tolerances=tol, subprocess_runner=delayed_runner)
            self.assertFalse(delayed_res["passed"])
            self.assertTrue(any("content_av_onset_mismatch" in err for err in delayed_res["errors"]), delayed_res["errors"])

            # 4. Audio-review preflight keeps semantic audio explicitly "incomplete" when no listening method ran
            no_listen = evaluate_audio_review_preflight(
                method=None,
                available=False,
                executed=False,
                technical_checks_passed=good_res["passed"],
            )
            self.assertEqual(no_listen["technical_audio_checks"], "complete")
            self.assertEqual(no_listen["semantic_audio_acceptance"], "incomplete")
            self.assertIsNone(no_listen["semantic_audio_passed"])
            self.assertTrue(no_listen["vision_cannot_substitute_for_audio"])

            not_exec = evaluate_audio_review_preflight(
                method="audio_listening_model",
                available=True,
                executed=False,
                technical_checks_passed=True,
            )
            self.assertEqual(not_exec["semantic_audio_acceptance"], "incomplete")
            self.assertIsNone(not_exec["semantic_audio_passed"])

            done = evaluate_audio_review_preflight(
                method="audio_listening_model",
                available=True,
                executed=True,
                technical_checks_passed=True,
                listening_verdict="pass",
            )
            self.assertEqual(done["semantic_audio_acceptance"], "complete")
            self.assertTrue(done["semantic_audio_passed"])


if __name__ == "__main__":
    unittest.main()
