# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.linux_recipes (zero skips)."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import signal
import struct
import subprocess
import tempfile
import unittest

from adaptive_inference.colab.linux_recipes import (
    COLAB_CPP_REQUIREMENTS_T4,
    COLAB_NVENC_REQUIREMENTS_T4,
    COMFYUI_TARGET_VERSION,
    CPP_ARTIFACT_NAME,
    CPP_RECIPE_ID,
    CPP_TEST_NAME,
    MINIMAX_H3_VIDEO_SPEC,
    TURBO_IMAGE_SPEC,
    VIDEO_RECIPE_ID,
    ComfyMediaConfig,
    InsufficientHardwareCapacityError,
    LinuxCompilerSettings,
    LinuxExecutable,
    LinuxVideoSettings,
    MediaValidationTolerances,
    check_comfy_media_capacity,
    evaluate_audio_review_preflight,
    preflight_comfy_media_stage,
    prepare_linux_cpp_recipe,
    prepare_linux_video_recipe,
    run_linux_cpp_recipe,
    run_linux_video_recipe,
    validate_h3_prompt_spec,
    validate_media_output,
    verify_linux_cpp_artifacts,
    verify_linux_video_artifacts,
)
from adaptive_inference.colab.posix_process import PosixOps, parse_proc_stat
from adaptive_inference.handoff import ToolGrant, ToolRequirements
from adaptive_inference.task_spec import BUDGET, COMPILER_SCHEMA, SCHEMA, VIDEO_MEDIA, VIDEO_SCHEMA, TaskSpec


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_dummy_exe(root: Path, name: str) -> LinuxExecutable:
    p = root / name
    p.write_bytes(f"#!/bin/sh\n# {name}\n".encode("utf-8"))
    return LinuxExecutable(path=p, sha256=_sha256_bytes(p.read_bytes()))


def _stat_line(pid: int, comm: str, pgid: int, starttime: int = 1000) -> str:
    trailing = [
        "S", "1", str(pgid), str(pgid), "0", "-1", "4194304",
        "10", "0", "0", "0", "1", "1", "0",
        "0", "20", "0", "1", "0", str(starttime),
        "100000", "512",
    ]
    return f"{pid} ({comm}) " + " ".join(trailing) + "\n"


class _FakeController:
    def __init__(self, *, clock_fn) -> None:
        self._clock = clock_fn
        self.acquired: list[ToolGrant] = []
        self.completed: list[tuple[str, bool]] = []

    async def acquire_tool(self, requirements: ToolRequirements, *, timeout_s: float = 120.0) -> ToolGrant:
        grant = ToolGrant(
            token=f"grant-{len(self.acquired) + 1}",
            requirements=requirements,
            deadline=self._clock() + timeout_s,
            granted=True,
        )
        self.acquired.append(grant)
        return grant

    def complete_tool(self, grant: ToolGrant, *, owned_processes_exited: bool) -> None:
        self.completed.append((grant.token, owned_processes_exited))


class _FakeChild:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("tool", timeout or 0)
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def _make_cpp_task_spec() -> TaskSpec:
    return TaskSpec(
        {
            "schema": COMPILER_SCHEMA,
            "prompt": "Print exactly 23 units to stdout.",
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


def _make_video_task_spec() -> TaskSpec:
    return TaskSpec(
        {
            "schema": VIDEO_SCHEMA,
            "prompt": "Generate the fixed 90-frame H.264 NVENC test clip.",
            "inputs": [],
            "outputs": [],
            "budget": dict(BUDGET),
            "validation": {"validator": None},
            "video": {
                "recipe_id": VIDEO_RECIPE_ID,
                "max_runs": 2,
            },
        }
    )


class LinuxCppAndVideoRecipesTests(unittest.IsolatedAsyncioTestCase):
    async def test_linux_cpp_recipe_unix_makefiles_gpp_execution_and_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tools_dir = root / "bin"
            tools_dir.mkdir()
            cmake = _make_dummy_exe(tools_dir, "cmake")
            ctest = _make_dummy_exe(tools_dir, "ctest")
            gxx = _make_dummy_exe(tools_dir, "g++")

            settings = LinuxCompilerSettings(
                cmake=cmake,
                ctest=ctest,
                compiler=gxx,
                parallel_jobs=2,
                job_memory_mib=1024,
                requirements=COLAB_CPP_REQUIREMENTS_T4,
            )
            # Colab requirements must not carry Windows 12 GiB commit floor
            self.assertLess(settings.requirements.commit_gib, 4.0)

            spec = _make_cpp_task_spec()
            op_id = "a" * 32
            args = {"recipe_id": CPP_RECIPE_ID, "source": '#include <iostream>\nint main(){std::cout<<"23 units";}\n'}
            ops_root = root / "ops"
            ops_root.mkdir()

            recipe = prepare_linux_cpp_recipe(settings, spec=spec, args=args, operation_id=op_id, root=ops_root)
            cmds = dict(recipe.commands())
            self.assertIn("-G", cmds["configure"])
            self.assertIn("Unix Makefiles", cmds["configure"])
            self.assertNotIn("Ninja", cmds["configure"])
            self.assertEqual(recipe.artifact, CPP_ARTIFACT_NAME)
            self.assertFalse(recipe.artifact.endswith(".exe"))

            clock = [100.0]
            stats = {}
            pgids: dict[int, set[int]] = {}
            spawned_cmds: list[list[str]] = []
            rlimit_seen: list[int] = []

            def popen(cmd, **kwargs):
                spawned_cmds.append(list(cmd))
                pid = 3000 + len(spawned_cmds)
                proc = _FakeChild(pid)
                stats[pid] = parse_proc_stat(_stat_line(pid, "tool", pgid=pid, starttime=9000 + pid))
                pgids[pid] = set()
                # Simulate stage side effects
                if cmd[0] == str(cmake.path) and "--build" in cmd:
                    build_dir = recipe.build
                    build_dir.mkdir(parents=True, exist_ok=True)
                    (build_dir / "program").write_bytes(b"\x7fELFprogram")
                elif cmd[0] == str(ctest.path):
                    build_dir = recipe.build
                    (build_dir / "program.stdout").write_bytes(b"23 units")
                    (build_dir / "program.exit").write_bytes(b"0")
                    (recipe.run / "tests.xml").write_text(
                        f'<testsuite tests="1"><testcase name="{CPP_TEST_NAME}"/></testsuite>',
                        encoding="utf-8",
                    )
                if "preexec_fn" in kwargs:
                    rlimit_seen.append(recipe.job_memory_mib or 0)
                proc.returncode = 0
                return proc

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 500 + pid,
                poll_pidfd=lambda fd, t: True,
                close_fd=lambda fd: None,
                killpg=lambda pgid, sig: None,
                getpgid=lambda pid: stats[pid].pgid,
                read_stat=lambda pid: stats[pid],
                list_pgid_pids=lambda pgid: set(pgids.get(pgid, ())),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda o, a: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )
            controller = _FakeController(clock_fn=lambda: clock[0])

            async def _asleep(dt: float) -> None:
                clock[0] += dt
                await asyncio.sleep(0)

            receipt = await run_linux_cpp_recipe(
                controller,
                recipe,
                task_deadline=clock[0] + 60.0,
                posix_ops=ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
            )
            self.assertEqual(receipt["status"], "passed")
            self.assertTrue(receipt["passed"])
            self.assertTrue(receipt["owned_processes_exited"])
            self.assertEqual(len(rlimit_seen), 3)
            self.assertEqual(controller.completed, [("grant-1", True)])

            # Verify TaskSpec oracle accepts the exact Linux receipt
            verified = verify_linux_cpp_artifacts(
                ops_root, spec=spec, args=args, operation_id=op_id, result=receipt
            )
            self.assertEqual(verified["stdout_sha256"], _sha256_bytes(b"23 units"))
            ts_completion = spec.compiler_completion(
                [
                    {
                        "operation_id": op_id,
                        "tool_call_id": "call-1",
                        "spec_sha256": spec.sha256,
                        "recipe_id": CPP_RECIPE_ID,
                        "source_sha256": verified["source_sha256"],
                        "status": "passed",
                        "owned_processes_exited": True,
                        "stdout_sha256": receipt["stdout_sha256"],
                        "artifact_sha256": receipt["artifact_sha256"],
                        "test_report_sha256": receipt["test_report_sha256"],
                    }
                ]
            )
            self.assertTrue(ts_completion["qualified"])

    async def test_linux_nvenc_video_recipe_execution_and_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tools_dir = root / "bin"
            tools_dir.mkdir()
            ffmpeg = _make_dummy_exe(tools_dir, "ffmpeg")
            ffprobe = _make_dummy_exe(tools_dir, "ffprobe")

            settings = LinuxVideoSettings(
                ffmpeg=ffmpeg,
                ffprobe=ffprobe,
                requirements=COLAB_NVENC_REQUIREMENTS_T4,
            )
            self.assertEqual(settings.requirements.vram_mib, 1024.0)
            spec = _make_video_task_spec()
            op_id = "b" * 32
            ops_root = root / "ops"
            ops_root.mkdir()
            recipe = prepare_linux_video_recipe(
                settings,
                spec=spec,
                args={"recipe_id": VIDEO_RECIPE_ID},
                operation_id=op_id,
                root=ops_root,
            )
            cmds = dict(recipe.commands())
            self.assertIn("h264_nvenc", cmds["encode"])
            self.assertEqual(cmds["probe"][0], str(ffprobe.path))

            clock = [200.0]
            stats = {}
            pgids: dict[int, set[int]] = {}

            def popen(cmd, **kwargs):
                pid = 4000 + len(stats)
                proc = _FakeChild(pid)
                stats[pid] = parse_proc_stat(_stat_line(pid, "ffmpeg", pgid=pid, starttime=4000 + pid))
                pgids[pid] = set()
                stdout_stream = kwargs.get("stdout")
                if cmd[0] == str(ffmpeg.path) and "h264_nvenc" in cmd:
                    (recipe.run / recipe.artifact).write_bytes(b"mp4-h264-nvenc-90frames")
                elif cmd[0] == str(ffprobe.path):
                    payload = json.dumps(
                        {"streams": [{"codec_name": "h264", "width": 1280, "height": 720, "nb_read_frames": "90"}]}
                    ).encode("utf-8")
                    stdout_stream.write(payload)
                    stdout_stream.flush()
                proc.returncode = 0
                return proc

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 600 + pid,
                poll_pidfd=lambda fd, t: True,
                close_fd=lambda fd: None,
                killpg=lambda pgid, sig: None,
                getpgid=lambda pid: stats[pid].pgid,
                read_stat=lambda pid: stats[pid],
                list_pgid_pids=lambda pgid: set(pgids.get(pgid, ())),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda o, a: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )
            controller = _FakeController(clock_fn=lambda: clock[0])

            async def _asleep(dt: float) -> None:
                clock[0] += dt
                await asyncio.sleep(0)

            receipt = await run_linux_video_recipe(
                controller,
                recipe,
                task_deadline=clock[0] + 60.0,
                posix_ops=ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
            )
            self.assertEqual(receipt["status"], "passed")
            self.assertTrue(receipt["passed"])
            self.assertEqual(receipt["media"], VIDEO_MEDIA)
            verify_linux_video_artifacts(
                ops_root,
                spec=spec,
                args={"recipe_id": VIDEO_RECIPE_ID},
                operation_id=op_id,
                result=receipt,
            )
            ts_vid = spec.video_completion(
                [
                    {
                        "operation_id": op_id,
                        "tool_call_id": "vcall-1",
                        "spec_sha256": spec.sha256,
                        "recipe_id": VIDEO_RECIPE_ID,
                        "status": "passed",
                        "owned_processes_exited": True,
                        "artifact_sha256": receipt["artifact_sha256"],
                        "probe_sha256": receipt["probe_sha256"],
                        "media": receipt["media"],
                    }
                ]
            )
            self.assertTrue(ts_vid["qualified"])

    async def test_active_tool_pgid_interruption_and_retry_within_original_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tools_dir = root / "bin"
            tools_dir.mkdir()
            ffmpeg = _make_dummy_exe(tools_dir, "ffmpeg")
            ffprobe = _make_dummy_exe(tools_dir, "ffprobe")
            settings = LinuxVideoSettings(ffmpeg=ffmpeg, ffprobe=ffprobe)
            spec = _make_video_task_spec()
            ops_root = root / "ops"
            ops_root.mkdir()

            clock = [500.0]
            original_deadline = clock[0] + 90.0
            stats = {}
            pgids: dict[int, set[int]] = {}
            procs: dict[int, _FakeChild] = {}
            signals_sent: list[tuple[int, int]] = []
            unrelated_pgid = 99999
            stats[unrelated_pgid] = parse_proc_stat(_stat_line(unrelated_pgid, "user-app", pgid=unrelated_pgid, starttime=1))
            pgids[unrelated_pgid] = {unrelated_pgid}

            poll_counter = [0]
            controller = _FakeController(clock_fn=lambda: clock[0])

            def popen(cmd, **kwargs):
                pid = 6100 + len(procs)
                proc = _FakeChild(pid)
                procs[pid] = proc
                stats[pid] = parse_proc_stat(_stat_line(pid, "ffmpeg", pgid=pid, starttime=1000 + pid))
                if len(procs) == 1:
                    # First attempt stays running until grant.interruption fires!
                    pgids[pid] = {pid, pid + 1}
                    stats[pid + 1] = parse_proc_stat(_stat_line(pid + 1, "nvenc-child", pgid=pid, starttime=1001 + pid))
                else:
                    # Retry succeeds immediately
                    pgids[pid] = set()
                    stdout_stream = kwargs.get("stdout")
                    if cmd[0] == str(ffmpeg.path) and "h264_nvenc" in cmd:
                        (recipe_retry.run / recipe_retry.artifact).write_bytes(b"mp4-retry-ok")
                    elif cmd[0] == str(ffprobe.path):
                        stdout_stream.write(
                            json.dumps({"streams": [{"codec_name": "h264", "width": 1280, "height": 720, "nb_read_frames": "90"}]}).encode("utf-8")
                        )
                        stdout_stream.flush()
                    proc.returncode = 0
                return proc

            def killpg(pgid: int, sig: int) -> None:
                signals_sent.append((pgid, sig))
                # First SIGTERM ignored by descendant; SIGKILL clears entire PGID
                if sig == getattr(signal, "SIGKILL", 9):
                    if pgid in procs:
                        procs[pgid].returncode = -9
                    for m in list(pgids.get(pgid, ())):
                        stats.pop(m, None)
                    pgids[pgid].clear()

            def poll_pidfd(fd: int, t: float) -> bool:
                poll_counter[0] += 1
                clock[0] += 0.05
                # Fire interruption mid-execution on the 2nd poll of attempt 1
                if poll_counter[0] == 2 and controller.acquired:
                    controller.acquired[0].interruption.set()
                return any(p.returncode is not None for p in procs.values())

            def read_stat(pid: int):
                if pid not in stats:
                    raise FileNotFoundError(pid)
                return stats[pid]

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 700 + pid,
                poll_pidfd=poll_pidfd,
                close_fd=lambda fd: None,
                killpg=killpg,
                getpgid=lambda pid: stats[pid].pgid,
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

            op1 = "1" * 32
            recipe1 = prepare_linux_video_recipe(
                settings, spec=spec, args={"recipe_id": VIDEO_RECIPE_ID}, operation_id=op1, root=ops_root
            )
            receipt1 = await run_linux_video_recipe(
                controller,
                recipe1,
                task_deadline=original_deadline,
                posix_ops=ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
                interrupt_grace_s=0.1,
            )
            self.assertEqual(receipt1["status"], "interrupted")
            self.assertFalse(receipt1["passed"])
            self.assertTrue(receipt1["owned_processes_exited"])
            self.assertEqual(receipt1["interrupted_pgids"], [6100])
            # Only tool PGID 6100 was signalled, never unrelated PGID 99999
            self.assertTrue(all(pgid == 6100 for pgid, _sig in signals_sent))
            self.assertIn((6100, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertIn((6100, getattr(signal, "SIGKILL", 9)), signals_sent)
            self.assertTrue(pgids[unrelated_pgid] == {unrelated_pgid})
            self.assertTrue(receipt1["durable_feedback"]["retry_allowed"])
            self.assertEqual(receipt1["durable_feedback"]["task_deadline"], original_deadline)

            # Retry in new operation directory using SAME original_deadline
            op2 = "2" * 32
            recipe_retry = prepare_linux_video_recipe(
                settings, spec=spec, args={"recipe_id": VIDEO_RECIPE_ID}, operation_id=op2, root=ops_root
            )
            receipt2 = await run_linux_video_recipe(
                controller,
                recipe_retry,
                task_deadline=original_deadline,
                posix_ops=ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
            )
            self.assertEqual(receipt2["status"], "passed")
            self.assertTrue(receipt2["passed"])
            self.assertEqual(receipt2["task_deadline"], original_deadline)

            # TaskSpec accepts [interrupted, passed] history without duplicate passed effects
            ts_res = spec.video_completion(
                [
                    {
                        "operation_id": op1,
                        "tool_call_id": "vcall-1",
                        "spec_sha256": spec.sha256,
                        "recipe_id": VIDEO_RECIPE_ID,
                        "status": "interrupted",
                        "owned_processes_exited": True,
                    },
                    {
                        "operation_id": op2,
                        "tool_call_id": "vcall-2",
                        "spec_sha256": spec.sha256,
                        "recipe_id": VIDEO_RECIPE_ID,
                        "status": "passed",
                        "owned_processes_exited": True,
                        "artifact_sha256": receipt2["artifact_sha256"],
                        "probe_sha256": receipt2["probe_sha256"],
                        "media": receipt2["media"],
                    },
                ]
            )
            self.assertTrue(ts_res["qualified"])
            self.assertEqual(ts_res["attempts"], 2)

    async def test_cpp_recipe_registers_and_unregisters_active_tool_pgids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ops_root = root / "ops"
            ops_root.mkdir()
            cmake = _make_dummy_exe(root, "cmake")
            ctest = _make_dummy_exe(root, "ctest")
            cxx = _make_dummy_exe(root, "g++")
            settings = LinuxCompilerSettings(cmake=cmake, ctest=ctest, compiler=cxx, parallel_jobs=2)
            spec = _make_cpp_task_spec()
            op_id = "c" * 32
            args = {"recipe_id": CPP_RECIPE_ID, "source": '#include <iostream>\nint main(){std::cout<<"23 units";}\n'}
            recipe = prepare_linux_cpp_recipe(settings, spec=spec, args=args, operation_id=op_id, root=ops_root)

            clock = [100.0]
            stats = {}
            pgids: dict[int, set[int]] = {}
            seen_registered: list[tuple[str, int]] = []
            seen_unregistered: list[tuple[str, int | None]] = []
            active_during_stage: list[set[int]] = []

            class _TrackingController(_FakeController):
                def __init__(self, clock_fn):
                    super().__init__(clock_fn=clock_fn)
                    self._active: set[int] = set()

                def register_active_tool_pgid(self, token: str, pgid: int) -> None:
                    seen_registered.append((token, pgid))
                    self._active.add(pgid)

                def unregister_active_tool_pgid(self, token: str, pgid: int | None = None) -> None:
                    seen_unregistered.append((token, pgid))
                    if pgid is None:
                        self._active.clear()
                    else:
                        self._active.discard(pgid)

            controller = _TrackingController(clock_fn=lambda: clock[0])
            spawned = [0]

            def popen(cmd, **kwargs):
                spawned[0] += 1
                pid = 4100 + spawned[0]
                proc = _FakeChild(pid)
                stats[pid] = parse_proc_stat(_stat_line(pid, "tool", pgid=pid, starttime=9000 + pid))
                pgids[pid] = {pid}
                if cmd[0] == str(cmake.path) and "--build" in cmd:
                    recipe.build.mkdir(parents=True, exist_ok=True)
                    (recipe.build / "program").write_bytes(b"\x7fELFprogram")
                elif cmd[0] == str(ctest.path):
                    (recipe.build / "program.stdout").write_bytes(b"23 units")
                    (recipe.build / "program.exit").write_bytes(b"0")
                    (recipe.run / "tests.xml").write_text(
                        f'<testsuite tests="1"><testcase name="{CPP_TEST_NAME}"/></testsuite>',
                        encoding="utf-8",
                    )
                orig_poll = proc.poll
                ticks = [0]

                def staged_poll():
                    ticks[0] += 1
                    if ticks[0] == 1:
                        active_during_stage.append(set(controller._active))
                        return None
                    pgids[pid].clear()
                    proc.returncode = 0
                    return orig_poll()

                proc.poll = staged_poll  # type: ignore[method-assign]
                return proc

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: 500 + pid,
                poll_pidfd=lambda fd, t: True,
                close_fd=lambda fd: None,
                killpg=lambda pgid, sig: None,
                getpgid=lambda pid: stats[pid].pgid,
                read_stat=lambda pid: stats[pid],
                list_pgid_pids=lambda pgid: set(pgids.get(pgid, ())),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda o, a: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )

            async def _asleep(dt: float) -> None:
                clock[0] += dt
                await asyncio.sleep(0)

            receipt = await run_linux_cpp_recipe(
                controller,
                recipe,
                task_deadline=clock[0] + 60.0,
                posix_ops=ops,
                clock=lambda: clock[0],
                async_sleep=_asleep,
            )
            self.assertEqual(receipt["status"], "passed")
            self.assertEqual(seen_registered, [("grant-1", 4101), ("grant-1", 4102), ("grant-1", 4103)])
            self.assertEqual(active_during_stage, [{4101}, {4102}, {4103}])
            self.assertEqual(seen_unregistered, [("grant-1", 4101), ("grant-1", 4102), ("grant-1", 4103)])
            self.assertEqual(controller._active, set())


class ComfyCapacityAndAutonomousMediaValidationTests(unittest.TestCase):
    def test_t4_capacity_refusal_never_downgrades_quant_or_specs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            py_exe = _make_dummy_exe(root, "python3")
            cfg = ComfyMediaConfig(
                comfy_root=root / "ComfyUI",
                python_exe=py_exe,
                output_dir=root / "out",
                comfy_version=COMFYUI_TARGET_VERSION,
            )
            # T4 reality: 11.5 GiB free RAM, 0 swap, 14.9 GiB VRAM, 152 GiB disk
            with self.assertRaises(InsufficientHardwareCapacityError) as ctx:
                preflight_comfy_media_stage(
                    cfg,
                    stage="video",
                    available_ram_gib=11.5,
                    available_commit_gib=11.5,
                    available_vram_mib=14913.0,
                    available_disk_gib=152.0,
                    bundle_bytes=22 * 1024**3,
                    strata_parked_verified=True,
                )
            report = ctx.exception.deficit_report
            self.assertFalse(report["fits"])
            self.assertEqual(report["waiting_reason"], "insufficient_resources")
            self.assertEqual(report["error_code"], "insufficient_hardware_capacity")
            self.assertFalse(report["quant_downgrade_permitted"])
            self.assertEqual(report["model"], MINIMAX_H3_VIDEO_SPEC)
            self.assertIn("ram_gib", report["capacity_deficit"]["deficit"])
            self.assertIn("vram_mib", report["capacity_deficit"]["deficit"])

            # Verify image stage also refuses cleanly on T4 without downgrading Turbo Q8_0
            img_check = check_comfy_media_capacity(
                stage="image",
                available_ram_gib=11.5,
                available_commit_gib=11.5,
                available_vram_mib=14913.0,
                available_disk_gib=152.0,
                bundle_bytes=16 * 1024**3,
            )
            self.assertFalse(img_check["fits"])
            self.assertFalse(img_check["quant_downgrade_permitted"])
            self.assertEqual(img_check["model"], TURBO_IMAGE_SPEC)

            # Verify L4 passes with explicit revalidated Linux envelope
            l4_ok = preflight_comfy_media_stage(
                cfg,
                stage="video",
                available_ram_gib=52.2,
                available_commit_gib=52.2,
                available_vram_mib=22564.0,
                available_disk_gib=154.0,
                bundle_bytes=25 * 1024**3,
                strata_parked_verified=True,
                revalidated_ram_floor_gib=40.0,
            )
            self.assertTrue(l4_ok["fits"])
            self.assertEqual(l4_ok["envelope_mode"], "revalidated_linux")

    def test_h3_prompt_spec_validation(self):
        valid = {
            "subject_definitions": "Red car #1 and blue car #2",
            "summary": "[reference generation] Tracking shot of red and blue racing cars on circuit.",
            "retention_analysis": "Maintain car colors and decals",
            "detailed_description": "Daylight asphalt track with coherent motion and tire shadows.",
            "overall_soundscape": "High-revving engine and tire squeal",
            "non_diegetic_music": "None",
        }
        self.assertEqual(validate_h3_prompt_spec(valid)["summary"], valid["summary"])
        bad = dict(valid, summary="Missing required prefix")
        with self.assertRaises(ValueError):
            validate_h3_prompt_spec(bad)

    def test_validate_media_output_passes_good_and_fails_both_faulty_fixtures(self):
        tol = MediaValidationTolerances()
        base_streams = [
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
        ]

        # 1) Valid coherent fixture: video motion onset at 0.125s, audio onset at 0.15s
        good_telemetry = {
            "streams": base_streams,
            "decode_errors": [],
            "audio_overall_rms_dbfs": -22.0,
            "audio_peak_dbfs": -3.0,
            "video_motion_windows": [(i / 24.0, 0.002 if i < 3 else 0.045) for i in range(1, 141)],
            "audio_windows_dbfs": [(i * 0.1, -70.0 if i < 1 else -20.0) for i in range(58)],
        }
        good_res = validate_media_output("good.mp4", tolerances=tol, telemetry=good_telemetry)
        self.assertTrue(good_res["passed"], good_res)
        self.assertEqual(good_res["errors"], [])

        # 2) Faulty fixture A: Timestamp offset (audio start_time=0.45s != video 0.0s)
        ts_offset_streams = [
            dict(base_streams[0]),
            {**base_streams[1], "start_time": "0.450000"},
        ]
        ts_offset_telemetry = {**good_telemetry, "streams": ts_offset_streams}
        ts_res = validate_media_output("ts_offset.mp4", tolerances=tol, telemetry=ts_offset_telemetry)
        self.assertFalse(ts_res["passed"])
        self.assertTrue(any("timestamp_offset_exceeded" in e for e in ts_res["errors"]), ts_res["errors"])

        # 3) Faulty fixture B: Content-delayed audio with VALID matching container timestamps!
        # Both streams start at 0.000000 and have duration 5.875000, overall RMS is -25 dBFS,
        # BUT audio is silent (-80 dBFS) for first 1.6s while video motion starts at 0.125s.
        content_delayed_telemetry = {
            "streams": base_streams,  # exact valid timestamps!
            "decode_errors": [],
            "audio_overall_rms_dbfs": -25.0,
            "audio_peak_dbfs": -3.5,
            "video_motion_windows": [(i / 24.0, 0.002 if i < 3 else 0.05) for i in range(1, 141)],
            "audio_windows_dbfs": [(i * 0.1, -80.0 if i < 16 else -18.0) for i in range(58)],
        }
        delayed_res = validate_media_output("content_delayed.mp4", tolerances=tol, telemetry=content_delayed_telemetry)
        self.assertFalse(delayed_res["passed"])
        self.assertTrue(any("content_av_onset_mismatch" in e for e in delayed_res["errors"]), delayed_res["errors"])

    def test_validate_media_output_subprocess_pipeline_catches_content_delayed_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "clip.mp4"
            media.write_bytes(b"mp4-placeholder")

            # Build raw 16kHz mono s16le PCM: 1.5s silence followed by 4.375s engine tone
            sr = 16000
            silence = b"\x00\x00" * int(1.5 * sr)
            tone_sample = struct.pack("<h", 8000)
            tone = tone_sample * int(4.375 * sr)
            pcm_bytes = silence + tone

            # Build raw 160x90 gray frames with immediate car motion at frame 2
            frame_sz = 160 * 90
            frames = bytearray()
            for i in range(141):
                val = 20 if i < 2 else (20 + (i % 5) * 20)
                frames.extend(bytes([val]) * frame_sz)

            probe_json = json.dumps(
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

            def fake_runner(cmd, **kwargs):
                if "ffprobe" in cmd[0]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=probe_json, stderr=b"")
                if "s16le" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=pcm_bytes, stderr=b"")
                if "rawvideo" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=bytes(frames), stderr=b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            res = validate_media_output(media, subprocess_runner=fake_runner)
            self.assertFalse(res["passed"])
            self.assertTrue(any("content_av_onset_mismatch" in e for e in res["errors"]), res["errors"])

    def test_audio_review_preflight_incomplete_vs_complete_contract(self):
        # Unavailable listening check -> must stay explicitly incomplete (never fabricated)
        inc = evaluate_audio_review_preflight(
            method="audio_listening_model",
            available=False,
            executed=False,
            technical_checks_passed=True,
        )
        self.assertEqual(inc["technical_audio_checks"], "complete")
        self.assertEqual(inc["semantic_audio_acceptance"], "incomplete")
        self.assertIsNone(inc["semantic_audio_passed"])
        self.assertTrue(inc["vision_cannot_substitute_for_audio"])

        # Supported method available & executed with explicit verdict -> complete
        comp = evaluate_audio_review_preflight(
            method="human_audio_review",
            available=True,
            executed=True,
            technical_checks_passed=True,
            listening_verdict="pass",
        )
        self.assertEqual(comp["semantic_audio_acceptance"], "complete")
        self.assertTrue(comp["semantic_audio_passed"])


    def test_linux_executable_from_path_hashes_and_rejects_relative(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "tool.sh"
            exe.write_bytes(b"#!/bin/sh\necho ok\n")
            pinned = LinuxExecutable.from_path(exe)
            self.assertEqual(pinned.path, exe)
            self.assertEqual(pinned.verify(), exe.resolve())
            with self.assertRaises(ValueError):
                LinuxExecutable.from_path(Path("relative/tool.sh"))


if __name__ == "__main__":
    unittest.main()
