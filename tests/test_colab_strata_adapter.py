# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.strata_adapter (zero skips)."""
from __future__ import annotations

import asyncio
import ctypes as C
import hashlib
import hmac
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest

from adaptive_inference.colab.linux_activity import (
    ColabContentionPolicy,
    LinuxActivityReader,
)
from adaptive_inference.colab.nvml_linux import (
    NVML_ERROR_NOT_FOUND,
    NVML_SUCCESS,
    LinuxNvmlReader,
)
from adaptive_inference.colab.posix_process import (
    PosixJob,
    PosixOps,
    list_descendant_pids_and_pgids,
    parse_proc_stat,
)
from adaptive_inference.colab.strata_adapter import (
    StrataAttestationError,
    StrataConfigError,
    StrataLaunchSpec,
    StrataLinuxAdapter,
    StrataReleaseError,
    StrataVramError,
    compute_launch_attestation,
    read_container_memory,
    validate_iq3s_pack,
    validate_strata_handoff_config,
    verify_launch_attestation,
)
from adaptive_inference.config import Config
from adaptive_inference.handoff import ForegroundPolicy, HandoffController
from adaptive_inference.scheduler import Scheduler

_GIB = 1024 * 1024 * 1024
_MIB = 1024 * 1024


def _stat_line(pid: int, comm: str = "strata", pgid: int | None = None, starttime: int = 50000) -> str:
    pg = pid if pgid is None else pgid
    trailing = [
        "S", "1", str(pg), str(pg), "0", "-1", "4194304",
        "10", "0", "0", "0", "5", "2", "0",
        "0", "20", "0", "4", "0", str(starttime),
        "123456", "1024",
    ]
    return f"{pid} ({comm}) " + " ".join(trailing) + "\n"


class _FakeNvmlLib:
    def __init__(self, *, total_mib: int = 15360, used_mib: int = 10000) -> None:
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
        util_ptr.contents.gpu = 10
        util_ptr.contents.memory = 20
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
        self.status_payload: dict = {"loaded": True, "context": {"native": 65536}, "inference_scheduling": {"enabled": True}}
        self.vram_calls: list[dict] = []
        self.vram_status: int = 200
        self.on_vram_post = None

    async def get_json(self, path: str):
        if path == "/v1/telemetry":
            return 200, dict(self.telemetry_payload)
        if path == "/v1/status":
            return 200, dict(self.status_payload)
        return 404, {"error": "not found"}

    async def post_json(self, path: str, payload: dict):
        if path == "/v1/vram":
            self.vram_calls.append(dict(payload))
            if self.on_vram_post is not None:
                self.on_vram_post(payload)
            return self.vram_status, {"ok": self.vram_status == 200, **payload}
        return 404, {"error": "not found"}


def _create_iq3s_assets(root: Path) -> dict[str, Path]:
    pack = root / "packs" / "iq3_s"
    tok = pack / "tokenizer"
    tok.mkdir(parents=True, exist_ok=True)
    (pack / "dense.bin").write_bytes(b"dense")
    (pack / "index.txt").write_text("layer0\n", encoding="utf-8")
    (pack / "native_experts.txt").write_text("exp0\n", encoding="utf-8")
    (pack / "conversions.json").write_text('{"format":"iq3_s"}\n', encoding="utf-8")
    (tok / "tokenizer.json").write_text("{}\n", encoding="utf-8")

    shard1 = root / "models" / "shard1.gguf"
    shard2 = root / "models" / "shard2.gguf"
    mmproj = root / "models" / "mmproj.gguf"
    shard1.parent.mkdir(parents=True, exist_ok=True)
    shard1.write_bytes(b"gguf1")
    shard2.write_bytes(b"gguf2")
    mmproj.write_bytes(b"mmproj")
    return {"pack": pack, "shard1": shard1, "shard2": shard2, "mmproj": mmproj}


def _valid_strata_config(assets: dict[str, Path], *, idle_unload_s: int = 0) -> dict:
    return {
        "idle_unload_s": idle_unload_s,
        "max_context": 65536,
        "max_tokens": 10923,
        "reasoning_effort": "high",
        "reasoning_budget_tokens": 8192,
        "vram_elastic": True,
        "args": [
            "--pack", str(assets["pack"]),
            "--native", str(assets["shard1"]),
            "--ple-gguf", str(assets["shard2"]),
            "--max-context", "65536",
            "--ple-io", "direct",
            "--vram-elastic",
        ],
        "sampling": {
            "temperature": 1.0,
            "experimental_speed_projection": False,
        },
        "vision": {
            "mmproj": str(assets["mmproj"]),
            "gpu": False,
        },
    }


class ContainerMemoryAndValidationTests(unittest.TestCase):
    def test_container_memory_bounds_meminfo_by_cgroup_v2_and_handles_zero_swap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meminfo = root / "meminfo"
            cg = root / "cgroup"
            cg.mkdir()
            # Host reports 52 GiB available, SwapTotal=0
            meminfo.write_text(
                f"MemTotal: {54 * 1024 * 1024} kB\n"
                f"MemAvailable: {52 * 1024 * 1024} kB\n"
                "SwapTotal: 0 kB\n"
                "SwapFree: 0 kB\n",
                encoding="utf-8",
            )
            # Cgroup limit 12 GiB, current 4 GiB, reclaimable 2 GiB (active+inactive - dirty - writeback)
            # -> effective used = 2 GiB, cgroup available = 10 GiB (< 52 GiB host)
            (cg / "memory.max").write_text(str(12 * _GIB) + "\n", encoding="utf-8")
            (cg / "memory.high").write_text("max\n", encoding="utf-8")
            (cg / "memory.current").write_text(str(4 * _GIB) + "\n", encoding="utf-8")
            (cg / "memory.stat").write_text(
                f"active_file {1 * _GIB}\n"
                f"inactive_file {2 * _GIB}\n"
                f"dirty {int(0.5 * _GIB)}\n"
                f"writeback {int(0.5 * _GIB)}\n",
                encoding="utf-8",
            )

            snap = read_container_memory(proc_meminfo_path=meminfo, cgroup_dir=cg, clock=lambda: 10.0)
            self.assertTrue(snap.swapless)
            self.assertAlmostEqual(snap.available_ram_gib, 10.0, places=4)
            self.assertEqual(snap.available_commit_gib, snap.available_ram_gib)

            # With swap present, commit headroom includes SwapFree
            meminfo.write_text(
                f"MemTotal: {54 * 1024 * 1024} kB\n"
                f"MemAvailable: {52 * 1024 * 1024} kB\n"
                f"SwapTotal: {4 * 1024 * 1024} kB\n"
                f"SwapFree: {3 * 1024 * 1024} kB\n",
                encoding="utf-8",
            )
            snap_swap = read_container_memory(proc_meminfo_path=meminfo, cgroup_dir=cg, clock=lambda: 11.0)
            self.assertFalse(snap_swap.swapless)
            self.assertAlmostEqual(snap_swap.available_commit_gib, 13.0, places=4)

    def test_iq3s_pack_and_strata_config_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = _create_iq3s_assets(root)
            info = validate_iq3s_pack(assets["pack"])
            self.assertEqual(info["tokenizer_files"], 1)

            cfg = _valid_strata_config(assets, idle_unload_s=0)
            res = validate_strata_handoff_config(cfg, require_low_ram_flags=True, check_assets=True)
            self.assertEqual(res["idle_unload_s"], 0)
            self.assertEqual(res["ple_io"], "direct")
            self.assertTrue(res["vram_elastic"])

            # Reject non-zero or missing idle_unload_s
            for bad_idle in (60, None, "0", False):
                bad = dict(cfg)
                if bad_idle is None:
                    bad.pop("idle_unload_s")
                else:
                    bad["idle_unload_s"] = bad_idle
                with self.assertRaises(StrataConfigError):
                    validate_strata_handoff_config(bad)

            # Reject weakened quality settings
            for field, bad_val in (
                ("max_tokens", 4096),
                ("reasoning_effort", "medium"),
                ("reasoning_budget_tokens", 1024),
                ("max_context", 32768),
            ):
                bad = dict(cfg)
                bad[field] = bad_val
                with self.assertRaises(StrataConfigError):
                    validate_strata_handoff_config(bad)

            bad_proj = _valid_strata_config(assets)
            bad_proj["sampling"]["experimental_speed_projection"] = True
            with self.assertRaises(StrataConfigError):
                validate_strata_handoff_config(bad_proj)

            # Reject missing --ple-io direct when low_ram required
            no_ple = _valid_strata_config(assets)
            no_ple["args"] = ["--max-context", "65536"]
            with self.assertRaises(StrataConfigError):
                validate_strata_handoff_config(no_ple, require_low_ram_flags=True)

            # Reject incomplete IQ3_S pack (missing dense.bin)
            (assets["pack"] / "dense.bin").unlink()
            with self.assertRaises(StrataConfigError):
                validate_strata_handoff_config(cfg, check_assets=True)

    def test_launch_spec_builds_strata_serve_and_strata_py_commands(self):
        spec_serve = StrataLaunchSpec(
            executable="python3",
            config_path=Path("/content/strata.json"),
            ready_file=Path("/tmp/ready.json"),
            profile="iq3_s",
            mode="serve_module",
            shutdown_timeout_s=30,
            vram_elastic=True,
            low_ram_t4=True,
        )
        serve_cmd, serve_attested = spec_serve.build_command(owner_fd=9)
        self.assertEqual(serve_cmd[:4], ["python3", "-B", "-m", "serve.server"])
        self.assertEqual(serve_attested, serve_cmd[4:])
        self.assertEqual(serve_attested[:4], ["--engine", "strata", "--config", str(Path("/content/strata.json"))])
        self.assertIn("--ready-file", serve_attested)
        self.assertIn("--shutdown-timeout", serve_attested)
        self.assertIn("--owner-fd", serve_attested)
        self.assertIn("9", serve_attested)
        for forbidden in ("-B", "-m", "serve.server", "--profile", "--vram-elastic", "--vram-segment-mib", "--ple-io"):
            self.assertNotIn(forbidden, serve_attested)

        spec_py = StrataLaunchSpec(
            executable="python3",
            config_path=Path("/content/strata.json"),
            ready_file=Path("/tmp/ready.json"),
            profile="iq3_s",
            mode="strata_py",
            strata_control_dir=Path("/opt/strata"),
            shutdown_timeout_s=30,
            vram_elastic=True,
            low_ram_t4=True,
        )
        py_cmd, py_attested = spec_py.build_command(owner_fd=9)
        self.assertEqual(py_cmd[:2], ["python3", str(Path("/opt/strata") / "strata.py")])
        self.assertEqual(py_attested, py_cmd[2:])
        self.assertEqual(py_attested[:3], ["serve", "--config", str(Path("/content/strata.json"))])
        for forbidden in ("--profile", "--vram-elastic", "--vram-segment-mib", "--ple-io"):
            self.assertNotIn(forbidden, py_attested)

        spec_cli = StrataLaunchSpec(
            executable="strata",
            config_path=Path("/content/strata.json"),
            ready_file=Path("/tmp/ready.json"),
            profile="iq3_s",
            mode="strata_cli",
            shutdown_timeout_s=30,
            vram_elastic=True,
            low_ram_t4=True,
        )
        cmd, attested_cli = spec_cli.build_command(owner_fd=9)
        self.assertEqual(attested_cli, cmd[1:])
        self.assertEqual(cmd[:5], ["strata", "serve", "--profile", "iq3_s", "--config"])
        self.assertIn("--ready-file", cmd)
        self.assertIn("--shutdown-timeout", cmd)
        self.assertIn("--owner-fd", cmd)
        self.assertIn("9", cmd)
        self.assertIn("--vram-elastic", cmd)
        self.assertIn("--ple-io", cmd)
        self.assertIn("direct", cmd)

        key = b"\x11" * 32
        cfg_bytes = b'{"idle_unload_s":0}'
        argv_bytes = json.dumps(serve_attested, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        expected_mac = hmac.new(
            key,
            b"strata-owned-launch-v1\x00"
            + len(cfg_bytes).to_bytes(8, "big")
            + cfg_bytes
            + len(argv_bytes).to_bytes(8, "big")
            + argv_bytes,
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(compute_launch_attestation(key, cfg_bytes, serve_attested), expected_mac)


class StrataLinuxAdapterLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def _make_harness(self, tmp_path: Path, *, vram_elastic: bool = True):
        assets = _create_iq3s_assets(tmp_path)
        cfg_path = tmp_path / "strata.json"
        cfg_path.write_text(json.dumps(_valid_strata_config(assets)), encoding="utf-8")
        ready_file = tmp_path / "ready.json"
        meminfo = tmp_path / "meminfo"
        meminfo.write_text(
            f"MemTotal: {24 * 1024 * 1024} kB\n"
            f"MemAvailable: {18 * 1024 * 1024} kB\n"
            "SwapTotal: 0 kB\nSwapFree: 0 kB\n",
            encoding="utf-8",
        )

        clock = [100.0]
        procs: dict[int, _FakeProcess] = {}
        stats = {}
        pgid_members: dict[int, set[int]] = {}
        open_fds: set[int] = set()
        closed_fds: list[int] = []
        spawn_kwargs_log: list[dict] = []
        port_free = [True]
        http = _FakeHttpClient()
        nvml_lib = _FakeNvmlLib(total_mib=15360, used_mib=10000)
        nvml_reader = LinuxNvmlReader(library=nvml_lib, clock=lambda: clock[0])

        def pipe_fn() -> tuple[int, int]:
            open_fds.update({30, 31})
            return 30, 31

        def close_fd(fd: int) -> None:
            closed_fds.append(fd)
            open_fds.discard(fd)

        def popen(cmd, **kwargs):
            spawn_kwargs_log.append(dict(kwargs))
            pid = 800 + len(procs)
            proc = _FakeProcess(pid)
            procs[pid] = proc
            stats[pid] = parse_proc_stat(_stat_line(pid, comm="strata", pgid=pid, starttime=44444 + pid))
            pgid_members[pid] = {pid}
            port_free[0] = False

            # Publish ready file and telemetry attestation matching STRATA_OWNER_ATTEST_KEY
            attest_hex = kwargs["env"]["STRATA_OWNER_ATTEST_KEY"]
            server_args = cmd[1:]
            expected = compute_launch_attestation(
                bytes.fromhex(attest_hex),
                cfg_path.read_bytes(),
                server_args,
            )
            http.telemetry_payload = {
                "instance": {"id": f"inst-{pid}", "launch_attestation": expected}
            }
            ready_file.write_text(json.dumps({"pid": pid, "instance_id": f"inst-{pid}"}), encoding="utf-8")
            return proc

        def killpg(pgid: int, sig: int) -> None:
            proc = procs.get(pgid)
            if proc is not None:
                proc.returncode = -sig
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
            pidfd_open=lambda pid, flags: 90 + pid,
            pidfd_send_signal=lambda fd, sig: None,
            poll_pidfd=poll_pidfd,
            close_fd=close_fd,
            killpg=killpg,
            getpgid=lambda pid: stats[pid].pgid,
            read_stat=read_stat,
            list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
            list_cgroup_pids=lambda rel: set(),
            prctl=lambda o, a: 0,
            monotonic=lambda: clock[0],
            sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
        )
        job = PosixJob("strata-test-job", ops=ops, cleanup_on_exit=False)
        spec = StrataLaunchSpec(
            executable="strata",
            config_path=cfg_path,
            ready_file=ready_file,
            mode="strata_cli",
            profile="iq3_s",
            vram_elastic=vram_elastic,
            low_ram_t4=True,
        )

        async def _async_sleep(dt: float) -> None:
            clock[0] += dt
            await asyncio.sleep(0)

        adapter = StrataLinuxAdapter(
            spec,
            job=job,
            posix_ops=ops,
            nvml_reader=nvml_reader,
            http_client=http,
            proc_meminfo_path=meminfo,
            port_free_fn=lambda p, h: port_free[0],
            pipe_fn=pipe_fn,
            close_fd_fn=close_fd,
            clock=lambda: clock[0],
            async_sleep=_async_sleep,
            state_dir=tmp_path / "state",
        )
        return adapter, http, nvml_lib, spawn_kwargs_log, closed_fds, port_free, clock

    async def test_full_handoff_lifecycle_with_owner_fd_attestation_and_pgid_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter, http, _nvml, spawn_log, closed_fds, port_free, clock = self._make_harness(Path(tmp))

            parked = await adapter.prepare_parked()
            self.assertEqual(parked["state"], "parked")
            self.assertTrue(parked["backend_port_free"])

            controller = HandoffController(
                adapter,
                ForegroundPolicy(recovery_s=0, engage_samples=1),
                clock=lambda: clock[0],
            )
            scheduler = Scheduler(Config(backend_kind="strata", backend_url="http://127.0.0.1:18098/v1"), controller)
            controller.bind_scheduler(scheduler)

            # Start Strata through adapter and initialize HandoffController
            identity = await adapter.start()
            self.assertTrue(identity["ready"])
            self.assertTrue(identity["loaded"])
            self.assertEqual(identity["owner"]["pgid"], identity["owner"]["pid"])
            self.assertEqual(spawn_log[0]["pass_fds"], (30,))
            self.assertTrue(spawn_log[0]["start_new_session"])
            self.assertIn(30, closed_fds)  # parent closed read end immediately

            await controller.initialize()
            self.assertEqual(controller.state, "ready")

            cap = await adapter.fresh_capacity()
            self.assertTrue(cap["complete"])
            self.assertAlmostEqual(cap["available_ram_gib"], 18.0, places=3)
            self.assertEqual(cap["available_commit_gib"], cap["available_ram_gib"])
            self.assertAlmostEqual(cap["available_vram_mib"], 5360.0, places=1)

            # Foreground activity triggers HandoffController drain -> stop -> parked
            controller.observe(
                {
                    "monotonic_s": clock[0],
                    "foreground": {"pid": 999, "creation_time_100ns": 123, "valid": True, "cpu_cores_used": 1.0},
                    "session_input_idle_s": 0.0,
                    "host": {"ram_available_gib": 18.0, "commit_available_gib": 18.0},
                    "errors": [],
                }
            )
            await controller.step()
            self.assertEqual(controller.state, "parked")
            self.assertIn(31, closed_fds)  # write end of --owner-fd closed on stop()
            self.assertTrue(port_free[0])

            # Clear foreground restores distinct new Strata owner
            clock[0] += 1.0
            controller.observe(
                {
                    "monotonic_s": clock[0],
                    "foreground": {"pid": 999, "creation_time_100ns": 123, "valid": True, "cpu_cores_used": 0.0},
                    "session_input_idle_s": 120.0,
                    "host": {"ram_available_gib": 18.0, "commit_available_gib": 18.0},
                    "errors": [],
                }
            )
            await controller.step()
            self.assertEqual(controller.state, "ready")
            self.assertNotEqual(controller.identity["owner_id"], identity["owner_id"])

            await adapter.close()

    async def test_tier1_shrink_vram_separated_from_stop_and_guarded_by_fifo(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter, http, nvml_lib, _spawn, _closed, port_free, _clock = self._make_harness(
                Path(tmp), vram_elastic=True
            )
            fifo_state = {"active": False, "pending": 0}
            adapter.bind_scheduler_probe(lambda: dict(fifo_state))

            await adapter.start()
            # Initially free = 15360 - 10000 = 5360 MiB.
            # Busy FIFO must refuse shrink_vram
            fifo_state["pending"] = 1
            with self.assertRaisesRegex(StrataVramError, "FIFO"):
                await adapter.shrink_vram(8000)

            fifo_state["pending"] = 0
            # POST /v1/vram drops used_bytes so free becomes 8360 MiB >= 8000 MiB
            http.on_vram_post = lambda payload: setattr(
                nvml_lib,
                "used_bytes",
                (15360 - max(5360, payload["reserve_mib"] or 0)) * _MIB,
            )
            receipt = await adapter.shrink_vram(8000)
            self.assertEqual(receipt["tier"], "tier1_elastic_vram_shrink")
            self.assertGreaterEqual(receipt["observed_free_mib"], 8000.0)
            # Must NEVER fake stop/port_free/confirmed_process_exits
            self.assertFalse(receipt["stopped"])
            self.assertFalse(receipt["released"])
            self.assertFalse(receipt["port_free"])
            self.assertEqual(receipt["confirmed_process_exits"], 0)
            self.assertFalse(port_free[0])
            self.assertTrue((await adapter.status())["ready"])

            # If NVML fails to reach reserve_mib, raise StrataVramError
            http.on_vram_post = None
            with self.assertRaisesRegex(StrataVramError, "below requested reserve"):
                await adapter.shrink_vram(12000, verify_timeout_s=0.1)

            restore = await adapter.restore_vram()
            self.assertEqual(restore["tier"], "tier1_elastic_vram_restore")
            self.assertFalse(restore["stopped"])

            await adapter.stop((await adapter.status()))
            await adapter.close()

    async def test_shrink_vram_corrective_retry_compensates_segment_alignment_undershoot(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter, http, nvml_lib, _spawn, _closed, port_free, _clock = self._make_harness(
                Path(tmp), vram_elastic=True
            )
            await adapter.start()
            # Start with 800 MiB free (< 1400 MiB requested reserve).
            nvml_lib.used_bytes = (15360 - 800) * _MIB

            # Simulate Strata v0.2.28 512 MiB segment / ~300 MiB CUDA-overhead undershoot:
            # - POST 1400 -> NVML free becomes 1100 MiB (< 1400)
            # - corrective POST (1400 + 300 + 512 = 2212) -> NVML free becomes 1612 MiB (>= 1400)
            def _simulate_strata_vram(payload: dict) -> None:
                req_reserve = int(payload["reserve_mib"])
                if req_reserve <= 1400:
                    nvml_lib.used_bytes = (15360 - 1100) * _MIB
                else:
                    nvml_lib.used_bytes = (15360 - 1612) * _MIB

            http.on_vram_post = _simulate_strata_vram
            receipt = await adapter.shrink_vram(1400, verify_timeout_s=1.0)

            self.assertEqual(
                http.vram_calls,
                [
                    {"reserve_mib": 1400, "device": 0},
                    {"reserve_mib": 2212, "device": 0},
                ],
            )
            self.assertEqual(receipt["tier"], "tier1_elastic_vram_shrink")
            self.assertTrue(receipt["applied"])
            self.assertEqual(receipt["reserve_mib"], 1400)
            self.assertEqual(receipt["requested_reserve_mib"], 2212)
            self.assertEqual(receipt["observed_free_mib"], 1612.0)
            self.assertFalse(receipt["stopped"])
            self.assertFalse(receipt["released"])
            self.assertFalse(receipt["port_free"])
            self.assertEqual(receipt["confirmed_process_exits"], 0)
            self.assertFalse(port_free[0])

            await adapter.stop((await adapter.status()))
            await adapter.close()

    async def test_shrink_vram_forwards_vram_timeout_s_and_preserves_two_arg_http_double(self):
        from unittest import mock
        from aiohttp import ClientTimeout
        from adaptive_inference.colab import strata_adapter as sa

        with tempfile.TemporaryDirectory() as tmp:
            adapter, http, nvml_lib, _spawn, _closed, _port_free, _clock = self._make_harness(
                Path(tmp), vram_elastic=True
            )
            self.assertEqual(adapter.vram_timeout_s, 30.0)
            await adapter.start()

            # 1. Backward compatibility: 2-arg _FakeHttpClient.post_json(path, payload) works.
            receipt_two_arg = await adapter.restore_vram()
            self.assertEqual(receipt_two_arg["tier"], "tier1_elastic_vram_restore")
            self.assertEqual(http.vram_calls[-1], {"reserve_mib": 0, "device": 0})

            # 2. Timeout-aware http_client receives vram_timeout_s on shrink, corrective retry, and restore.
            recorded_timeouts: list[tuple[dict, float | None]] = []

            class _TimeoutAwareHttp(_FakeHttpClient):
                async def post_json(self, path: str, payload: dict, *, timeout_s: float | None = None):
                    if path == "/v1/vram":
                        recorded_timeouts.append((dict(payload), timeout_s))
                    return await super().post_json(path, payload)

            timeout_http = _TimeoutAwareHttp()
            timeout_http.telemetry_payload = dict(http.telemetry_payload)
            timeout_http.status_payload = dict(http.status_payload)
            adapter._http = timeout_http
            adapter.vram_timeout_s = 42.5

            nvml_lib.used_bytes = (15360 - 800) * _MIB

            def _undershoot_then_recover(payload: dict) -> None:
                if int(payload["reserve_mib"]) <= 1400 and payload["reserve_mib"] != 0:
                    nvml_lib.used_bytes = (15360 - 1100) * _MIB
                else:
                    nvml_lib.used_bytes = (15360 - 1612) * _MIB

            timeout_http.on_vram_post = _undershoot_then_recover
            await adapter.shrink_vram(1400, verify_timeout_s=1.0)
            await adapter.restore_vram()

            self.assertEqual(
                recorded_timeouts,
                [
                    ({"reserve_mib": 1400, "device": 0}, 42.5),
                    ({"reserve_mib": 2212, "device": 0}, 42.5),
                    ({"reserve_mib": 0, "device": 0}, 42.5),
                ],
            )

            # 3. _DefaultHttpClient.post_json applies per-call timeout_s override to ClientSession.
            captured_session_timeouts: list[ClientTimeout] = []

            class _FakeResp:
                status = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                async def json(self, content_type=None):
                    return {"ok": True}

            class _FakeSession:
                def __init__(self, *, timeout, trust_env=False):
                    captured_session_timeouts.append(timeout)

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                def post(self, url, json=None, allow_redirects=False):
                    return _FakeResp()

            default_client = sa._DefaultHttpClient("http://127.0.0.1:18098", timeout_s=5.0)
            with mock.patch.object(sa, "ClientSession", _FakeSession):
                status, body = await default_client.post_json("/v1/vram", {"reserve_mib": 0}, timeout_s=30.0)
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(captured_session_timeouts[0].total, 30.0)

            await adapter.stop((await adapter.status()))
            await adapter.close()

    async def test_shrink_vram_refused_without_vram_elastic_and_attestation_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter, http, _nvml, _spawn, _closed, _port_free, _clock = self._make_harness(
                Path(tmp), vram_elastic=False
            )
            await adapter.start()
            with self.assertRaisesRegex(StrataVramError, "vram-elastic"):
                await adapter.shrink_vram(4000)

            # Tamper launch attestation -> status() must fail closed
            http.telemetry_payload["instance"]["launch_attestation"] = "deadbeef" * 8
            with self.assertRaises(StrataAttestationError):
                await adapter.status()

            await adapter.stop(adapter._current_identity)
            await adapter.close()

    async def test_verify_launch_attestation_rejects_non_dict_instance_and_non_ascii(self):
        expected = "ab" * 32
        for bad_payload in (
            {"instance": "not-a-dict"},
            {"instance": ["not", "a", "dict"]},
            {"instance": None},
            {"instance": {"launch_attestation": "café" * 8}},
        ):
            with self.subTest(bad_payload=bad_payload):
                with self.assertRaises(StrataAttestationError):
                    verify_launch_attestation(bad_payload, expected)
        with self.assertRaises(StrataAttestationError):
            verify_launch_attestation({"instance": {"launch_attestation": expected}}, "café" * 8)

    async def test_stop_offloads_terminate_all_and_owner_exited_closes_owner_fd_write(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            adapter, _http, _nvml, _spawn, closed_fds, port_free, _clock = self._make_harness(Path(tmp))
            identity = await adapter.start()
            self.assertEqual(adapter._owner_fd_write, 31)

            # Simulate unexpected owner exit detected by status() -> closes write fd immediately
            adapter._handle.process.returncode = 1
            exited_status = await adapter.status()
            self.assertEqual(exited_status["state"], "owner_exited")
            self.assertIsNone(adapter._owner_fd_write)
            self.assertIn(31, closed_fds)

            # Complete stop() cleanup on the exited handle, then simulate stale fd before second start()
            await adapter.stop(identity)
            self.assertTrue(port_free[0])
            closed_fds.clear()
            adapter._owner_fd_write = 77

            identity2 = await adapter.start()
            self.assertIn(77, closed_fds)
            self.assertEqual(adapter._owner_fd_write, 31)

            loop_thread_id = threading.get_ident()
            terminate_thread_ids: list[int] = []
            orig_terminate_all = adapter.job.terminate_all

            def wrapped_terminate_all(*, grace_s: float = 5.0):
                terminate_thread_ids.append(threading.get_ident())
                return orig_terminate_all(grace_s=grace_s)

            adapter.job.terminate_all = wrapped_terminate_all  # type: ignore[method-assign]
            await adapter.stop(identity2)
            self.assertEqual(len(terminate_thread_ids), 1)
            self.assertNotEqual(terminate_thread_ids[0], loop_thread_id)
            await adapter.close()

    async def test_stop_refuses_when_port_remains_occupied(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter, _http, _nvml, _spawn, _closed, port_free, _clock = self._make_harness(Path(tmp))
            identity = await adapter.start()
            # Force port_free to stay False during stop
            adapter._port_free_fn = lambda p, h: False
            with self.assertRaises(StrataReleaseError):
                await adapter.stop(identity)
            await adapter.close()

    async def test_new_session_strata_engine_owned_pgids_and_verified_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = _create_iq3s_assets(root)
            cfg_path = root / "strata.json"
            cfg_path.write_text(json.dumps(_valid_strata_config(assets)), encoding="utf-8")
            ready_file = root / "ready.json"
            proc_root = root / "proc"
            cg_root = root / "cgroup"
            (proc_root / "pressure").mkdir(parents=True)
            (proc_root / "self").mkdir(parents=True)
            (cg_root / "jupyter-children").mkdir(parents=True)
            (proc_root / "self" / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")
            meminfo = proc_root / "meminfo"
            meminfo.write_text(
                f"MemTotal: {24 * 1024 * 1024} kB\n"
                f"MemAvailable: {18 * 1024 * 1024} kB\n"
                "SwapTotal: 0 kB\nSwapFree: 0 kB\n",
                encoding="utf-8",
            )
            (proc_root / "stat").write_text("cpu  100 0 50 850 0 0 0 0 0 0\n", encoding="utf-8")
            (proc_root / "pressure" / "cpu").write_text("some avg10=0.20 avg60=0.10 avg300=0.05 total=5\n", encoding="utf-8")
            (proc_root / "pressure" / "memory").write_text("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n", encoding="utf-8")

            clock = [100.0]
            procs: dict[int, _FakeProcess] = {}
            stats = {}
            pgid_members: dict[int, set[int]] = {}
            port_free = [True]
            block_descendant_exit = [True]
            signals_sent: list[tuple[int, int]] = []
            http = _FakeHttpClient()

            class _ProcNvmlLib(_FakeNvmlLib):
                def __init__(self) -> None:
                    super().__init__(total_mib=15360, used_mib=10000)
                    self.compute_procs: list[tuple[int, int]] = []

                def nvmlDeviceGetComputeRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
                    count_ptr.contents.value = len(self.compute_procs)
                    for idx, (pid, mem) in enumerate(self.compute_procs):
                        buf[idx].pid = pid
                        buf[idx].usedGpuMemory = mem
                        buf[idx].gpuInstanceId = 0xFFFFFFFF
                        buf[idx].computeInstanceId = 0xFFFFFFFF
                    return NVML_SUCCESS

            nvml_lib = _ProcNvmlLib()
            nvml_reader = LinuxNvmlReader(library=nvml_lib, clock=lambda: clock[0])

            def write_proc(pid: int, comm: str, *, ppid: int, pgid: int, starttime: int, cmdline: list[str]) -> None:
                trailing = [
                    "S", str(ppid), str(pgid), str(pgid), "0", "-1", "4194304",
                    "10", "0", "0", "0", "5", "2", "0",
                    "0", "20", "0", "4", "0", str(starttime),
                    "123456", "1024",
                ]
                line = f"{pid} ({comm}) " + " ".join(trailing) + "\n"
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "stat").write_text(line, encoding="utf-8")
                (pdir / "cmdline").write_bytes(b"\x00".join(t.encode("utf-8") for t in cmdline) + b"\x00")
                (pdir / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")
                stats[pid] = parse_proc_stat(line)

            # Host process (PID 100, PGID 100)
            write_proc(100, "python3", ppid=1, pgid=100, starttime=10, cmdline=["python3", "-m", "colab_host"])

            def popen(cmd, **kwargs):
                pid = 800
                proc = _FakeProcess(pid)
                procs[pid] = proc
                write_proc(pid, "python3", ppid=100, pgid=800, starttime=44800, cmdline=cmd)
                pgid_members[800] = {800}

                # serve.server spawns its C++ strata engine child with start_new_session=True (PID 900, PPID 800, PGID 900)
                write_proc(900, "strata", ppid=800, pgid=900, starttime=44900, cmdline=["strata", "--server"])
                pgid_members[900] = {900}
                nvml_lib.compute_procs = [(900, 9000 * _MIB)]
                port_free[0] = False

                attest_hex = kwargs["env"]["STRATA_OWNER_ATTEST_KEY"]
                expected = compute_launch_attestation(bytes.fromhex(attest_hex), cfg_path.read_bytes(), cmd[4:])
                http.telemetry_payload = {"instance": {"id": "inst-800", "launch_attestation": expected}}
                ready_file.write_text(json.dumps({"pid": 800, "instance_id": "inst-800"}), encoding="utf-8")
                return proc

            def killpg(pgid: int, sig: int) -> None:
                signals_sent.append((pgid, sig))
                if pgid == 800:
                    procs[800].returncode = -sig
                    pgid_members[800].clear()
                elif pgid == 900:
                    if not block_descendant_exit[0]:
                        pgid_members[900].clear()
                        port_free[0] = True

            def read_stat(pid: int):
                if pid not in stats:
                    raise FileNotFoundError(pid)
                return stats[pid]

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 90 + pid,
                pidfd_send_signal=lambda fd, sig: None,
                poll_pidfd=lambda fd, t: any(p.returncode is not None for p in procs.values()),
                close_fd=lambda fd: None,
                killpg=killpg,
                getpgid=lambda pid: stats[pid].pgid,
                read_stat=read_stat,
                list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
                list_descendant_pids_and_pgids=lambda roots: list_descendant_pids_and_pgids(
                    roots, proc_root=proc_root
                ),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda o, a: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )
            job = PosixJob("strata-new-session-job", ops=ops, cleanup_on_exit=False)
            spec = StrataLaunchSpec(
                executable="python3",
                config_path=cfg_path,
                ready_file=ready_file,
                mode="serve_module",
                vram_elastic=True,
                low_ram_t4=True,
                shutdown_timeout_s=0.2,
            )

            async def _async_sleep(dt: float) -> None:
                clock[0] += dt
                await asyncio.sleep(0)

            adapter = StrataLinuxAdapter(
                spec,
                job=job,
                posix_ops=ops,
                nvml_reader=nvml_reader,
                http_client=http,
                proc_meminfo_path=meminfo,
                port_free_fn=lambda p, h: port_free[0],
                pipe_fn=lambda: (30, 31),
                close_fd_fn=lambda fd: None,
                clock=lambda: clock[0],
                async_sleep=_async_sleep,
                state_dir=root / "state",
            )

            identity = await adapter.start()
            self.assertEqual(job.owned_pgids(), {800, 900})
            self.assertEqual(adapter.owned_pgids(), {800, 900})

            reader = LinuxActivityReader(
                proc_root=proc_root,
                cgroup_root=cg_root,
                nvml_reader=nvml_reader,
                host_pid=100,
                host_pgid=100,
                owned_pgids_fn=adapter.owned_pgids,
                clock=lambda: clock[0],
                clk_tck=100,
            )
            policy = ColabContentionPolicy(
                ignored_identities=[(100, 10)],
                recovery_s=0.0,
                engage_samples=1,
            )
            sample = reader.sample()
            self.assertEqual(sample["errors"], [])
            self.assertEqual(sample["gpu"]["external_compute_pids"], [])
            self.assertEqual(sample["external_contenders"], [])
            self.assertTrue(policy.observe(sample, clock[0]))
            self.assertNotEqual(policy.reason, "external_gpu_contention")
            self.assertFalse(policy.yield_requested)

            # Fail closed: if descendant PGID 900 lingers even after PGID 800 exits,
            # stop() must raise StrataReleaseError rather than declaring port_free / released=True.
            with self.assertRaises(StrataReleaseError):
                await adapter.stop(identity)
            self.assertFalse(port_free[0])
            self.assertIsNone(adapter._released_proof)

            # Once descendant PGID 900 also exits cleanly, stop() succeeds and clears both PGIDs.
            block_descendant_exit[0] = False
            proof = await adapter.stop(identity)
            self.assertTrue(proof["released"])
            self.assertTrue(proof["cleanup_confirmed"])
            self.assertTrue(proof["port_free"])
            self.assertEqual(proof["remaining_pgid_pids"], [])
            self.assertEqual(proof["descendant_pgids"], [900])
            self.assertIn((800, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertIn((900, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertEqual(adapter.owned_pgids(), set())
            await adapter.close()


if __name__ == "__main__":
    unittest.main()
