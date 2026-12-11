"""Cross-platform + Win32 unit and PersistentDesktopHost tests for LlamaCppWindowsAdapter."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from adaptive_inference.config import Config
from adaptive_inference.demand import DemandIdentity, DemandRegistry, NAMESPACE, Registration
from adaptive_inference.desktop import load_feasibility
from adaptive_inference.desktop.llamacpp_windows_adapter import (
    DEFAULT_WINDOWS_LLAMACPP_PORT,
    DEFAULT_WINDOWS_MODEL_ID,
    LlamaCppWindowsAdapter,
    LlamaCppWindowsConfigError,
    LlamaCppWindowsDriver,
    LlamaCppWindowsHost,
    LlamaCppWindowsLaunchSpec,
    LlamaCppWindowsUnsupportedOperationError,
    WindowsJobBox,
    WindowsProcessHandle,
    build_windows_llamacpp_spec,
    checked_windows_gpu_sample,
    checked_windows_host_sample,
    is_windows_port_free,
    plan_llamacpp_windows_startup,
    query_windows_process_creation_filetime,
    read_windows_host_memory,
)
from adaptive_inference.desktop.native_owner_adapter import OwnerStartupError
from adaptive_inference.desktop.persistent_host import PersistentDesktopHost
from adaptive_inference.handoff import ForegroundPolicy, ToolRequirements
from adaptive_inference.task_store import TaskStore


class _FakeJob:
    def __init__(self) -> None:
        self.contained = False
        self.children: set[int] = set()

    def contain_current_process(self) -> None:
        self.contained = True

    def active_process_ids(self) -> set[int]:
        return {os.getpid(), *self.children}


class _FakeJobBox:
    def __init__(self) -> None:
        self.assigned: list[int] = []
        self.pids: set[int] = set()
        self.terminated = False
        self.closed = False

    def assign_process(self, proc_handle: int) -> None:
        self.assigned.append(proc_handle)

    def active_pids(self) -> set[int]:
        return set(self.pids)

    def terminate(self, exit_code: int = 0) -> None:
        del exit_code
        self.terminated = True
        self.pids.clear()

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, pid: int, *, exit_immediately: int | None = None) -> None:
        self.pid = pid
        self._handle = pid * 10
        self._rc: int | None = exit_immediately

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        if self._rc is None:
            self._rc = 0

    def kill(self) -> None:
        if self._rc is None:
            self._rc = -9

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self._rc is None:
            self._rc = 0
        return self._rc


class _FakeRouterHttp:
    def __init__(self, model_id: str = DEFAULT_WINDOWS_MODEL_ID, *, fail_load: bool = False) -> None:
        self.model_id = model_id
        self.fail_load = fail_load
        self.state = "unloaded"
        self.load_calls = 0
        self.unload_calls = 0

    def get_json(self, path: str, *, timeout_s: float | None = None) -> tuple[int, dict]:
        del timeout_s
        if path == "/health":
            return 200, {"status": "ok"}
        if path == "/models":
            entry = {
                "id": self.model_id,
                "status": {"value": self.state, "failed": self.fail_load and self.load_calls > 0},
            }
            return 200, {"data": [entry]}
        return 404, {"error": "not_found"}

    def post_json(self, path: str, payload: dict, *, timeout_s: float | None = None) -> tuple[int, dict]:
        del payload, timeout_s
        if path == "/models/load":
            self.load_calls += 1
            self.state = "failed" if self.fail_load else "loaded"
            return 200, {"ok": True}
        if path.startswith("/models/unload"):
            self.unload_calls += 1
            self.state = "unloaded"
            return 200, {"ok": True}
        return 404, {"error": "not_found"}


class _FakeRetainedHandle:
    def __init__(self, proc: _FakeProc, record: dict) -> None:
        self._proc = proc
        self.record = dict(record)
        self.closed = False

    def exited(self) -> bool:
        return self._proc.poll() is not None

    def close(self) -> None:
        self.closed = True


class _FakeRunner:
    def __init__(self, app, **kw) -> None:
        del kw
        self.app = app
        self.open = False
        self.cleaned = False

    async def setup(self) -> None:
        self.open = True

    async def cleanup(self) -> None:
        self.cleaned = True


class _FakeSite:
    def __init__(self, runner, host, port) -> None:
        del runner, host, port
        self.open = False

    async def start(self) -> None:
        self.open = True

    async def stop(self) -> None:
        self.open = False


class _FakeDesktopReader:
    def __init__(self) -> None:
        self.busy = False

    def sample(self) -> dict:
        return {
            "monotonic_s": time.monotonic(),
            "session_input_idle_s": 0.0 if self.busy else 100.0,
            "foreground": {"pid": 44, "creation_time_100ns": 55, "valid": True, "cpu_cores_used": 0.0},
            "host": {"ram_available_gib": 40.0, "commit_available_gib": 60.0},
            "errors": [],
        }


def _make_fake_assets(root: Path) -> tuple[Path, str, Path, Path]:
    exe = root / "llama-server.exe"
    exe.write_bytes(b"MZ-fake-llama-server-b13171")
    exe_sha = hashlib.sha256(exe.read_bytes()).hexdigest()
    model = root / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
    model.write_bytes(b"GGUF-fake-shard-1")
    mmproj = root / "mmproj-Qwen3.8-Flash-Next-BF16.gguf"
    mmproj.write_bytes(b"GGUF-fake-mmproj")
    return exe, exe_sha, model, mmproj


class LlamaCppWindowsSpecTests(unittest.TestCase):
    def test_spec_validation_and_preset_rendering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe, exe_sha, model, mmproj = _make_fake_assets(root)
            spec = LlamaCppWindowsLaunchSpec(
                executable=exe,
                executable_sha256=exe_sha,
                model_path=model,
                preset_path=root / "state" / "llamacpp-models.ini",
                state_dir=root / "state",
                mmproj_path=mmproj,
                direct_io_moe_cache=True,
                dll_dirs=(str(root / "cuda_dlls"),),
            )
            ini = spec.render_preset_ini()
            self.assertNotIn("\r\n", ini)
            self.assertIn("ctx-size = 65536", ini)
            self.assertIn("cache-type-k = q8_0", ini)
            self.assertIn("cache-type-v = q8_0", ini)
            self.assertIn("reasoning = on", ini)
            self.assertIn("reasoning-effort = high", ini)
            self.assertIn("reasoning-budget = 8192", ini)
            self.assertIn("mmproj-offload = false", ini)
            self.assertIn("load-mode = mmap", ini)
            self.assertIn("lazy-mode = on", ini)
            self.assertNotIn("sleep-idle-seconds", ini)

            cmd = spec.build_command()
            self.assertEqual(cmd[0], str(exe))
            self.assertIn("--no-models-autoload", cmd)
            self.assertIn("--models-preset", cmd)

            env = spec.build_env({"PATH": "/usr/bin", "HERMES_SECRET": "x", "STRATA_FOO": "y"})
            self.assertNotIn("HERMES_SECRET", env)
            self.assertNotIn("STRATA_FOO", env)
            self.assertEqual(env["LLAMA_MOE_CACHE_DIRECT_IO"], "1")
            self.assertTrue(env["PATH"].startswith(str(root / "cuda_dlls")))

    def test_spec_rejects_non_loopback_downgrades_and_idle_timer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe, _, model, _ = _make_fake_assets(root)
            base = dict(executable=exe, model_path=model, preset_path=root / "p.ini", state_dir=root / "s")
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, host="0.0.0.0")
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, sleep_idle_seconds=60)
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, ctx_size=8192)
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, max_tokens=512)
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, reasoning_effort="low")
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, extra_args=("--no-reasoning",))
            with self.assertRaises(LlamaCppWindowsConfigError):
                LlamaCppWindowsLaunchSpec(**base, executable_sha256="not-a-sha")

    def test_build_windows_spec_auto_direct_io_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe, _, model, mmproj = _make_fake_assets(root)
            # Small fake file on 64 GiB host -> direct_io False
            s_small = build_windows_llamacpp_spec(
                executable=exe, model_path=model, mmproj_path=mmproj, state_dir=root / "s1", host_ram_gib=64.0
            )
            self.assertFalse(s_small.direct_io_moe_cache)
            # Tiny host RAM floor (0.00000001 GiB) -> model exceeds 80% -> direct_io True
            s_tight = build_windows_llamacpp_spec(
                executable=exe, model_path=model, mmproj_path=mmproj, state_dir=root / "s2", host_ram_gib=1e-9
            )
            self.assertTrue(s_tight.direct_io_moe_cache)
            self.assertEqual(s_tight.load_mode, "mmap")
            self.assertEqual(s_tight.lazy_mode, "on")


class LlamaCppWindowsLifecycleAndHostTests(unittest.IsolatedAsyncioTestCase):
    def _build_harness(self, root: Path, *, fail_load: bool = False):
        exe, exe_sha, model, mmproj = _make_fake_assets(root)
        spec = LlamaCppWindowsLaunchSpec(
            executable=exe,
            executable_sha256=exe_sha,
            model_path=model,
            preset_path=root / "state" / "llamacpp-models.ini",
            state_dir=root / "state",
            mmproj_path=mmproj,
            direct_io_moe_cache=True,
        )
        http = _FakeRouterHttp(fail_load=fail_load)
        procs: dict[int, _FakeProc] = {}
        boxes: list[_FakeJobBox] = []
        port_state = {"free": True}
        mem_state = {"ram_gib": 36.0, "commit_gib": 48.0, "gpu_free_gib": 10.0}
        pid_counter = {"n": 40000}

        def spawn_fn(cmd, env, log_path):
            del cmd, env, log_path
            pid_counter["n"] += 1
            proc = _FakeProc(pid_counter["n"])
            procs[proc.pid] = proc
            port_state["free"] = False
            http.state = "unloaded"
            if boxes:
                boxes[-1].pids.add(proc.pid)
            return proc

        def job_box_factory():
            box = _FakeJobBox()
            orig_term = box.terminate

            def _term(code: int = 0) -> None:
                for p in list(box.pids):
                    if p in procs:
                        procs[p].terminate()
                orig_term(code)
                port_state["free"] = True

            box.terminate = _term  # type: ignore[method-assign]
            boxes.append(box)
            return box

        def retain_fn(pid: int, rec: dict):
            return _FakeRetainedHandle(procs[pid], rec)

        driver = LlamaCppWindowsDriver(
            spec,
            ready_timeout_s=5.0,
            http_client=http,
            port_free_fn=lambda port, host: port_state["free"],
            host_memory_fn=lambda: {
                "sampled_at": time.time(),
                "total_ram_gib": 64.0,
                "available_ram_gib": mem_state["ram_gib"],
                "available_commit_gib": mem_state["commit_gib"],
            },
            gpu_memory_fn=lambda: {
                "total_bytes": int(16 * 1024**3),
                "used_bytes": int((16.0 - mem_state["gpu_free_gib"]) * 1024**3),
                "free_bytes": int(mem_state["gpu_free_gib"] * 1024**3),
            },
            spawn_fn=spawn_fn,
            job_box_factory=job_box_factory,
            creation_filetime_fn=lambda pid: 133800000000000000 + pid,
            retain_handle_fn=retain_fn,
            sleep_fn=lambda s: None,
        )
        job = _FakeJob()
        adapter = LlamaCppWindowsAdapter(spec, job=job, driver=driver)
        return adapter, driver, job, http, boxes, mem_state

    async def test_cold_start_exact_owner_stop_distinct_restore_and_fail_closed_vram(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter, driver, _, http, boxes, _ = self._build_harness(Path(tmp))
            parked = await adapter.prepare_parked()
            self.assertEqual(parked["state"], "parked")
            self.assertTrue(parked["backend_port_free"])

            with self.assertRaises(LlamaCppWindowsUnsupportedOperationError):
                await adapter.shrink_vram(1400)
            with self.assertRaises(LlamaCppWindowsUnsupportedOperationError):
                await adapter.restore_vram(0)

            s1 = await adapter.start()
            self.assertTrue(s1["ready"] and s1["loaded"])
            self.assertEqual(http.load_calls, 1)
            self.assertEqual(len(boxes), 1)

            # Wrong identity must be refused
            wrong = {**s1, "owner_id": "llamacpp-win-wrong"}
            with self.assertRaisesRegex(RuntimeError, "exact owner"):
                await adapter.stop(wrong)

            proof = await adapter.stop(s1)
            self.assertTrue(proof["released"] and proof["cleanup_confirmed"] and proof["port_free"])
            self.assertEqual(http.unload_calls, 1)
            self.assertTrue(boxes[0].terminated and boxes[0].closed)

            # Second start produces distinct verified owner_id
            s2 = await adapter.start()
            self.assertNotEqual(s2["owner_id"], s1["owner_id"])
            await adapter.stop(s2)

            closed = await adapter.close_parked()
            self.assertEqual(closed["outcome"], "released_owner")
            self.assertTrue(closed["normal_release_confirmed"])

    async def test_failed_startup_raises_owner_startup_error_and_blocks_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter, _, _, _, boxes, _ = self._build_harness(Path(tmp), fail_load=True)
            await adapter.prepare_parked()
            with self.assertRaises(OwnerStartupError):
                await adapter.start()
            diag = await adapter.failed_start_status()
            self.assertIsNotNone(diag)
            self.assertTrue(diag["process_created"])
            self.assertTrue(diag["owner_exit_confirmed"])
            self.assertTrue(diag["port_free"])
            self.assertTrue(boxes[0].terminated)
            # Subsequent start must refuse after unresolved startup failure
            with self.assertRaises(OwnerStartupError):
                await adapter.start()
            closed = await adapter.close_parked()
            self.assertEqual(closed["outcome"], "failed_start_cleanup")

    async def test_load_feasibility_preview_candidate_and_waiting_capacity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, driver, _, _, _, mem_state = self._build_harness(Path(tmp))
            ctx = driver.load_plan_context()
            cap = driver.capacity()
            now_m, now_w = time.monotonic(), time.time()
            cand = load_feasibility.preview(
                ctx["config"],
                cap["raw_host"],
                cap["raw_gpu"],
                observation_started_at=now_m,
                now_monotonic=now_m,
                now_wall=now_w,
                demand_state="eligible",
                startup_unresolved=False,
                plan_startup_cache=ctx["plan_startup_cache"],
                checked_host_sample=ctx["checked_host_sample"],
                checked_gpu_sample=ctx["checked_gpu_sample"],
            )
            self.assertEqual(cand["state"], "candidate")

            # Drop RAM below overhead + headroom + 1 GiB -> waiting_capacity
            mem_state["ram_gib"] = 3.5
            cap_low = driver.capacity()
            now_m2, now_w2 = time.monotonic(), time.time()
            wait = load_feasibility.preview(
                ctx["config"],
                cap_low["raw_host"],
                cap_low["raw_gpu"],
                observation_started_at=now_m2,
                now_monotonic=now_m2,
                now_wall=now_w2,
                demand_state="eligible",
                startup_unresolved=False,
                plan_startup_cache=ctx["plan_startup_cache"],
                checked_host_sample=ctx["checked_host_sample"],
                checked_gpu_sample=ctx["checked_gpu_sample"],
            )
            self.assertEqual(wait["state"], "waiting_capacity")

    async def test_drop_in_persistent_desktop_host_wake_park_and_distinct_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            adapter, driver, job, _, _, _ = self._build_harness(root)
            adapter.max_runtime_seconds = None
            reader = _FakeDesktopReader()
            store = TaskStore(root / "tasks.sqlite3")
            ident = DemandIdentity("r-win", "win-llamacpp-task-1", "worker-1", "2026-12-11T12:00:00Z")
            cp = store.create(
                "win-llamacpp-task-1",
                "Keep original task on Windows llama.cpp",
                max_attempts=3,
                metadata={NAMESPACE: ident.metadata()},
            )
            with store.claim("win-llamacpp-task-1", expected_revision=cp.revision) as owned:
                registry = DemandRegistry((Registration(store, ident),))
                cfg = Config(
                    host="127.0.0.1",
                    port=18198,
                    backend_kind="llamacpp",
                    backend_url=f"http://127.0.0.1:{DEFAULT_WINDOWS_LLAMACPP_PORT}/v1",
                    backend_revision="llamacpp-b13171",
                )
                host = LlamaCppWindowsHost(
                    cfg,
                    root / "run",
                    ForegroundPolicy(input_hold_s=0.1, recovery_s=0.0, engage_samples=1),
                    demand=registry,
                    restore_requirements=ToolRequirements(4.0, 4.0, 2048.0),
                    adapter=adapter,
                    reader=reader,
                    job=job,
                    idle_grace_s=60.0,
                    _runner_factory=_FakeRunner,
                    _site_factory=_FakeSite,
                )
                await host.start()
                try:
                    self.assertEqual(host.controller.state, "parked")
                    # Transition durable demand -> wakes LlamaCppWindowsAdapter automatically!
                    registry.transition(
                        "r-win",
                        owned,
                        "active",
                        expected_revision=owned.checkpoint.revision,
                        updated_at_utc="2026-12-11T12:01:00Z",
                    )

                    deadline = time.monotonic() + 5.0
                    while host.controller.state != "ready" and time.monotonic() < deadline:
                        await asyncio.sleep(0.02)
                    self.assertEqual(host.controller.state, "ready")
                    owner1 = adapter._expected["owner_id"]

                    # Foreground busy -> parks llama-server cleanly!
                    reader.busy = True
                    deadline = time.monotonic() + 5.0
                    while host.controller.state != "parked" and time.monotonic() < deadline:
                        await asyncio.sleep(0.02)
                    self.assertEqual(host.controller.state, "parked")

                    # Foreground clears -> restores distinct verified owner2!
                    reader.busy = False
                    deadline = time.monotonic() + 5.0
                    while host.controller.state != "ready" and time.monotonic() < deadline:
                        await asyncio.sleep(0.02)
                    self.assertEqual(host.controller.state, "ready")
                    owner2 = adapter._expected["owner_id"]
                    self.assertNotEqual(owner2, owner1)
                    self.assertEqual(host.gateway.config.backend_kind, "llamacpp")
                finally:
                    close_rec = await host.close(timeout_s=5.0)
                    self.assertTrue(close_rec["owned_children_exited"])
                    self.assertTrue(close_rec["normal_release_confirmed"])
                    host.activity_stop.set()
                    host.watchdog_done.set()
                    if host.activity_thread:
                        await asyncio.to_thread(host.activity_thread.join, 2)


@unittest.skipUnless(sys.platform == "win32", "Live Win32 API tests run on Windows hosts")
class LiveWin32PrimitivesTests(unittest.TestCase):
    def test_live_win32_memory_filetime_and_nested_job_box_containment(self) -> None:
        host_mem = read_windows_host_memory()
        self.assertGreater(host_mem["total_ram_gib"], 1.0)
        self.assertGreaterEqual(host_mem["available_commit_gib"], 0.0)

        my_ft = query_windows_process_creation_filetime(os.getpid())
        self.assertGreater(my_ft, 0)

        box = WindowsJobBox()
        proc = None
        handle = None
        try:
            proc = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            box.assign_process(int(proc._handle))
            self.assertIn(proc.pid, box.active_pids())

            ft = query_windows_process_creation_filetime(proc.pid)
            handle = WindowsProcessHandle.open_live(proc.pid, {"pid": proc.pid, "created_filetime": ft})
            self.assertFalse(handle.exited(timeout_ms=0))

            # TerminateJobObject must cleanly kill the contained child and confirm handle exit
            box.terminate(0)
            self.assertTrue(handle.exited(timeout_ms=3000))
            proc.wait(timeout=3.0)
            self.assertEqual(box.active_pids(), set())
        finally:
            if handle is not None:
                handle.close()
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3.0)
            box.close()


if __name__ == "__main__":
    unittest.main()
