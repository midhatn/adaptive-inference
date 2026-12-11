# SPDX-License-Identifier: Apache-2.0
"""Portable unit & handoff integration tests for `LlamaCppLinuxAdapter`."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from adaptive_inference.adapters import prepare_request
from adaptive_inference.colab.colab_host import ColabCapacityController
from adaptive_inference.colab.linux_activity import ColabContentionPolicy
from adaptive_inference.colab.llamacpp_adapter import (
    DEFAULT_MODEL_ID,
    FORBIDDEN_LEGACY_FLAGS,
    REQUIRED_KV_CACHE_TYPE,
    REQUIRED_MAX_CONTEXT,
    REQUIRED_MAX_TOKENS,
    REQUIRED_REASONING_BUDGET_TOKENS,
    ContainerMemorySnapshot,
    LlamaCppConfigError,
    LlamaCppLaunchSpec,
    LlamaCppLinuxAdapter,
    LlamaCppReleaseError,
    LlamaCppStartupError,
    LlamaCppUnsupportedOperationError,
    LlamaCppVramError,
    discover_split_gguf_shards,
    validate_llamacpp_assets,
    validate_llamacpp_config,
)
from adaptive_inference.colab.nvml_linux import NvmlDeviceSnapshot
from adaptive_inference.colab.posix_process import PosixJob, PosixOps, ProcStat
from adaptive_inference.config import Config
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.scheduler import Scheduler


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    async def sleep(self, dt: float) -> None:
        self.now += float(dt)


class _FakeNvml:
    def __init__(self, *, free_mib: float = 14800.0, total_mib: float = 15360.0) -> None:
        self.free_mib = free_mib
        self.total_mib = total_mib
        self.closed = False

    def sample(self, index: int = 0) -> NvmlDeviceSnapshot:
        mib = 1024 * 1024
        used_mib = max(0.0, self.total_mib - self.free_mib)
        return NvmlDeviceSnapshot(
            device_index=index,
            name="Tesla T4",
            total_bytes=int(self.total_mib * mib),
            used_bytes=int(used_mib * mib),
            free_bytes=int(self.free_mib * mib),
            total_mib=self.total_mib,
            used_mib=used_mib,
            free_mib=self.free_mib,
            gpu_util_pct=0,
            mem_util_pct=0,
            compute_pids=(),
            graphics_pids=(),
            compute_process_memory_bytes={},
            graphics_process_memory_bytes={},
            sampled_at=1000.0,
        )

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, pid: int, pgid: int, *, early_exit_rc: int | None = None) -> None:
        self.pid = pid
        self.pgid = pgid
        self.returncode: int | None = early_exit_rc
        self.signals: list[int] = []

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def _make_fake_ops(clock: _FakeClock, *, early_exit_rc: int | None = None) -> tuple[PosixOps, dict]:
    state: dict = {
        "next_pid": 41000,
        "next_fd": 200,
        "procs": {},
        "starts": {},
        "fd_to_pid": {},
        "cmds": [],
        "envs": [],
    }

    def _popen(args, **kwargs):
        pid = state["next_pid"]
        state["next_pid"] += 10
        proc = _FakeProc(pid, pid, early_exit_rc=early_exit_rc)
        state["procs"][pid] = proc
        state["starts"][pid] = 9000 + pid
        state["cmds"].append([str(a) for a in args])
        env = kwargs.get("env")
        state["envs"].append(dict(env) if env is not None else None)
        return proc

    def _pidfd_open(pid: int, flags: int = 0) -> int:
        del flags
        fd = state["next_fd"]
        state["next_fd"] += 1
        state["fd_to_pid"][fd] = pid
        return fd

    def _pidfd_send_signal(fd: int, sig: int) -> None:
        pid = state["fd_to_pid"].get(fd)
        proc = state["procs"].get(pid)
        if proc is not None and proc.returncode is None:
            proc.signals.append(sig)
            proc.returncode = -sig

    def _poll_pidfd(fd: int, timeout_s: float) -> bool:
        del timeout_s
        pid = state["fd_to_pid"].get(fd)
        proc = state["procs"].get(pid)
        return proc is None or proc.returncode is not None

    def _close_fd(fd: int) -> None:
        state["fd_to_pid"].pop(fd, None)

    def _killpg(pgid: int, sig: int) -> None:
        for proc in state["procs"].values():
            if proc.pgid == pgid and proc.returncode is None:
                proc.signals.append(sig)
                proc.returncode = -sig

    def _getpgid(pid: int) -> int:
        return state["procs"][pid].pgid

    def _read_stat(pid: int) -> ProcStat:
        proc = state["procs"].get(pid)
        if proc is None or proc.returncode is not None:
            raise ProcessLookupError(pid)
        return ProcStat(
            pid=pid,
            comm="llama-server",
            state="S",
            ppid=1,
            pgid=proc.pgid,
            session=proc.pgid,
            utime_ticks=0,
            stime_ticks=0,
            starttime_ticks=state["starts"][pid],
        )

    def _list_pgid_pids(pgid: int) -> set[int]:
        return {p.pid for p in state["procs"].values() if p.pgid == pgid and p.returncode is None}

    ops = PosixOps(
        is_linux=True,
        popen=_popen,
        pidfd_open=_pidfd_open,
        pidfd_send_signal=_pidfd_send_signal,
        poll_pidfd=_poll_pidfd,
        close_fd=_close_fd,
        killpg=_killpg,
        getpgid=_getpgid,
        read_stat=_read_stat,
        list_pgid_pids=_list_pgid_pids,
        list_descendant_pids_and_pgids=lambda _pids: (set(), set()),
        list_cgroup_pids=lambda _p: set(),
        prctl=lambda _opt, _arg: 0,
        monotonic=clock,
        sleep=lambda _dt: None,
    )
    return ops, state


class _FakeRouterHttp:
    def __init__(
        self,
        *,
        model_id: str = DEFAULT_MODEL_ID,
        load_steps: list[str] | None = None,
        unload_steps: list[str] | None = None,
        load_failed: bool = False,
        health_ok: bool = True,
    ) -> None:
        self.model_id = model_id
        self.load_steps = list(load_steps or ["unloaded", "loading", "loaded"])
        self.unload_steps = list(unload_steps or ["unloaded"])
        self.load_failed = load_failed
        self.health_ok = health_ok
        self.state = self.load_steps[0]
        self._loading = False
        self._unloading = False
        self._load_idx = 0
        self._unload_idx = 0
        self.calls: list[tuple[str, str, dict | None]] = []

    async def get_json(self, path: str) -> tuple[int, dict]:
        self.calls.append(("GET", path, None))
        if path == "/health":
            return (200, {"status": "ok"}) if self.health_ok else (503, {"status": "error"})
        if path == "/models":
            if self._loading and self._load_idx < len(self.load_steps):
                self.state = self.load_steps[self._load_idx]
                self._load_idx += 1
                if self._load_idx >= len(self.load_steps):
                    self._loading = False
            elif self._unloading and self._unload_idx < len(self.unload_steps):
                self.state = self.unload_steps[self._unload_idx]
                self._unload_idx += 1
                if self._unload_idx >= len(self.unload_steps):
                    self._unloading = False
            st: dict = {"value": self.state}
            if self.load_failed and self._load_idx > 0:
                st = {"value": "unloaded", "failed": True, "exit_code": 1}
            return 200, {"data": [{"id": self.model_id, "status": st}]}
        return 404, {"error": "not_found"}

    async def post_json(self, path: str, payload: dict, *, timeout_s: float | None = None) -> tuple[int, dict]:
        del timeout_s
        self.calls.append(("POST", path, dict(payload)))
        if path == "/models/load":
            self._loading = True
            self._unloading = False
            self._load_idx = 1 if len(self.load_steps) > 1 else 0
            return 200, {"success": True}
        if path.startswith("/models/unload"):
            self._unloading = True
            self._loading = False
            self._unload_idx = 0
            return 200, {"success": True}
        return 404, {"error": "not_found"}


def _create_fake_iq3s_assets(root: Path, *, with_mmproj: bool = True) -> tuple[Path, Path | None]:
    s1 = root / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
    s2 = root / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00002-of-00002.gguf"
    s1.write_bytes(b"GGUF-shard-1")
    s2.write_bytes(b"GGUF-shard-2-ple")
    mm = None
    if with_mmproj:
        mm = root / "mmproj-Qwen3.8-Flash-Next-BF16.gguf"
        mm.write_bytes(b"GGUF-mmproj")
    return s1, mm


def _make_t4_spec(root: Path, **overrides) -> LlamaCppLaunchSpec:
    s1, mm = _create_fake_iq3s_assets(root)
    kwargs = dict(
        executable="/opt/llama/bin/llama-server",
        model_path=s1,
        preset_path=root / "llamacpp-models.ini",
        mmproj_path=mm,
        low_ram_t4=True,
        load_mode="mmap",
        lazy_mode="on",
        cache_ram_mib=0,
        moe_cache_mib=6144,
        moe_cache_cpu_share=0.0,
        lib_dirs=("/opt/llama/bin",),
    )
    kwargs.update(overrides)
    return LlamaCppLaunchSpec(**kwargs)


class LlamaCppConfigAndAssetTests(unittest.TestCase):
    def test_t4_low_ram_validation_and_env_guardrails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            checked = validate_llamacpp_config(spec, require_low_ram_flags=True, check_assets=True, require_mmproj=True)
            self.assertTrue(checked["valid"])
            self.assertEqual(checked["ctx_size"], REQUIRED_MAX_CONTEXT)
            self.assertEqual(checked["max_tokens"], REQUIRED_MAX_TOKENS)
            self.assertEqual(checked["reasoning_budget_tokens"], REQUIRED_REASONING_BUDGET_TOKENS)

            env = spec.build_env({"PATH": "/usr/bin", "HERMES_SECRET": "drop", "STRATA_FOO": "drop"})
            self.assertEqual(env["LLAMA_MOE_CACHE_DIRECT_IO"], "1")
            self.assertIn("/opt/llama/bin", env["LD_LIBRARY_PATH"])
            self.assertNotIn("HERMES_SECRET", env)
            self.assertNotIn("STRATA_FOO", env)

            bad_cases = [
                {"load_mode": "dio"},
                {"load_mode": "auto"},
                {"lazy_mode": "off"},
                {"lazy_mode": "auto"},
                {"cache_ram_mib": 8192},
                {"moe_cache_cpu_share": 0.25},
                {"no_mmproj_offload": False},
                {"fit": "on"},
                {"ctx_size": 32768},
                {"max_tokens": 512},
                {"cache_type_k": "f16"},
                {"reasoning_budget_tokens": 2048},
                {"models_max": 2},
                {"sleep_idle_seconds": 0},
            ]
            for bad in bad_cases:
                with self.subTest(bad=bad):
                    bad_spec = _make_t4_spec(root, **bad)
                    with self.assertRaises(LlamaCppConfigError):
                        validate_llamacpp_config(bad_spec, require_low_ram_flags=True)

    def test_rejects_all_pr28334_removed_legacy_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1, mm = _create_fake_iq3s_assets(root)
            for flag in sorted(FORBIDDEN_LEGACY_FLAGS) + ["--mmproj-offload", "--load-mode=dio"]:
                with self.subTest(flag=flag):
                    with self.assertRaises(LlamaCppConfigError):
                        LlamaCppLaunchSpec(
                            executable="llama-server",
                            model_path=s1,
                            preset_path=root / "m.ini",
                            mmproj_path=mm,
                            extra_args=(flag,),
                        )

    def test_l4_and_multigpu_preset_ini_and_router_command(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1, mm = _create_fake_iq3s_assets(root)
            spec = LlamaCppLaunchSpec(
                executable="/tmp/llama/llama-server",
                model_path=s1,
                preset_path=root / "models.ini",
                mmproj_path=mm,
                low_ram_t4=False,
                load_mode="auto",
                lazy_mode="auto",
                moe_cache_mib=14336,
                split_mode="layer",
                tensor_split="1,1",
            )
            checked = validate_llamacpp_config(spec, require_low_ram_flags=False, check_assets=True)
            self.assertTrue(checked["valid"])

            ini = spec.render_preset_ini()
            self.assertIn("version = 1", ini)
            self.assertIn(f"[{DEFAULT_MODEL_ID}]", ini)
            self.assertIn("mmproj-offload = false", ini)
            self.assertIn("load-mode = auto", ini)
            self.assertIn("lazy-mode = auto", ini)
            self.assertIn("moe-cache-mib = 14336", ini)
            self.assertIn("split-mode = layer", ini)
            self.assertIn("tensor-split = 1,1", ini)
            self.assertIn("reasoning-budget = 8192", ini)
            self.assertIn(f"cache-type-k = {REQUIRED_KV_CACHE_TYPE}", ini)

            cmd = spec.build_command()
            self.assertIn("--models-preset", cmd)
            self.assertIn("--models-max", cmd)
            self.assertIn("--no-models-autoload", cmd)
            for forbidden_direct in ("-m", "--model", "-hf", "-dr"):
                self.assertNotIn(forbidden_direct, cmd)

            rt = LlamaCppLaunchSpec.from_dict(spec.to_dict())
            self.assertEqual(rt, spec)

    def test_split_gguf_shard_discovery_and_ple_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1 = root / "Model-00001-of-00002.gguf"
            s1.write_bytes(b"shard1")
            shards = discover_split_gguf_shards(s1)
            self.assertEqual(len(shards), 2)
            with self.assertRaises(LlamaCppConfigError):
                validate_llamacpp_assets(model_path=s1)
            ple = root / "external-ple.gguf"
            ple.write_bytes(b"ple")
            ok = validate_llamacpp_assets(model_path=s1, ple_shard_path=ple)
            self.assertEqual(ok["ple_shard"], str(ple))
            with self.assertRaises(LlamaCppConfigError):
                validate_llamacpp_assets(model_path=s1, ple_shard_path=ple, require_mmproj=True)


class LlamaCppAdapterLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_prepare_parked_start_unload_load_and_stop_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            clock = _FakeClock()
            ops, state = _make_fake_ops(clock)
            nvml = _FakeNvml(free_mib=14900.0)
            http = _FakeRouterHttp(
                load_steps=["unloaded", "loading", "loaded"],
                unload_steps=["loaded", "unloaded"],
            )
            port_free = [True]
            state_dir = root / "state"
            adapter = LlamaCppLinuxAdapter(
                spec,
                job=PosixJob("test-llama", ops=ops, cleanup_on_exit=False),
                posix_ops=ops,
                nvml_reader=nvml,
                http_client=http,
                memory_reader=lambda: {"available_ram_gib": 11.2, "available_commit_gib": 11.2},
                port_free_fn=lambda port, host: port_free[0],
                clock=clock,
                async_sleep=clock.sleep,
                state_dir=state_dir,
            )

            parked = await adapter.prepare_parked()
            self.assertEqual(parked["state"], "parked")
            self.assertEqual(parked["backend_kind"], "llamacpp")
            self.assertTrue(parked["backend_port_free"])

            started = await adapter.start()
            self.assertTrue(started["ready"])
            self.assertTrue(started["loaded"])
            self.assertEqual(started["model_status"], "loaded")
            self.assertTrue(spec.preset_path.is_file())
            self.assertEqual(state["envs"][0]["LLAMA_MOE_CACHE_DIRECT_IO"], "1")
            owner_rec = json.loads((state_dir / "runtime-owner.json").read_text(encoding="utf-8"))
            self.assertTrue(owner_rec["active"])
            self.assertEqual(owner_rec["backend_kind"], "llamacpp")
            self.assertEqual(owner_rec["owner_id"], started["owner_id"])

            st = await adapter.status()
            self.assertTrue(st["ready"])
            self.assertEqual(st["state"], "ready")

            with self.assertRaises(LlamaCppUnsupportedOperationError) as cm:
                await adapter.shrink_vram(1400)
            self.assertIsInstance(cm.exception, LlamaCppVramError)
            with self.assertRaises(LlamaCppUnsupportedOperationError):
                await adapter.restore_vram()

            adapter.bind_scheduler_probe(lambda: {"active": 1, "pending": 0})
            with self.assertRaises(LlamaCppReleaseError):
                await adapter.unload_model()

            adapter.bind_scheduler_probe(lambda: {"active": 0, "pending": 0})
            unloaded = await adapter.unload_model()
            self.assertTrue(unloaded["unloaded"])
            self.assertFalse(unloaded["sync_wait_confirmed"])
            self.assertGreaterEqual(unloaded["fallback_poll_iterations"], 1)

            reloaded = await adapter.load_model()
            self.assertTrue(reloaded["loaded"])
            self.assertTrue(reloaded["ready"])

            with self.assertRaises(LlamaCppReleaseError):
                await adapter.stop("wrong-owner")

            port_free[0] = True
            proof = await adapter.stop(started)
            self.assertTrue(proof["released"])
            self.assertTrue(proof["cleanup_confirmed"])
            self.assertTrue(proof["port_free"])
            self.assertEqual(proof["confirmed_process_exits"], proof["retained_processes"])
            owner_after = json.loads((state_dir / "runtime-owner.json").read_text(encoding="utf-8"))
            self.assertFalse(owner_after["active"])
            self.assertTrue(owner_after["cleanup_confirmed"])

            cap = await adapter.fresh_capacity()
            self.assertTrue(cap["complete"])
            self.assertEqual(cap["available_ram_gib"], 11.2)
            self.assertEqual(cap["available_vram_mib"], 14900.0)
            await adapter.close()

    async def test_start_fails_closed_on_router_model_failure_and_cleans_pgid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            clock = _FakeClock()
            ops, _ = _make_fake_ops(clock)
            http = _FakeRouterHttp(load_steps=["unloaded", "loading"], load_failed=True)
            state_dir = root / "state"
            adapter = LlamaCppLinuxAdapter(
                spec,
                job=PosixJob("test-fail", ops=ops, cleanup_on_exit=False),
                posix_ops=ops,
                nvml_reader=_FakeNvml(),
                http_client=http,
                port_free_fn=lambda p, h: True,
                clock=clock,
                async_sleep=clock.sleep,
                state_dir=state_dir,
            )
            with self.assertRaises(LlamaCppStartupError):
                await adapter.start()
            self.assertEqual(adapter.owned_pgids(), set())
            rec = json.loads((state_dir / "runtime-owner.json").read_text(encoding="utf-8"))
            self.assertFalse(rec["active"])
            self.assertIn("startup_error", rec)

    async def test_stop_refuses_occupied_port_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            clock = _FakeClock()
            ops, _ = _make_fake_ops(clock)
            http = _FakeRouterHttp(load_steps=["unloaded", "loaded"], unload_steps=["unloaded"])
            port_free = [True]
            adapter = LlamaCppLinuxAdapter(
                spec,
                job=PosixJob("test-port", ops=ops, cleanup_on_exit=False),
                posix_ops=ops,
                nvml_reader=_FakeNvml(),
                http_client=http,
                port_free_fn=lambda p, h: port_free[0],
                clock=clock,
                async_sleep=clock.sleep,
            )
            started = await adapter.start()
            port_free[0] = False
            with self.assertRaises(LlamaCppReleaseError):
                await adapter.stop(started)

    async def test_handoff_controller_park_restore_and_distinct_owner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            clock = _FakeClock()
            ops, _ = _make_fake_ops(clock)
            http = _FakeRouterHttp(load_steps=["unloaded", "loaded"], unload_steps=["unloaded"])
            adapter = LlamaCppLinuxAdapter(
                spec,
                job=PosixJob("test-handoff", ops=ops, cleanup_on_exit=False),
                posix_ops=ops,
                nvml_reader=_FakeNvml(free_mib=14800.0),
                http_client=http,
                memory_reader=lambda: {"available_ram_gib": 10.5, "available_commit_gib": 10.5},
                port_free_fn=lambda p, h: True,
                clock=clock,
                async_sleep=clock.sleep,
            )
            policy = ColabContentionPolicy(recovery_s=0.1)
            ctrl = ColabCapacityController(
                adapter,
                policy,
                clock=clock,
                disk_path=root,
                restore_disk_gib=0.1,
            )
            ctrl.bind_scheduler(Scheduler(Config(backend_kind="llamacpp"), capacity=ctrl))

            first = await adapter.start()
            owner1 = first["owner_id"]
            await ctrl.initialize(parked=False)
            self.assertEqual(ctrl.state, "ready")

            prepared = prepare_request(
                "llamacpp",
                {
                    "model": DEFAULT_MODEL_ID,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": REQUIRED_MAX_TOKENS,
                    "reasoning_effort": "high",
                },
            )
            self.assertNotIn("reasoning_budget_tokens", prepared)

            def _idle_sample() -> dict:
                return {
                    "monotonic_s": clock(),
                    "foreground": {"valid": True, "pid": 1, "creation_time_100ns": 100, "cpu_cores_used": 0.0},
                    "host": {"ram_available_gib": 10.5, "commit_available_gib": 10.5},
                    "gpu": {"external_compute_pids": [], "external_graphics_pids": []},
                    "session_input_idle_s": 120.0,
                    "interactive_requests_active": False,
                    "errors": [],
                }

            ctrl.observe(_idle_sample())
            clock.now += 0.2
            ctrl.observe(_idle_sample())
            self.assertTrue(policy.allowed, f"policy blocked: {policy.reason}")
            acq_task = asyncio.create_task(
                ctrl.acquire_tool(ToolRequirements(ram_gib=2.0, commit_gib=2.0, vram_mib=2048.0), timeout_s=30.0)
            )
            await asyncio.sleep(0)
            await ctrl.step()
            grant = await asyncio.wait_for(acq_task, timeout=5.0)
            self.assertEqual(ctrl.state, "parked")
            ctrl.complete_tool(grant, owned_processes_exited=True)
            clock.now += 1.0
            ctrl.observe(_idle_sample())
            await ctrl.step()
            self.assertEqual(ctrl.state, "ready")
            self.assertIsNotNone(adapter.owner_id)
            self.assertNotEqual(adapter.owner_id, owner1)
            await adapter.close()

    async def test_colab_host_accepts_llamacpp_and_rejects_unsupported_backend(self) -> None:
        from adaptive_inference.colab.colab_host import ColabHost
        from adaptive_inference.colab.linux_activity import LinuxActivityReader

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = _make_t4_spec(root)
            clock = _FakeClock()
            ops, _ = _make_fake_ops(clock)
            adapter = LlamaCppLinuxAdapter(
                spec,
                job=PosixJob("test-host", ops=ops, cleanup_on_exit=False),
                posix_ops=ops,
                nvml_reader=_FakeNvml(),
                http_client=_FakeRouterHttp(),
                port_free_fn=lambda p, h: True,
                clock=clock,
                async_sleep=clock.sleep,
            )
            host = ColabHost(
                Config(backend_kind="llamacpp", backend_url="http://127.0.0.1:18098/v1"),
                local_dir=root / "local",
                adapter=adapter,
                reader=LinuxActivityReader(owned_pgids_fn=adapter.owned_pgids),
                verify_local_posix=False,
            )
            self.assertEqual(host.config.backend_kind, "llamacpp")

            with self.assertRaisesRegex(ValueError, "backend_kind"):
                ColabHost(
                    Config(backend_kind="vllm", backend_url="http://127.0.0.1:18098/v1"),
                    local_dir=root / "local2",
                    adapter=adapter,
                    reader=LinuxActivityReader(owned_pgids_fn=adapter.owned_pgids),
                    verify_local_posix=False,
                )


    def test_direct_io_moe_cache_flag_round_trips_and_sets_env_on_non_t4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = LlamaCppLaunchSpec(
                executable="/usr/local/bin/llama-server",
                model_path=root / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf",
                preset_path=root / "m.ini",
                low_ram_t4=False,
                direct_io_moe_cache=True,
                load_mode="mmap",
                lazy_mode="on",
                moe_cache_mib=12288,
            )
            env = spec.build_env({})
            self.assertEqual(env.get("LLAMA_MOE_CACHE_DIRECT_IO"), "1")
            rebuilt = LlamaCppLaunchSpec.from_dict(spec.to_dict())
            self.assertTrue(rebuilt.direct_io_moe_cache)
            self.assertEqual(rebuilt.build_env({}).get("LLAMA_MOE_CACHE_DIRECT_IO"), "1")


if __name__ == "__main__":
    unittest.main()
