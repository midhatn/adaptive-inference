# SPDX-License-Identifier: Apache-2.0
"""Portable unit and loopback integration tests for `adaptive-inference colab` CLI (zero skips)."""
from __future__ import annotations

import asyncio
import contextlib
import ctypes as C
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from adaptive_inference import cli
from adaptive_inference.colab.boot_state import LINUX_BOOT_SOURCE
from adaptive_inference.colab.colab_host import ColabHost
from adaptive_inference.colab.linux_activity import ColabContentionPolicy
from adaptive_inference.colab.nvml_linux import NVML_ERROR_NOT_FOUND, NVML_SUCCESS, LinuxNvmlReader
from adaptive_inference.colab.posix_process import PosixJob, PosixOps, parse_proc_stat
from adaptive_inference.colab.profile import ColabProfile, ToolBinaryPin
from adaptive_inference.colab.strata_adapter import (
    StrataLaunchSpec,
    StrataLinuxAdapter,
    compute_launch_attestation,
)
from adaptive_inference.config import Config
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_store import TaskStore

ROOT = Path(__file__).resolve().parents[1]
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
        util_ptr.contents.gpu = 5
        util_ptr.contents.memory = 5
        return NVML_SUCCESS

    def nvmlDeviceGetComputeRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        count_ptr.contents.value = 0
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

    async def get_json(self, path: str):
        if path == "/v1/telemetry":
            return 200, dict(self.telemetry_payload)
        if path == "/v1/status":
            return 200, {"loaded": True, "context": {"native": 65536}}
        return 404, {}

    async def post_json(self, path: str, payload: dict):
        return 200, {"ok": True}


class _FakeReader:
    def __init__(self, clock_fn) -> None:
        self._clock = clock_fn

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
                "ram_available_gib": 18.0,
                "commit_available_gib": 18.0,
            },
            "psi": {"cpu_some_avg10": 0.0, "memory_some_avg10": 0.0},
            "gpu": {"external_compute_pids": [], "external_graphics_pids": []},
            "interactive_requests_active": False,
            "errors": [],
        }


def _make_adapter_harness(root: Path):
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
        f"MemAvailable: {18 * 1024 * 1024} kB\n"
        "SwapTotal: 0 kB\nSwapFree: 0 kB\n",
        encoding="utf-8",
    )
    ready_file = root / "strata-ready.json"
    clock = [100.0]
    procs: dict[int, _FakeProcess] = {}
    stats = {}
    pgid_members: dict[int, set[int]] = {}
    port_free = [True]
    http = _FakeHttpClient()
    nvml = LinuxNvmlReader(library=_FakeNvmlLib(), clock=lambda: clock[0])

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
        if pgid in procs:
            procs[pgid].returncode = -sig
        pgid_members.get(pgid, set()).clear()
        port_free[0] = True

    ops = PosixOps(
        is_linux=True,
        popen=popen,
        pidfd_open=lambda pid, flags: 100 + pid,
        pidfd_send_signal=lambda fd, sig: None,
        poll_pidfd=lambda fd, t: True,
        close_fd=lambda fd: None,
        killpg=killpg,
        getpgid=lambda pid: stats[pid].pgid,
        read_stat=lambda pid: stats[pid],
        list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
        list_cgroup_pids=lambda rel: set(),
        prctl=lambda o, a: 0,
        monotonic=lambda: clock[0],
        sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
    )
    job = PosixJob("colab-cli-test", ops=ops, cleanup_on_exit=False)
    spec = StrataLaunchSpec(
        executable="strata",
        config_path=cfg_path,
        ready_file=ready_file,
        mode="strata_cli",
        vram_elastic=True,
        low_ram_t4=True,
    )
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
        state_dir=root / "local_state",
    )
    return adapter, clock


class ColabCliSubprocessTests(unittest.IsolatedAsyncioTestCase):
    async def _run_cli(self, *args: str, cwd: Path) -> tuple[int, str, str]:
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "adaptive_inference.cli", *args,
            cwd=cwd, env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), 30)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        return proc.returncode, stdout.decode("utf-8"), stderr.decode("utf-8")

    async def test_colab_control_cli_lifecycle_and_token_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local_dir = root / "local_state"
            adapter, clock = _make_adapter_harness(root)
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
                restore_requirements=ToolRequirements(ram_gib=32.0, commit_gib=32.0, vram_mib=20000.0),
                boot_observer_fn=lambda: {
                    "source": LINUX_BOOT_SOURCE,
                    "boot_id": "11111111-2222-4333-8444-555555555555",
                    "btime": 1793560000,
                    "hostname": "colab-cli-test",
                    "colab_release_tag": "test",
                    "cgroup": "/jupyter-children",
                },
                verify_local_posix=False,
                clock=lambda: clock[0],
            )
            startup = await host.start(parked=True)
            self.assertEqual(startup["host_phase"], "parked")
            token = host.control_token
            self.assertIsNotNone(token)

            state_payload = {
                "schema": cli._COLAB_CONTROL_SCHEMA,
                "host_pid": os.getpid(),
                "local_dir": str(local_dir),
                "persist_dir": None,
                "control_url": host.bound_control_url,
                "gateway_url": host.bound_gateway_url,
                "token_path": str(host.control_token_path),
                "host_phase": startup["host_phase"],
                "waiting_reason": startup["waiting_reason"],
            }
            cli._write_atomic_json(local_dir / "control-state.json", state_payload, mode=0o600)
            self.assertNotIn(token, (local_dir / "control-state.json").read_text(encoding="utf-8"))

            try:
                # 1. status
                rc, out, err = await self._run_cli("colab", "status", "--local-dir", str(local_dir), cwd=root)
                self.assertEqual(rc, 0, err)
                status = json.loads(out)
                self.assertEqual(status["host_phase"], "parked")
                self.assertNotIn(token, out)
                self.assertNotIn(token, err)

                # 2. new-task
                rc, out, err = await self._run_cli(
                    "colab", "new-task",
                    "--local-dir", str(local_dir),
                    "--task-id", "cli-task-1",
                    "--objective", "Verify CLI control plane",
                    "--demand", "waiting",
                    cwd=root,
                )
                self.assertEqual(rc, 0, err)
                created = json.loads(out)
                self.assertEqual(created["task_id"], "cli-task-1")
                self.assertEqual(created["demand_state"], "waiting")
                self.assertNotIn(token, out)

                # 3. pause -> resume -> continue -> cancel
                for subcmd, expected_demand in (
                    ("pause", "paused"),
                    ("resume", "waiting"),
                    ("continue", "waiting"),
                    ("cancel", "cancelled"),
                ):
                    rc, out, err = await self._run_cli(
                        "colab", subcmd,
                        "--local-dir", str(local_dir),
                        "--task-id", "cli-task-1",
                        cwd=root,
                    )
                    self.assertEqual(rc, 0, f"{subcmd} failed: {err}")
                    resp = json.loads(out)
                    self.assertEqual(resp["demand_state"], expected_demand)
                    self.assertNotIn(token, out)
                    self.assertNotIn(token, err)

                # 4. Unknown task returns clean exit code 2 without traceback or token leak
                rc, out, err = await self._run_cli(
                    "colab", "pause",
                    "--local-dir", str(local_dir),
                    "--task-id", "missing-task",
                    cwd=root,
                )
                self.assertEqual(rc, 2)
                self.assertNotIn("Traceback", err)
                self.assertNotIn(token, err)
                self.assertNotIn(token, out)

                # 5. stop shuts down cleanly
                rc, out, err = await self._run_cli("colab", "stop", "--local-dir", str(local_dir), cwd=root)
                self.assertEqual(rc, 0, err)
                stopped = json.loads(out)
                self.assertTrue(stopped["stopping"])
                self.assertNotIn(token, out)

                for _ in range(100):
                    if host.closed:
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(host.closed)
            finally:
                await host.close()

    async def test_colab_start_writes_control_state_and_ready_file_then_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local_dir = root / "local_state"
            persist_dir = root / "persist_dir"
            ready_file = root / "host-ready.json"
            profile_path = root / "profile.json"
            adapter, clock = _make_adapter_harness(root)

            # Copy strata.json into local_dir so _resolve_strata_config_path finds it
            local_dir.mkdir(parents=True, exist_ok=True)
            (local_dir / "strata.json").write_text((root / "strata.json").read_text(encoding="utf-8"), encoding="utf-8")

            profile = ColabProfile.t4_preset(
                strata_dir=root / "strata_dir",
                model_dir=root / "models",
                pack_dir=root / "packs" / "iq3_s",
                local_state_dir=local_dir,
                persist_dir=persist_dir,
                gateway_port=_free_tcp_port(),
            )
            profile_path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")

            fake_boot = {
                "source": LINUX_BOOT_SOURCE,
                "boot_id": "11111111-2222-4333-8444-555555555555",
                "btime": 1793560000,
                "hostname": "colab-start-test",
                "colab_release_tag": "test",
                "cgroup": "/jupyter-children",
            }

            class _PatchedColabHost(ColabHost):
                def __init__(self, gw_cfg, **kwargs):
                    kwargs["adapter"] = adapter
                    kwargs["reader"] = _FakeReader(lambda: clock[0])
                    kwargs["boot_observer_fn"] = lambda: fake_boot
                    kwargs["verify_local_posix"] = False
                    kwargs["clock"] = lambda: clock[0]
                    super().__init__(gw_cfg, **kwargs)

            args = type(
                "Args",
                (),
                {
                    "colab_command": "start",
                    "profile": profile_path,
                    "local_dir": local_dir,
                    "persist_dir": persist_dir,
                    "parked": True,
                    "ready_file": ready_file,
                },
            )()

            with patch("adaptive_inference.colab.colab_host.ColabHost", _PatchedColabHost):
                start_task = asyncio.create_task(cli._colab_start(args))
                for _ in range(200):
                    if ready_file.is_file() and (local_dir / "control-state.json").is_file():
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(ready_file.is_file())
                self.assertTrue((local_dir / "control-state.json").is_file())
                state = json.loads((local_dir / "control-state.json").read_text(encoding="utf-8"))
                self.assertEqual(state["schema"], cli._COLAB_CONTROL_SCHEMA)
                self.assertEqual(state["host_phase"], "parked")
                self.assertNotIn("token", state)

                status = await cli._colab_control_request(local_dir, "GET", "/control/status")
                self.assertEqual(status["host_phase"], "parked")

                stop_res = await cli._colab_control_request(local_dir, "POST", "/control/stop", {})
                self.assertTrue(stop_res["stopping"])

                close_res = await asyncio.wait_for(start_task, timeout=10.0)
                self.assertTrue(close_res["closed"])
                self.assertFalse((local_dir / "control-state.json").exists())

    async def test_sync_state_and_verify_profile_and_token_leak_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local_dir = root / "local_state"
            persist_dir = root / "persist_dir"
            local_dir.mkdir(parents=True, exist_ok=True)

            # Create TaskStore state and sync + restore via CLI
            store = TaskStore(local_dir / "tasks.sqlite3")
            store.create("sync-task-1", "Sync durability test", max_attempts=3)
            with patch("adaptive_inference.colab.boot_state.assert_local_posix_storage", return_value=None):
                stdout_buf = io.StringIO()
                with contextlib.redirect_stdout(stdout_buf):
                    rc = cli.main([
                        "colab", "sync-state",
                        "--local-dir", str(local_dir),
                        "--persist-dir", str(persist_dir),
                    ])
                self.assertEqual(rc, 0)
                sync_res = json.loads(stdout_buf.getvalue())
                self.assertIn("tasks.sqlite3", sync_res["files"])

                # Wipe local DB and restore via --restore
                (local_dir / "tasks.sqlite3").unlink()
                stdout_buf2 = io.StringIO()
                with contextlib.redirect_stdout(stdout_buf2):
                    rc = cli.main([
                        "colab", "sync-state",
                        "--local-dir", str(local_dir),
                        "--persist-dir", str(persist_dir),
                        "--restore",
                    ])
                self.assertEqual(rc, 0)
                self.assertTrue((local_dir / "tasks.sqlite3").is_file())
                restored_store = TaskStore(local_dir / "tasks.sqlite3")
                self.assertEqual(restored_store.load("sync-task-1").prompt, "Sync durability test")

            # verify-profile CLI forwards required tools and handles errors cleanly
            tool_bin = root / "ffmpeg"
            tool_bin.write_bytes(b"fake-ffmpeg")
            import hashlib
            pin = ToolBinaryPin(
                name="ffmpeg",
                path=tool_bin,
                sha256=hashlib.sha256(b"fake-ffmpeg").hexdigest(),
            )
            profile = ColabProfile.t4_preset(
                local_state_dir=local_dir,
                tool_pins={"ffmpeg": pin},
            )
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")

            with patch(
                "adaptive_inference.colab.profile.verify_colab_environment",
                return_value={"schema": profile.runtime_tier, "tools": {"ffmpeg": str(tool_bin)}},
            ) as mock_verify:
                out_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf):
                    rc = cli.main([
                        "colab", "verify-profile",
                        "--profile", str(profile_path),
                        "--require-tool", "ffmpeg",
                    ])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out_buf.getvalue())["tools"]["ffmpeg"], str(tool_bin))
                mock_verify.assert_called_once()

            # Missing control-state and token escape check never expose secrets
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = cli.main(["colab", "status", "--local-dir", str(root / "nonexistent")])
            self.assertEqual(rc, 2)
            self.assertNotIn("Traceback", err_buf.getvalue())

            # _redact_secret strips secret if ever present in error strings
            secret = "super-secret-bearer-token-value-123456"
            self.assertNotIn(secret, cli._redact_secret(f"failed with {secret}", secret))

    async def test_resolve_strata_executable_prefers_control_server_over_engine_strata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            strata_dir = root / "strata"
            engine_bin = strata_dir / "engine" / "strata"
            control_dir = strata_dir / "control"
            server_py = control_dir / "serve" / "server.py"
            strata_py = control_dir / "strata.py"
            fake_python = root / "venv" / "python"
            fake_python.parent.mkdir(parents=True, exist_ok=True)
            fake_python.write_bytes(b"python")

            engine_bin.parent.mkdir(parents=True, exist_ok=True)
            engine_bin.write_bytes(b"engine-bin")
            server_py.parent.mkdir(parents=True, exist_ok=True)
            server_py.write_text("# server\n", encoding="utf-8")
            strata_py.write_text("# strata\n", encoding="utf-8")

            profile = ColabProfile.t4_preset(
                strata_dir=strata_dir,
                host_python=fake_python,
                local_state_dir=root / "local_state",
            )
            exe, mode, ctrl = cli._resolve_strata_executable(profile)
            self.assertEqual(mode, "serve_module")
            self.assertEqual(exe, str(fake_python))
            self.assertEqual(ctrl, control_dir)

            server_py.unlink()
            exe2, mode2, ctrl2 = cli._resolve_strata_executable(profile)
            self.assertEqual(mode2, "strata_py")
            self.assertEqual(exe2, str(fake_python))
            self.assertEqual(ctrl2, control_dir)

            strata_py.unlink()
            exe3, mode3, ctrl3 = cli._resolve_strata_executable(profile)
            self.assertEqual(mode3, "strata_cli")
            self.assertEqual(exe3, str(engine_bin))
            self.assertEqual(ctrl3, control_dir)

    async def test_colab_start_sets_cwd_and_wires_adapter_owned_pgids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local_dir = root / "local_state"
            strata_dir = root / "strata"
            control_dir = strata_dir / "control"
            (control_dir / "serve").mkdir(parents=True, exist_ok=True)
            (control_dir / "serve" / "server.py").write_text("# server\n", encoding="utf-8")
            (strata_dir / "engine").mkdir(parents=True, exist_ok=True)
            (strata_dir / "engine" / "strata").write_bytes(b"engine")

            fake_python = root / "venv" / "python"
            fake_python.parent.mkdir(parents=True, exist_ok=True)
            fake_python.write_bytes(b"python")

            profile = ColabProfile.t4_preset(
                backend_kind="strata",
                strata_dir=strata_dir,
                host_python=fake_python,
                local_state_dir=local_dir,
                gateway_port=_free_tcp_port(),
            )
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")
            local_dir.mkdir(parents=True, exist_ok=True)
            (local_dir / "strata.json").write_text(
                json.dumps(
                    {
                        "idle_unload_s": 0,
                        "max_context": 65536,
                        "max_tokens": 10923,
                        "reasoning_effort": "high",
                        "reasoning_budget_tokens": 8192,
                        "args": ["--max-context", "65536", "--ple-io", "direct"],
                        "sampling": {"experimental_speed_projection": False},
                    }
                ),
                encoding="utf-8",
            )

            captured: dict = {}

            class _InspectHost(ColabHost):
                def __init__(self, gw_cfg, **kwargs):
                    captured["adapter"] = kwargs["adapter"]
                    captured["reader"] = kwargs["reader"]
                    captured["restore_disk_gib"] = kwargs.get("restore_disk_gib")
                    captured["host"] = self
                    kwargs["verify_local_posix"] = False
                    kwargs["boot_observer_fn"] = lambda: {
                        "source": LINUX_BOOT_SOURCE,
                        "boot_id": "11111111-2222-4333-8444-555555555555",
                        "btime": 1793560000,
                        "hostname": "colab-inspect-test",
                        "colab_release_tag": "test",
                        "cgroup": "/jupyter-children",
                    }
                    super().__init__(gw_cfg, **kwargs)

                async def start(self, *, parked: bool = True, timeout_s: float = 30.0):
                    self.local_dir.mkdir(parents=True, exist_ok=True)
                    self.control_token_path = self.local_dir / "control.token"
                    self.control_token_path.write_text("test-token-placeholder-0123456789abcdef\n", encoding="utf-8")
                    self.bound_control_url = "http://127.0.0.1:18199"
                    self.bound_gateway_url = "http://127.0.0.1:18100/v1"
                    self.closed = True
                    return {"host_phase": "parked", "waiting_reason": "awaiting_demand"}

                async def close(self, *, timeout_s: float = 30.0):
                    self.closed = True
                    self.close_result = {"closed": True}
                    return self.close_result

            args = type(
                "Args",
                (),
                {
                    "colab_command": "start",
                    "profile": profile_path,
                    "local_dir": local_dir,
                    "persist_dir": None,
                    "parked": True,
                    "ready_file": None,
                },
            )()

            with patch("adaptive_inference.colab.colab_host.ColabHost", _InspectHost):
                res = await cli._colab_start(args)
            self.assertTrue(res["closed"])
            adapter = captured["adapter"]
            reader = captured["reader"]
            self.assertEqual(adapter.spec.mode, "serve_module")
            self.assertEqual(adapter.spec.executable, str(fake_python))
            self.assertEqual(adapter.spec.cwd, control_dir)
            self.assertEqual(adapter.spec.strata_control_dir, control_dir)
            host = captured["host"]
            self.assertEqual(captured["restore_disk_gib"], profile.operational_restore_disk_gib)
            self.assertLess(captured["restore_disk_gib"], profile.hardware_envelope["min_disk_gib"])
            self.assertEqual(reader._owned_pgids_fn(), adapter.owned_pgids())
            host.controller.register_active_tool_pgid("tok-cli-1", 4242)
            self.assertIn(4242, reader._owned_pgids_fn())
            host.controller.unregister_active_tool_pgid("tok-cli-1", 4242)
            self.assertNotIn(4242, reader._owned_pgids_fn())

    async def test_resolve_strata_executable_prefers_bundled_control_python_and_unparked_cold_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            strata_dir = root / "strata"
            control_dir = strata_dir / "control"
            (control_dir / "serve").mkdir(parents=True, exist_ok=True)
            (control_dir / "serve" / "server.py").write_text("# server\n", encoding="utf-8")
            bundled_py = control_dir / "python" / "bin" / "python3"
            bundled_py.parent.mkdir(parents=True, exist_ok=True)
            bundled_py.write_bytes(b"bundled-python")
            host_py = root / "venv" / "python"
            host_py.parent.mkdir(parents=True, exist_ok=True)
            host_py.write_bytes(b"host-python")
            local_dir = root / "local_state"
            profile = ColabProfile.t4_preset(
                backend_kind="strata",
                strata_dir=strata_dir,
                host_python=host_py,
                local_state_dir=local_dir,
                gateway_port=_free_tcp_port(),
            )
            exe, mode, ctrl = cli._resolve_strata_executable(profile)
            self.assertEqual(mode, "serve_module")
            self.assertEqual(exe, str(bundled_py))
            self.assertEqual(ctrl, control_dir)

            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")
            events: list[str] = []

            class _FakeAdapter:
                def __init__(self, spec, **kwargs):
                    self.spec = spec
                    self._ready = False
                    events.append(f"adapter.init:ready_timeout={kwargs.get('ready_timeout_s')}")

                def owned_pgids(self):
                    return set()

                async def status(self):
                    return {
                        "ready": self._ready,
                        "running": self._ready,
                        "owner_id": "owner-cold-1" if self._ready else None,
                    }

                async def start(self):
                    events.append("adapter.start")
                    self._ready = True
                    return {"owner_id": "owner-cold-1", "ready": True}

                async def stop(self, owner_id):
                    events.append(f"adapter.stop:{owner_id}")
                    self._ready = False
                    return {"stopped": True}

            class _FakeHost:
                def __init__(self, gw_cfg, **kwargs):
                    self.local_dir = Path(kwargs["local_dir"])
                    self.closed = False
                    self.closing = False
                    self.close_result = None
                    self.bound_control_url = "http://127.0.0.1:18200"
                    self.bound_gateway_url = "http://127.0.0.1:18100/v1"
                    self.control_token_path = self.local_dir / "control.token"

                def interactive_requests_active(self):
                    return False

                async def start(self, *, parked: bool = True, timeout_s: float = 30.0):
                    events.append(f"host.start:parked={parked}")
                    self.closed = True
                    return {"host_phase": "ready", "waiting_reason": None}

                async def close(self, *, timeout_s: float = 30.0):
                    events.append("host.close")
                    self.closed = True
                    self.close_result = {"closed": True}
                    return self.close_result

            args = type(
                "Args",
                (),
                {
                    "colab_command": "start",
                    "profile": profile_path,
                    "local_dir": local_dir,
                    "persist_dir": None,
                    "parked": False,
                    "ready_file": None,
                    "startup_timeout": 120.0,
                },
            )()
            with (
                patch("adaptive_inference.colab.strata_adapter.StrataLinuxAdapter", _FakeAdapter),
                patch("adaptive_inference.colab.colab_host.ColabHost", _FakeHost),
            ):
                res = await cli._colab_start(args)
            self.assertTrue(res["closed"])
            self.assertEqual(
                events,
                ["adapter.init:ready_timeout=120.0", "adapter.start", "host.start:parked=False", "host.close"],
            )

    async def test_colab_start_defaults_to_llamacpp_adapter_and_resolves_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            llama_dir = root / "llama"
            bin_dir = llama_dir / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            fake_bin = bin_dir / "llama-server"
            fake_bin.write_bytes(b"llama-server")
            model_dir = root / "models"
            model_dir.mkdir(parents=True, exist_ok=True)
            s1 = model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
            s2 = model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00002-of-00002.gguf"
            mm = model_dir / "mmproj-Qwen3.8-Flash-Next-BF16.gguf"
            s1.write_bytes(b"s1")
            s2.write_bytes(b"s2")
            mm.write_bytes(b"mm")
            local_dir = root / "local_state"
            profile = ColabProfile.t4_preset(
                llamacpp_dir=llama_dir,
                model_dir=model_dir,
                local_state_dir=local_dir,
                gateway_port=_free_tcp_port(),
            )
            self.assertEqual(profile.backend_kind, "llamacpp")
            exe, lib_dirs = cli._resolve_llamacpp_executable(profile)
            self.assertEqual(exe, str(fake_bin))
            self.assertEqual(lib_dirs, (str(bin_dir),))

            profile_path = root / "profile-llamacpp.json"
            profile_path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")

            captured: dict = {}

            class _InspectHost(ColabHost):
                def __init__(self, gw_cfg, **kwargs):
                    captured["adapter"] = kwargs["adapter"]
                    captured["gw_cfg"] = gw_cfg
                    kwargs["verify_local_posix"] = False
                    kwargs["boot_observer_fn"] = lambda: {
                        "source": LINUX_BOOT_SOURCE,
                        "boot_id": "11111111-2222-4333-8444-555555555555",
                        "btime": 1793560000,
                        "hostname": "colab-llamacpp-test",
                        "colab_release_tag": "test",
                        "cgroup": "/jupyter-children",
                    }
                    super().__init__(gw_cfg, **kwargs)

                async def start(self, *, parked: bool = True, timeout_s: float = 30.0):
                    self.local_dir.mkdir(parents=True, exist_ok=True)
                    self.control_token_path = self.local_dir / "control.token"
                    self.control_token_path.write_text("test-token-placeholder-0123456789abcdef\n", encoding="utf-8")
                    self.bound_control_url = "http://127.0.0.1:18199"
                    self.bound_gateway_url = "http://127.0.0.1:18100/v1"
                    self.closed = True
                    return {"host_phase": "parked", "waiting_reason": "awaiting_demand"}

                async def close(self, *, timeout_s: float = 30.0):
                    self.closed = True
                    self.close_result = {"closed": True}
                    return self.close_result

            args = type(
                "Args",
                (),
                {
                    "colab_command": "start",
                    "profile": profile_path,
                    "local_dir": local_dir,
                    "persist_dir": None,
                    "parked": True,
                    "ready_file": None,
                },
            )()
            with patch("adaptive_inference.colab.colab_host.ColabHost", _InspectHost):
                res = await cli._colab_start(args)
            self.assertTrue(res["closed"])
            from adaptive_inference.colab.llamacpp_adapter import LlamaCppLinuxAdapter

            self.assertIsInstance(captured["adapter"], LlamaCppLinuxAdapter)
            self.assertEqual(captured["gw_cfg"].backend_kind, "llamacpp")
            self.assertEqual(captured["adapter"].spec.executable, str(fake_bin))
            self.assertEqual(captured["adapter"].spec.load_mode, "mmap")
            self.assertEqual(captured["adapter"].spec.lazy_mode, "on")
            self.assertEqual(captured["adapter"].spec.cache_ram_mib, 0)
            self.assertEqual(captured["adapter"].spec.mmproj_path, mm)


if __name__ == "__main__":
    unittest.main()
