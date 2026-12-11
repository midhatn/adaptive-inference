# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.colab_host (zero skips)."""
from __future__ import annotations

import asyncio
import ctypes as C
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import tempfile
import unittest

from aiohttp import ClientSession, web

from adaptive_inference.colab.boot_state import LINUX_BOOT_SOURCE
from adaptive_inference.colab.colab_host import (
    ColabCapacityController,
    ColabHost,
    UnrelatedPortOwnerError,
)
from adaptive_inference.colab.linux_activity import ColabContentionPolicy, LinuxActivityReader
from adaptive_inference.colab.nvml_linux import (
    NVML_ERROR_NOT_FOUND,
    NVML_SUCCESS,
    LinuxNvmlReader,
)
from adaptive_inference.colab.posix_process import PosixJob, PosixOps, parse_proc_stat
from adaptive_inference.colab.strata_adapter import (
    StrataLaunchSpec,
    StrataLinuxAdapter,
    compute_launch_attestation,
)
from adaptive_inference.config import Config
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_store import TaskStore

_GIB = 1024 * 1024 * 1024
_MIB = 1024 * 1024


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _stat_line(pid: int, comm: str = "strata", pgid: int | None = None, starttime: int = 50000) -> str:
    pg = pid if pgid is None else pgid
    trailing = [
        "S", "1", str(pg), str(pg), "0", "-1", "4194304",
        "10", "0", "0", "0", "1", "1", "0",
        "0", "20", "0", "2", "0", str(starttime),
        "100000", "512",
    ]
    return f"{pid} ({comm}) " + " ".join(trailing) + "\n"


class _FakeNvmlLib:
    def __init__(self, *, total_mib: int = 15360, used_mib: int = 4000) -> None:
        self.total_bytes = total_mib * _MIB
        self.used_bytes = used_mib * _MIB
        self.gpu_util = 5
        self.compute_procs: list[tuple[int, int]] = []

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
        name = b"Tesla T4"
        C.memmove(buf, name, len(name))
        buf[len(name)] = b"\x00"
        return NVML_SUCCESS

    def nvmlDeviceGetMemoryInfo(self, handle, mem_ptr) -> int:
        mem_ptr.contents.total = self.total_bytes
        mem_ptr.contents.used = self.used_bytes
        mem_ptr.contents.free = self.total_bytes - self.used_bytes
        return NVML_SUCCESS

    def nvmlDeviceGetUtilizationRates(self, handle, util_ptr) -> int:
        util_ptr.contents.gpu = self.gpu_util
        util_ptr.contents.memory = 5
        return NVML_SUCCESS

    def nvmlDeviceGetComputeRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        count_ptr.contents.value = len(self.compute_procs)
        for idx, (pid, mem) in enumerate(self.compute_procs):
            buf[idx].pid = pid
            buf[idx].usedGpuMemory = mem
            buf[idx].gpuInstanceId = 0xFFFFFFFF
            buf[idx].computeInstanceId = 0xFFFFFFFF
        return NVML_SUCCESS

    def nvmlDeviceGetGraphicsRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        count_ptr.contents.value = 0
        return NVML_SUCCESS


class _FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("strata", timeout or 0)
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


class _FakeHttpClient:
    def __init__(self) -> None:
        self.telemetry_payload: dict = {}
        self.status_payload: dict = {"loaded": True, "context": {"native": 65536}, "inference_scheduling": {"enabled": True}}

    async def get_json(self, path: str):
        if path == "/v1/telemetry":
            return 200, dict(self.telemetry_payload)
        if path == "/v1/status":
            return 200, dict(self.status_payload)
        return 404, {}

    async def post_json(self, path: str, payload: dict):
        return 200, {"ok": True}


class _FakeReader:
    def __init__(self, clock_fn) -> None:
        self._clock = clock_fn
        self.ram_gib = 18.0
        self.interactive = False

    def sample(self) -> dict:
        return {
            "schema": "adaptive.foreground-sample.v2",
            "monotonic_s": self._clock(),
            "foreground": {
                "pid": 100,
                "creation_time_100ns": 10,
                "valid": True,
                "cpu_cores_used": 0.0,
                "cpu_window_s": 1.0,
            },
            "session_input_idle_s": 120.0,
            "host": {
                "cpu_busy_fraction": 0.05,
                "ram_available_gib": self.ram_gib,
                "commit_available_gib": self.ram_gib,
            },
            "psi": {"cpu_some_avg10": 0.0, "memory_some_avg10": 0.0},
            "gpu": {"external_compute_pids": [], "external_graphics_pids": []},
            "interactive_requests_active": self.interactive,
            "errors": [],
        }


def _make_adapter_harness(root: Path, *, total_mib: int = 15360, used_mib: int = 4000, ram_gib: int = 18):
    pack = root / "packs" / "iq3_s"
    (pack / "tokenizer").mkdir(parents=True, exist_ok=True)
    (pack / "dense.bin").write_bytes(b"dense")
    (pack / "index.txt").write_text("0\n", encoding="utf-8")
    (pack / "native_experts.txt").write_text("0\n", encoding="utf-8")
    (pack / "conversions.json").write_text("{}\n", encoding="utf-8")
    (pack / "tokenizer" / "tok.json").write_text("{}\n", encoding="utf-8")
    shard = root / "shard.gguf"
    shard.write_bytes(b"gguf")
    mmproj = root / "mmproj.gguf"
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
                "args": ["--pack", str(pack), "--native", str(shard), "--max-context", "65536", "--ple-io", "direct"],
                "sampling": {"experimental_speed_projection": False},
                "vision": {"mmproj": str(mmproj)},
            }
        ),
        encoding="utf-8",
    )
    meminfo = root / "meminfo"
    meminfo.write_text(
        f"MemTotal: {24 * 1024 * 1024} kB\n"
        f"MemAvailable: {ram_gib * 1024 * 1024} kB\n"
        "SwapTotal: 0 kB\nSwapFree: 0 kB\n",
        encoding="utf-8",
    )
    ready_file = root / "ready.json"
    clock = [100.0]
    procs: dict[int, _FakeProcess] = {}
    stats = {}
    pgid_members: dict[int, set[int]] = {}
    signals_sent: list[tuple[int, int]] = []
    port_free = [True]
    http = _FakeHttpClient()
    nvml_lib = _FakeNvmlLib(total_mib=total_mib, used_mib=used_mib)
    nvml = LinuxNvmlReader(library=nvml_lib, clock=lambda: clock[0])

    def popen(cmd, **kwargs):
        pid = 900 + len(procs)
        proc = _FakeProcess(pid)
        procs[pid] = proc
        stats[pid] = parse_proc_stat(_stat_line(pid, comm="strata", pgid=pid, starttime=77777 + pid))
        pgid_members[pid] = {pid}
        port_free[0] = False
        attest_hex = kwargs["env"]["STRATA_OWNER_ATTEST_KEY"]
        expected = compute_launch_attestation(bytes.fromhex(attest_hex), cfg_path.read_bytes(), cmd[1:])
        http.telemetry_payload = {"instance": {"id": f"inst-{pid}", "launch_attestation": expected}}
        ready_file.write_text(json.dumps({"pid": pid, "instance_id": f"inst-{pid}"}), encoding="utf-8")
        return proc

    def killpg(pgid: int, sig: int) -> None:
        signals_sent.append((pgid, sig))
        if pgid in procs:
            procs[pgid].returncode = -sig
        if pgid in pgid_members:
            for member_pid in list(pgid_members[pgid]):
                stats.pop(member_pid, None)
            pgid_members[pgid].clear()
        port_free[0] = True

    def poll_pidfd(fd: int, t: float) -> bool:
        clock[0] += min(t, 0.01)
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
        close_fd=lambda fd: None,
        killpg=killpg,
        getpgid=lambda pid: stats[pid].pgid,
        read_stat=read_stat,
        list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
        list_cgroup_pids=lambda rel: set(),
        prctl=lambda o, a: 0,
        monotonic=lambda: clock[0],
        sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
    )
    job = PosixJob("colab-host-test", ops=ops, cleanup_on_exit=False)
    spec = StrataLaunchSpec(
        executable="strata",
        config_path=cfg_path,
        ready_file=ready_file,
        mode="strata_cli",
        vram_elastic=True,
        low_ram_t4=True,
    )

    async def _async_sleep(dt: float) -> None:
        clock[0] += dt
        await asyncio.sleep(0)

    adapter = StrataLinuxAdapter(
        spec,
        job=job,
        posix_ops=ops,
        nvml_reader=nvml,
        http_client=http,
        proc_meminfo_path=meminfo,
        port_free_fn=lambda p, h: port_free[0],
        pipe_fn=lambda: (40, 41),
        close_fd_fn=lambda fd: None,
        clock=lambda: clock[0],
        async_sleep=_async_sleep,
        state_dir=root / "local_state",
    )
    return adapter, ops, stats, pgid_members, signals_sent, port_free, nvml_lib, meminfo, clock


class ColabCapacityControllerTests(unittest.TestCase):
    def test_insufficient_resources_sets_waiting_reason_and_capacity_deficit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter, *_rest = _make_adapter_harness(root, total_mib=15360, used_mib=10000, ram_gib=11)
            now = [10.0]
            disk_free = [50 * _GIB]
            controller = ColabCapacityController(
                adapter,
                ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0),
                clock=lambda: now[0],
                restore_requirements=ToolRequirements(ram_gib=20.0, commit_gib=20.0, vram_mib=12000.0),
                restore_disk_gib=80.0,
                disk_path=root,
                disk_usage_fn=lambda _p: type("Usage", (), {"free": disk_free[0]})(),
            )
            sample = {
                "complete": True,
                "sampled_at": now[0],
                "available_ram_gib": 11.5,
                "available_commit_gib": 11.5,
                "available_vram_mib": 5360.0,
            }
            res = controller.check_capacity_requirements(sample, controller.restore_requirements)
            self.assertFalse(res["fits"])
            self.assertEqual(res["waiting_reason"], "insufficient_resources")
            deficit = res["capacity_deficit"]
            self.assertEqual(deficit["unit"], "MiB|GiB")
            self.assertAlmostEqual(deficit["deficit"]["ram_gib"], 8.5, places=3)
            self.assertAlmostEqual(deficit["deficit"]["vram_mib"], 6640.0, places=1)
            self.assertAlmostEqual(deficit["deficit"]["disk_gib"], 30.0, places=3)
            self.assertEqual(controller.status()["waiting_reason"], "insufficient_resources")

            # Once resources meet floors, deficit clears cleanly
            disk_free[0] = 100 * _GIB
            good_sample = {
                "complete": True,
                "sampled_at": now[0],
                "available_ram_gib": 24.0,
                "available_commit_gib": 24.0,
                "available_vram_mib": 14000.0,
            }
            ok = controller.check_capacity_requirements(good_sample, controller.restore_requirements)
            self.assertTrue(ok["fits"])
            self.assertIsNone(ok["waiting_reason"])
            self.assertIsNone(ok["capacity_deficit"])


class ColabHostLifecycleAndRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def _boot_info(self) -> dict:
        return {
            "source": LINUX_BOOT_SOURCE,
            "boot_id": "11111111-2222-4333-8444-555555555555",
            "btime": 1793560000,
            "hostname": "colab-t4-test",
            "colab_release_tag": "test",
            "cgroup": "/jupyter-children",
        }

    async def test_control_api_auth_task_lifecycle_snapshot_and_insufficient_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_dir = root / "local_state"
            persist_dir = root / "persist_drive"
            adapter, _ops, _stats, _pgids, _sigs, _pf, _nvml, _mem, clock = _make_adapter_harness(
                root, total_mib=15360, used_mib=4000, ram_gib=18
            )
            gw_port = _free_tcp_port()
            gw_cfg = Config(
                host="127.0.0.1",
                port=gw_port,
                backend_kind="strata",
                backend_url="http://127.0.0.1:18098/v1",
            )
            policy = ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0)
            reader = _FakeReader(lambda: clock[0])
            # Set restore requirements higher than T4 available RAM/VRAM so host waits cleanly in parked/insufficient_resources
            host = ColabHost(
                gw_cfg,
                local_dir=local_dir,
                persist_dir=persist_dir,
                adapter=adapter,
                policy=policy,
                reader=reader,
                restore_requirements=ToolRequirements(ram_gib=32.0, commit_gib=32.0, vram_mib=20000.0),
                boot_observer_fn=self._boot_info,
                verify_local_posix=False,
                clock=lambda: clock[0],
            )
            startup = await host.start(parked=True)
            self.assertEqual(startup["host_phase"], "parked")
            token_path = local_dir / "control.token"
            self.assertTrue(token_path.is_file())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(token_path.stat().st_mode), 0o600)
            token = token_path.read_text(encoding="utf-8").strip()
            headers = {"Authorization": f"Bearer {token}"}

            async with ClientSession() as client:
                # Unauthorized and Origin-header rejections
                async with client.get(host.bound_control_url + "/control/status") as r401:
                    self.assertEqual(r401.status, 401)
                async with client.get(
                    host.bound_control_url + "/control/status",
                    headers={**headers, "Origin": "https://evil.example"},
                ) as r403:
                    self.assertEqual(r403.status, 403)

                # Create task via Control API
                async with client.post(
                    host.bound_control_url + "/control/new_task",
                    json={"task_id": "t-1", "prompt": "Run CTest recipe"},
                    headers=headers,
                ) as r_new:
                    self.assertEqual(r_new.status, 201)
                    created = await r_new.json()
                    self.assertEqual(created["demand_state"], "waiting")

                # Let controller observe eligible task against insufficient capacity
                await host.controller.step()
                async with client.get(host.bound_control_url + "/control/status", headers=headers) as r_st:
                    self.assertEqual(r_st.status, 200)
                    st = await r_st.json()
                    self.assertEqual(st["host_phase"], "parked")
                    self.assertTrue(st["waiting_insufficient_resources"])
                    self.assertEqual(st["waiting_reason"], "insufficient_resources")
                    self.assertIn("ram_gib", st["capacity_deficit"]["deficit"])
                    self.assertIn("vram_mib", st["capacity_deficit"]["deficit"])

                # Pause -> Resume -> Continue -> Cancel lifecycle
                async with client.post(
                    host.bound_control_url + "/control/pause",
                    json={"task_id": "t-1", "request_id": "p1"},
                    headers=headers,
                ) as rp:
                    self.assertEqual(rp.status, 200)
                    self.assertEqual((await rp.json())["demand_state"], "paused")

                async with client.post(
                    host.bound_control_url + "/control/resume",
                    json={"task_id": "t-1", "request_id": "r1"},
                    headers=headers,
                ) as rr:
                    self.assertEqual(rr.status, 200)
                    self.assertEqual((await rr.json())["demand_state"], "waiting")

                async with client.post(
                    host.bound_control_url + "/control/cancel",
                    json={"task_id": "t-1", "request_id": "c1"},
                    headers=headers,
                ) as rc:
                    self.assertEqual(rc.status, 200)
                    self.assertEqual((await rc.json())["demand_state"], "cancelled")

            await host.close()
            self.assertTrue((persist_dir / "LATEST").is_file())

    async def test_interactive_v1_defers_immediate_background_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter, *_rest = _make_adapter_harness(root)
            gw_port = _free_tcp_port()
            # Start a tiny fake upstream Strata backend on an ephemeral port
            async def _chat(_req):
                return web.json_response({"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]})

            backend_app = web.Application()
            backend_app.router.add_post("/v1/chat/completions", _chat)
            backend_runner = web.AppRunner(backend_app)
            await backend_runner.setup()
            backend_site = web.TCPSite(backend_runner, "127.0.0.1", 0)
            await backend_site.start()
            backend_port = backend_site._server.sockets[0].getsockname()[1]

            try:
                adapter.spec = StrataLaunchSpec(
                    executable="strata",
                    config_path=adapter.spec.config_path,
                    ready_file=adapter.spec.ready_file,
                    port=backend_port,
                    mode="strata_cli",
                )
                gw_cfg = Config(
                    host="127.0.0.1",
                    port=gw_port,
                    backend_kind="strata",
                    backend_url=f"http://127.0.0.1:{backend_port}/v1",
                )
                policy = ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0)
                import time as _time
                reader = _FakeReader(_time.monotonic)
                host = ColabHost(
                    gw_cfg,
                    local_dir=root / "local_state",
                    adapter=adapter,
                    policy=policy,
                    reader=reader,
                    boot_observer_fn=self._boot_info,
                    verify_local_posix=False,
                    clock=_time.monotonic,
                    sample_interval_s=0.05,
                )
                # Ensure adapter reports ready for initialize(parked=False)
                adapter._port_free_fn = lambda p, h: True
                adapter._clock = _time.monotonic
                await adapter.start()
                await host.start(parked=False)
                # Observe interactive /v1 activity -> background admission closes while /v1 stays open
                reader.interactive = True
                for _ in range(20):
                    if policy.interactive_active and policy.allows_class("normal"):
                        break
                    await asyncio.sleep(0.05)
                self.assertTrue(policy.allows_class("normal"))
                self.assertFalse(policy.allows_class("background"))

                async with ClientSession() as client:
                    # Immediate /background/v1 returns 503 admission_deferred without touching backend
                    async with client.post(
                        host.bound_gateway_url.replace("/v1", "/background/v1") + "/chat/completions",
                        json={"model": "iq3_s", "messages": [{"role": "user", "content": "bg"}]},
                        headers={
                            "X-Adaptive-Admission": "immediate",
                            "X-Adaptive-Attempt-Id": "bg-attempt-1",
                        },
                    ) as resp_bg:
                        self.assertEqual(resp_bg.status, 503)
                        self.assertEqual(resp_bg.headers.get("X-Adaptive-Dispatch"), "not-dispatched")
                        body_bg = await resp_bg.json()
                        self.assertEqual(body_bg["error"]["code"], "admission_deferred")

                    # Interactive /v1 succeeds immediately
                    async with client.post(
                        host.bound_gateway_url + "/chat/completions",
                        json={"model": "iq3_s", "messages": [{"role": "user", "content": "hi"}]},
                    ) as resp_fg:
                        self.assertEqual(resp_fg.status, 200)

                await host.close()
            finally:
                await backend_runner.cleanup()

    async def test_unclean_crash_orphan_pgid_and_requires_reconciliation_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_dir = root / "local_state"
            local_dir.mkdir()
            adapter, _ops, stats, pgid_members, signals_sent, port_free, _nvml, _mem, clock = _make_adapter_harness(root)

            # Seed an orphan Strata process matching persisted runtime-owner.json
            orphan_pid = 4321
            orphan_start = 88888
            stats[orphan_pid] = parse_proc_stat(_stat_line(orphan_pid, comm="strata", pgid=orphan_pid, starttime=orphan_start))
            pgid_members[orphan_pid] = {orphan_pid}
            port_free[0] = False
            (local_dir / "runtime-owner.json").write_text(
                json.dumps(
                    {
                        "active": True,
                        "owner_id": "crashed-owner-1",
                        "pid": orphan_pid,
                        "pgid": orphan_pid,
                        "starttime_ticks": orphan_start,
                        "port": 18098,
                    }
                ),
                encoding="utf-8",
            )

            # Seed a TaskStore task with an unresolved inflight effect operation
            store = TaskStore(local_dir / "tasks.sqlite3")
            from adaptive_inference.demand import NAMESPACE as DEMAND_NS, DemandIdentity

            ident = DemandIdentity("reg-crash", "task-crash", "colab-host", "2026-12-08T00:00:00Z")
            cp = store.create("task-crash", "Compile project", metadata={DEMAND_NS: ident.metadata()})
            with store.claim("task-crash", expected_revision=cp.revision, owner_id="crashed-runner") as owned:
                owned.begin_operation("effect", details={"cmd": "ctest"}, expected_revision=owned.checkpoint.revision)

            gw_cfg = Config(
                host="127.0.0.1",
                port=_free_tcp_port(),
                backend_kind="strata",
                backend_url="http://127.0.0.1:18098/v1",
            )
            host = ColabHost(
                gw_cfg,
                local_dir=local_dir,
                adapter=adapter,
                policy=ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0),
                reader=_FakeReader(lambda: clock[0]),
                boot_observer_fn=self._boot_info,
                verify_local_posix=False,
                clock=lambda: clock[0],
            )
            startup = await host.start(parked=True)
            self.assertTrue(startup["orphan_recovery"]["orphan_terminated"])
            self.assertTrue(port_free[0])
            self.assertEqual(signals_sent[0][0], orphan_pid)
            self.assertEqual(len(startup["requires_reconciliation"]), 1)
            self.assertEqual(startup["requires_reconciliation"][0]["task_id"], "task-crash")

            # Attempting /control/continue on an unresolved task must refuse (409 reconciliation_required)
            token = (local_dir / "control.token").read_text(encoding="utf-8").strip()
            async with ClientSession() as client:
                async with client.post(
                    host.bound_control_url + "/control/continue",
                    json={"task_id": "task-crash"},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    self.assertEqual(resp.status, 409)
                    self.assertEqual((await resp.json())["error"]["code"], "reconciliation_required")

            await host.close()

    async def test_unrelated_port_owner_and_pid_reuse_are_never_killed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_dir = root / "local_state"
            local_dir.mkdir()
            adapter, _ops, stats, _pgids, signals_sent, port_free, _nvml, _mem, clock = _make_adapter_harness(root)

            # PID 5555 now belongs to a DIFFERENT process (starttime mismatch) and unrelated listener holds 18098
            stats[5555] = parse_proc_stat(_stat_line(5555, comm="unrelated", pgid=5555, starttime=999999))
            port_free[0] = False
            (local_dir / "runtime-owner.json").write_text(
                json.dumps(
                    {
                        "active": True,
                        "owner_id": "old-owner",
                        "pid": 5555,
                        "pgid": 5555,
                        "starttime_ticks": 11111,
                        "port": 18098,
                    }
                ),
                encoding="utf-8",
            )
            gw_cfg = Config(
                host="127.0.0.1",
                port=_free_tcp_port(),
                backend_kind="strata",
                backend_url="http://127.0.0.1:18098/v1",
            )
            host = ColabHost(
                gw_cfg,
                local_dir=local_dir,
                adapter=adapter,
                policy=ColabContentionPolicy(ignored_identities=[(100, 10)]),
                reader=_FakeReader(lambda: clock[0]),
                boot_observer_fn=self._boot_info,
                verify_local_posix=False,
                clock=lambda: clock[0],
            )
            with self.assertRaises(UnrelatedPortOwnerError):
                await host.start(parked=True)
            # Crucially, reused PID 5555 was NEVER signalled!
            self.assertEqual(signals_sent, [])

    def test_control_host_enforces_loopback_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter, _ops, _stats, _pgids, _signals, _port_free, _nvml, _mem, clock = _make_adapter_harness(root)
            gw_cfg = Config(
                host="127.0.0.1",
                port=_free_tcp_port(),
                backend_kind="strata",
                backend_url="http://127.0.0.1:18098/v1",
            )
            for bad_host in ("0.0.0.0", "::", "192.0.2.10", "example.com", "", 123):
                with self.subTest(bad_host=bad_host), self.assertRaisesRegex(ValueError, "loopback"):
                    ColabHost(
                        gw_cfg,
                        local_dir=root / "local",
                        adapter=adapter,
                        control_host=bad_host,  # type: ignore[arg-type]
                        verify_local_posix=False,
                        clock=lambda: clock[0],
                    )
            for good_host, expected in (
                ("127.0.0.1", "127.0.0.1"),
                ("localhost", "localhost"),
                ("::1", "::1"),
                ("[::1]", "::1"),
            ):
                with self.subTest(good_host=good_host):
                    host = ColabHost(
                        gw_cfg,
                        local_dir=root / "local",
                        adapter=adapter,
                        control_host=good_host,
                        verify_local_posix=False,
                        clock=lambda: clock[0],
                    )
                    self.assertEqual(host.control_host, expected)

    async def test_active_tool_pgid_registry_excludes_managed_tool_but_keeps_external_contention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter, _ops, _stats, _pgids, _signals, _port_free, nvml_lib, _mem, clock = _make_adapter_harness(root)
            from adaptive_inference.demand import DemandRegistry
            from adaptive_inference.scheduler import Scheduler

            controller = ColabCapacityController(
                adapter,
                ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0),
                clock=lambda: clock[0],
                demand=DemandRegistry([]),
                restore_requirements=ToolRequirements(ram_gib=4.0, commit_gib=4.0, vram_mib=2048.0),
            )
            controller.bind_scheduler(
                Scheduler(
                    Config(
                        host="127.0.0.1",
                        port=_free_tcp_port(),
                        backend_kind="strata",
                        backend_url="http://127.0.0.1:18098/v1",
                    ),
                    controller,
                )
            )
            with self.assertRaises(ValueError):
                controller.register_active_tool_pgid("", 9001)
            with self.assertRaises(ValueError):
                controller.register_active_tool_pgid("tok-1", 0)
            with self.assertRaises(ValueError):
                controller.register_active_tool_pgid("tok-1", True)  # type: ignore[arg-type]

            # Synthetic /proc + NVML proof: registered managed tool PGID 7777 is excluded
            # (never self-interrupting its own ToolGrant), while unregistered external PGID 8888
            # IS detected as external GPU contention and triggers grant interruption.
            proc_root = root / "proc"
            proc_root.mkdir()
            (proc_root / "stat").write_text("cpu  100 0 100 1000 0 0 0 0 0 0\n", encoding="utf-8")
            for pid, comm, pgid in ((100, "host", 100), (7777, "ffmpeg", 7777), (8888, "external", 8888)):
                pdir = proc_root / str(pid)
                pdir.mkdir()
                (pdir / "stat").write_text(_stat_line(pid, comm=comm, pgid=pgid, starttime=5000 + pid), encoding="utf-8")
                (pdir / "cmdline").write_bytes(comm.encode("utf-8") + b"\x00")

            nvml_reader = LinuxNvmlReader(library=nvml_lib, clock=lambda: clock[0])
            reader = LinuxActivityReader(
                proc_root=proc_root,
                nvml_reader=nvml_reader,
                host_pid=100,
                host_pgid=100,
                owned_pgids_fn=controller.owned_pgids,
                memory_reader_fn=lambda: {
                    "available_ram_gib": 32.0,
                    "available_commit_gib": 32.0,
                    "total_ram_gib": 64.0,
                    "ram_used_percent": 50.0,
                },
                clock=lambda: clock[0],
            )

            await controller.initialize(parked=True)
            s0 = reader.sample()
            controller.observe(s0)
            await controller.refresh_demand()
            acquire_task = asyncio.create_task(
                controller.acquire_tool(ToolRequirements(ram_gib=2.0, commit_gib=2.0, vram_mib=1024.0), timeout_s=5.0)
            )
            await asyncio.sleep(0)
            await controller.step()
            grant = await asyncio.wait_for(acquire_task, timeout=2.0)

            controller.register_active_tool_pgid(grant.token, 7777)
            self.assertEqual(controller.active_tool_pgids(), {7777})
            self.assertIn(7777, controller.owned_pgids())
            self.assertEqual(controller.status()["active_tool_pgids"], [7777])

            # Managed tool PGID 7777 active on GPU -> excluded, does NOT trigger interruption.
            nvml_lib.compute_procs = [(7777, 2048 * _MIB)]
            nvml_lib.gpu_util = 60
            clock[0] += 0.5
            s1 = reader.sample()
            self.assertEqual(s1["gpu"]["external_compute_pids"], [])
            controller.observe(s1)
            await controller.step()
            self.assertFalse(grant.interruption.is_set())

            # Unregistered external GPU process PGID 8888 -> detected and interrupts grant.
            nvml_lib.compute_procs = [(7777, 2048 * _MIB), (8888, 1024 * _MIB)]
            clock[0] += 0.5
            s2 = reader.sample()
            self.assertEqual(s2["gpu"]["external_compute_pids"], [8888])
            controller.observe(s2)
            await controller.step()
            self.assertTrue(grant.interruption.is_set())

            controller.complete_tool(grant, owned_processes_exited=True)
            self.assertEqual(controller.active_tool_pgids(), set())
            self.assertEqual(controller.status()["active_tool_pgids"], [])


if __name__ == "__main__":
    unittest.main()
