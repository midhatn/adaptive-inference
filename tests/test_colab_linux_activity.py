# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.linux_activity (zero skips)."""
from __future__ import annotations

import ctypes as C
from pathlib import Path
import tempfile
import unittest

from adaptive_inference.colab.linux_activity import (
    DEFAULT_SUPERVISOR_DAEMONS,
    ColabContentionPolicy,
    LinuxActivityReader,
    LinuxDeltas,
    is_supervisor_process,
    parse_proc_stat_cpu,
    parse_psi_file,
)
from adaptive_inference.colab.nvml_linux import (
    NVML_ERROR_NOT_FOUND,
    NVML_SUCCESS,
    LinuxNvmlReader,
)
from adaptive_inference.handoff import ForegroundPolicy

_MIB = 1024 * 1024


def _proc_stat_line(
    pid: int,
    comm: str,
    *,
    pgid: int | None = None,
    utime: int = 0,
    stime: int = 0,
    starttime: int = 1000,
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
    def __init__(self) -> None:
        self.compute_procs: list[tuple[int, int]] = []
        self.graphics_procs: list[tuple[int, int]] = []
        self.gpu_util = 0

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
        name = b"NVIDIA L4"
        C.memmove(buf, name, len(name))
        buf[len(name)] = b"\x00"
        return NVML_SUCCESS

    def nvmlDeviceGetMemoryInfo(self, handle, mem_ptr) -> int:
        mem_ptr.contents.total = 23034 * _MIB
        mem_ptr.contents.used = 8000 * _MIB
        mem_ptr.contents.free = 15034 * _MIB
        return NVML_SUCCESS

    def nvmlDeviceGetUtilizationRates(self, handle, util_ptr) -> int:
        util_ptr.contents.gpu = self.gpu_util
        util_ptr.contents.memory = 10
        return NVML_SUCCESS

    def _fill(self, procs, count_ptr, buf) -> int:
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


class LinuxDeltasAndParsersTests(unittest.TestCase):
    def test_linux_deltas_host_and_foreground_window(self):
        deltas = LinuxDeltas()
        self.assertIsNone(deltas.host((100, 200)))
        # d_idle = 50, d_total = 100 -> 0.5 busy
        self.assertAlmostEqual(deltas.host((150, 300)), 0.5, places=6)
        # Regressing counters return None
        self.assertIsNone(deltas.host((140, 290)))

        # Foreground window requires [1.0, 1.25] s span with gaps <= 0.5s
        self.assertIsNone(deltas.foreground(10.0, (500, 99), 0))
        self.assertIsNone(deltas.foreground(10.4, (500, 99), 2_000_000))
        self.assertIsNone(deltas.foreground(10.8, (500, 99), 4_000_000))
        # At 11.0s (elapsed 1.0s), 5_000_000 (0.5s CPU) -> 0.5 cores
        cores = deltas.foreground(11.0, (500, 99), 5_000_000)
        self.assertAlmostEqual(cores, 0.5, places=6)
        self.assertAlmostEqual(deltas.foreground_window_s, 1.0, places=6)

    def test_proc_stat_cpu_psi_and_supervisor_matching(self):
        idle, total = parse_proc_stat_cpu("cpu  100 10 40 800 50 0 0 0 0 0\ncpu0 50 5 20 400 25 0 0 0 0 0\n")
        self.assertEqual(idle, 850)
        self.assertEqual(total, 1000)

        psi = parse_psi_file("some avg10=12.50 avg60=3.10 avg300=1.00 total=999\nfull avg10=1.25 avg60=0.50 avg300=0.10 total=12\n")
        self.assertEqual(psi["some"]["avg10"], 12.5)
        self.assertEqual(psi["full"]["total"], 12)

        for name in DEFAULT_SUPERVISOR_DAEMONS:
            self.assertTrue(is_supervisor_process(name, []))
        self.assertTrue(is_supervisor_process("python3", ["python3", "/usr/local/bin/colab-fileshim.py"]))
        self.assertFalse(is_supervisor_process("python3", ["python3", "-m", "ipykernel_launcher", "-f", "k.json"]))


class LinuxActivityReaderTests(unittest.TestCase):
    def _setup_proc(self, root: Path) -> tuple[Path, Path]:
        proc = root / "proc"
        cg = root / "cgroup"
        (proc / "pressure").mkdir(parents=True)
        (proc / "self").mkdir(parents=True)
        (cg / "jupyter-children").mkdir(parents=True)
        (proc / "self" / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")
        (proc / "meminfo").write_text(
            f"MemTotal: {54 * 1024 * 1024} kB\nMemAvailable: {40 * 1024 * 1024} kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n",
            encoding="utf-8",
        )
        (proc / "stat").write_text("cpu  100 0 50 850 0 0 0 0 0 0\n", encoding="utf-8")
        (proc / "pressure" / "cpu").write_text("some avg10=0.50 avg60=0.20 avg300=0.10 total=10\n", encoding="utf-8")
        (proc / "pressure" / "memory").write_text("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n", encoding="utf-8")
        return proc, cg

    def _write_pid(
        self,
        proc: Path,
        pid: int,
        comm: str,
        *,
        pgid: int,
        utime: int,
        stime: int,
        starttime: int,
        cmdline: list[str],
    ) -> None:
        pdir = proc / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "stat").write_text(
            _proc_stat_line(pid, comm, pgid=pgid, utime=utime, stime=stime, starttime=starttime),
            encoding="utf-8",
        )
        (pdir / "cmdline").write_bytes(b"\x00".join(tok.encode("utf-8") for tok in cmdline) + b"\x00")
        (pdir / "cgroup").write_text("0::/jupyter-children\n", encoding="utf-8")

    def test_filters_host_owned_pgids_and_supervisors_while_detecting_external_workloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc, cg = self._setup_proc(root)
            now = [100.0]
            nvml_lib = _FakeNvmlLib()
            nvml = LinuxNvmlReader(library=nvml_lib, clock=lambda: now[0])

            host_pid, host_pgid = 100, 100
            strata_pid, strata_pgid = 200, 200
            # Owned Strata GPU compute PID must be excluded
            nvml_lib.compute_procs = [(strata_pid, 9000 * _MIB)]

            self._write_pid(proc, host_pid, "python3", pgid=host_pgid, utime=50, stime=10, starttime=10, cmdline=["python3", "-m", "colab_host"])
            self._write_pid(proc, strata_pid, "strata-q4-lite", pgid=strata_pgid, utime=500, stime=50, starttime=20, cmdline=["strata-q4-lite"])
            self._write_pid(proc, 301, "jupyter-server", pgid=301, utime=200, stime=20, starttime=30, cmdline=["jupyter-server"])
            self._write_pid(proc, 302, "python3", pgid=302, utime=200, stime=20, starttime=31, cmdline=["python3", "/usr/bin/colab-fileshim.py"])
            self._write_pid(proc, 303, "oom_monitor.sh", pgid=303, utime=10, stime=10, starttime=32, cmdline=["/bin/bash", "oom_monitor.sh"])

            reader = LinuxActivityReader(
                proc_root=proc,
                cgroup_root=cg,
                nvml_reader=nvml,
                host_pid=host_pid,
                host_pgid=host_pgid,
                owned_pgids_fn=lambda: {strata_pgid},
                clock=lambda: now[0],
                clk_tck=100,
            )
            sample0 = reader.sample()
            self.assertEqual(sample0["schema"], "adaptive.foreground-sample.v2")
            self.assertEqual(sample0["errors"], [])
            # Owned Strata and supervisor daemons excluded -> idle host identity, zero external GPU PIDs
            self.assertEqual(sample0["foreground"]["pid"], host_pid)
            self.assertEqual(sample0["gpu"]["external_compute_pids"], [])
            self.assertEqual(sample0["external_contenders"], [])

            # Compatibility check with core ForegroundPolicy
            core_policy = ForegroundPolicy(ignored_identities=[(host_pid, 10)], recovery_s=0)
            self.assertTrue(core_policy.observe(sample0, now[0]))

            # Now introduce an active sibling Jupyter kernel (CPU busy) AND an external GPU PID
            self._write_pid(
                proc,
                401,
                "python3",
                pgid=401,
                utime=10,
                stime=0,
                starttime=400,
                cmdline=["python3", "-m", "ipykernel_launcher", "-f", "conn.json"],
            )
            nvml_lib.compute_procs.append((401, 2048 * _MIB))
            for step in range(1, 6):
                now[0] += 0.25
                self._write_pid(
                    proc,
                    401,
                    "python3",
                    pgid=401,
                    utime=10 + step * 20,  # 0.2s per 0.25s = 0.8 cores
                    stime=0,
                    starttime=400,
                    cmdline=["python3", "-m", "ipykernel_launcher", "-f", "conn.json"],
                )
                sample = reader.sample()

            self.assertEqual(sample["foreground"]["pid"], 401)
            self.assertEqual(sample["foreground"]["creation_time_100ns"], 400)
            self.assertEqual(sample["gpu"]["external_compute_pids"], [401])
            self.assertAlmostEqual(sample["foreground"]["cpu_cores_used"], 0.8, places=2)
            nvml.close()

    def test_alternating_low_cpu_background_processes_do_not_trap_recovery_in_warming(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc, cg = self._setup_proc(root)
            now = [100.0]
            host_pid, host_pgid = 100, 100
            self._write_pid(proc, host_pid, "python3", pgid=host_pgid, utime=50, stime=10, starttime=10, cmdline=["python3", "-m", "colab_host"])

            # Two sub-threshold background processes (no GPU) whose utime advances slightly (~0.01-0.03 cores)
            utime_a = 100
            utime_b = 100
            self._write_pid(proc, 501, "bg-worker-a", pgid=501, utime=utime_a, stime=0, starttime=501, cmdline=["bg-a"])
            self._write_pid(proc, 502, "bg-worker-b", pgid=502, utime=utime_b, stime=0, starttime=502, cmdline=["bg-b"])

            reader = LinuxActivityReader(
                proc_root=proc,
                cgroup_root=cg,
                nvml_reader=None,
                host_pid=host_pid,
                host_pgid=host_pgid,
                clock=lambda: now[0],
                clk_tck=100,
            )
            policy = ColabContentionPolicy(
                ignored_identities=[(host_pid, 10)],
                recovery_s=5.0,
                max_age_s=1.0,
                engage_samples=2,
            )

            # Step 0.5s increments for 6.5s while alternating which idle process has higher rate (0.02 vs 0.01 cores)
            for step in range(14):
                if step % 2 == 0:
                    utime_a += 1  # 0.01s / 0.5s = 0.02 cores
                else:
                    utime_b += 1  # flips rank to 502 at 0.02 cores
                self._write_pid(proc, 501, "bg-worker-a", pgid=501, utime=utime_a, stime=0, starttime=501, cmdline=["bg-a"])
                self._write_pid(proc, 502, "bg-worker-b", pgid=502, utime=utime_b, stime=0, starttime=502, cmdline=["bg-b"])
                sample = reader.sample()
                policy.observe(sample, now[0])
                self.assertNotEqual(policy.reason, "activity_cpu_warming")
                now[0] += 0.5

            self.assertTrue(policy.allowed)
            self.assertEqual(policy.reason, "foreground_clear")

            # Preserve existing expectation: explicit unignored sample with cpu=None and idle > input_hold_s
            # still triggers activity_cpu_warming on ColabContentionPolicy.
            warming_sample = reader.sample()
            warming_sample["foreground"] = {
                "pid": 999,
                "creation_time_100ns": 999,
                "valid": True,
                "cpu_cores_used": None,
                "cpu_window_s": None,
            }
            warming_sample["session_input_idle_s"] = 120.0
            self.assertFalse(policy.observe(warming_sample, now[0]))
            self.assertEqual(policy.reason, "activity_cpu_warming")

    def test_colab_datalab_supervisors_and_single_jiffy_015s_poll_guard(self):
        self.assertTrue(
            is_supervisor_process("node", ["/tools/node/bin/node", "/datalab/web/app.js"])
        )
        self.assertTrue(
            is_supervisor_process("run.sh", ["/bin/bash", "-e", "/datalab/run.sh"])
        )
        # Custom supervisor_names without "datalab" disables the /datalab/ prefix match
        self.assertFalse(
            is_supervisor_process(
                "node",
                ["/tools/node/bin/node", "/datalab/web/app.js"],
                supervisor_names=frozenset(),
            )
        )
        # User notebook kernel must NOT be excluded blindly so active cells still take priority
        self.assertFalse(
            is_supervisor_process("python3", ["/usr/bin/python3", "-m", "colab_kernel_launcher"])
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc, cg = self._setup_proc(root)
            now = [200.0]
            host_pid, host_pgid = 100, 100
            self._write_pid(
                proc, host_pid, "python3", pgid=host_pgid, utime=10, stime=0, starttime=10,
                cmdline=["python3", "-m", "colab_host"],
            )
            self._write_pid(
                proc, 6, "node", pgid=6, utime=100, stime=0, starttime=6,
                cmdline=["/tools/node/bin/node", "/datalab/web/app.js"],
            )
            kernel_utime = 50
            self._write_pid(
                proc, 483, "python3", pgid=483, utime=kernel_utime, stime=0, starttime=483,
                cmdline=["/usr/bin/python3", "-m", "colab_kernel_launcher"],
            )
            reader = LinuxActivityReader(
                proc_root=proc,
                cgroup_root=cg,
                nvml_reader=None,
                host_pid=host_pid,
                host_pgid=host_pgid,
                clock=lambda: now[0],
                clk_tck=100,
                initial_idle_s=10.0,
            )
            reader.sample()
            # Poll at ColabHost default 0.15s interval; inject single 10 ms jiffy on idle kernel
            # every 1.2s (would be 0.0667 cores on a raw 0.15s delta, < 0.01 cores over 1.0s).
            for step in range(1, 20):
                now[0] += 0.15
                if step in (2, 11):
                    kernel_utime += 1
                self._write_pid(
                    proc, 483, "python3", pgid=483, utime=kernel_utime, stime=0, starttime=483,
                    cmdline=["/usr/bin/python3", "-m", "colab_kernel_launcher"],
                )
                sample = reader.sample()
                self.assertGreater(sample["session_input_idle_s"], 10.0)
                self.assertEqual(sample["foreground"]["pid"], host_pid)

            # A genuine multi-tick CPU burst in colab_kernel_launcher immediately resets idle
            now[0] += 0.15
            kernel_utime += 12  # 0.12s CPU inside 0.15s = 0.8 cores
            self._write_pid(
                proc, 483, "python3", pgid=483, utime=kernel_utime, stime=0, starttime=483,
                cmdline=["/usr/bin/python3", "-m", "colab_kernel_launcher"],
            )
            burst = reader.sample()
            self.assertEqual(burst["session_input_idle_s"], 0.0)
            self.assertEqual(burst["foreground"]["pid"], 483)


class ColabContentionPolicyTests(unittest.TestCase):
    def _sample(
        self,
        t: float,
        *,
        pid: int = 100,
        creation: int = 10,
        cpu: float | None = 0.0,
        idle: float = 120.0,
        ram: float = 20.0,
        commit: float = 20.0,
        psi_mem: float = 0.0,
        ext_compute: list[int] | None = None,
        ext_graphics: list[int] | None = None,
        interactive_v1: bool = False,
        errors: list[str] | None = None,
    ) -> dict:
        return {
            "schema": "adaptive.foreground-sample.v2",
            "monotonic_s": t,
            "foreground": {
                "pid": pid,
                "creation_time_100ns": creation,
                "valid": True,
                "cpu_cores_used": cpu,
                "cpu_window_s": 1.0,
            },
            "session_input_idle_s": idle,
            "host": {
                "cpu_busy_fraction": 0.1,
                "ram_available_gib": ram,
                "commit_available_gib": commit,
            },
            "psi": {
                "cpu_some_avg10": 0.0,
                "memory_some_avg10": psi_mem,
            },
            "gpu": {
                "external_compute_pids": list(ext_compute or []),
                "external_graphics_pids": list(ext_graphics or []),
            },
            "interactive_requests_active": interactive_v1,
            "errors": list(errors or []),
        }

    def test_cpu_engage_samples_gpu_psi_and_hysteresis_recovery(self):
        policy = ColabContentionPolicy(
            ignored_identities=[(100, 10)],
            engage_samples=2,
            recovery_s=5.0,
            psi_mem_threshold=10.0,
            min_available_gib=4.0,
        )
        # First clear sample starts recovery dwell; step <= max_age_s (1.0s)
        self.assertFalse(policy.observe(self._sample(1.0), 1.0))
        for t in (2.0, 3.0, 4.0, 5.0):
            self.assertFalse(policy.observe(self._sample(t), t))
        self.assertTrue(policy.observe(self._sample(6.0), 6.0))
        self.assertTrue(policy.allows_class("normal"))
        self.assertTrue(policy.allows_class("background"))

        # External CPU contention needs engage_samples=2
        self.assertFalse(policy.observe(self._sample(6.5, pid=500, creation=99, cpu=0.5), 6.5))
        self.assertFalse(policy.yield_requested)
        self.assertFalse(policy.observe(self._sample(7.0, pid=500, creation=99, cpu=0.5), 7.0))
        self.assertTrue(policy.yield_requested)
        self.assertEqual(policy.reason, "foreground_activity")

        # Recovery requires sustained 5.0s clear without sample gaps > max_age_s
        for t in (7.5, 8.5, 9.5, 10.5, 11.5):
            self.assertFalse(policy.observe(self._sample(t), t))
        self.assertTrue(policy.observe(self._sample(12.5), 12.5))
        self.assertFalse(policy.yield_requested)

        # External GPU compute PID triggers immediate yield
        self.assertFalse(policy.observe(self._sample(13.0, ext_compute=[9001]), 13.0))
        self.assertTrue(policy.yield_requested)
        self.assertEqual(policy.reason, "external_gpu_contention")

        # PSI memory pressure triggers immediate yield
        policy2 = ColabContentionPolicy(ignored_identities=[(100, 10)], psi_mem_threshold=10.0)
        self.assertFalse(policy2.observe(self._sample(1.0, psi_mem=12.5), 1.0))
        self.assertTrue(policy2.yield_requested)
        self.assertEqual(policy2.reason, "psi_memory_pressure")

    def test_interactive_v1_closes_background_without_yielding_strata(self):
        policy = ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0)
        self.assertTrue(policy.observe(self._sample(1.0), 1.0))

        # Interactive /v1 active: normal stays allowed and Strata does NOT yield,
        # while background admission closes immediately.
        self.assertTrue(policy.observe(self._sample(1.5, idle=0.0, interactive_v1=True), 1.5))
        self.assertFalse(policy.yield_requested)
        self.assertTrue(policy.allows_class("normal"))
        self.assertFalse(policy.allows_class("background"))
        self.assertEqual(policy.background_reason, "interactive_v1_active")

        # Once /v1 finishes, background reopens
        self.assertTrue(policy.observe(self._sample(2.0, interactive_v1=False), 2.0))
        self.assertTrue(policy.allows_class("background"))


    def test_interactive_v1_completion_does_not_poison_external_idle_or_park_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = Path(tmp) / "proc"
            proc_root.mkdir()
            (proc_root / "stat").write_text("cpu  100 0 50 10000 0 0 0 0 0 0\n", encoding="utf-8")
            (proc_root / "meminfo").write_text(
                "MemTotal:       16777216 kB\nMemAvailable:   12582912 kB\nSwapTotal:             0 kB\nSwapFree:              0 kB\n",
                encoding="utf-8",
            )
            host_dir = proc_root / "100"
            host_dir.mkdir()
            (host_dir / "stat").write_text(
                "100 (python3) S 1 100 100 0 -1 4194304 0 0 0 0 1 1 0 0 20 0 1 0 500 0 0\n",
                encoding="utf-8",
            )
            (host_dir / "cmdline").write_bytes(b"python3\x00colab_host\x00")

            now = [1000.0]
            interactive = [False]
            reader = LinuxActivityReader(
                proc_root=proc_root,
                host_pid=100,
                host_pgid=100,
                interactive_active_fn=lambda: interactive[0],
                clock=lambda: now[0],
                clk_tck=100,
                initial_idle_s=120.0,
            )
            policy = ColabContentionPolicy(recovery_s=0.0, input_hold_s=60.0)
            s0 = reader.sample()
            self.assertTrue(policy.observe(s0, now[0]))

            # Interactive /v1 request runs: LLM stays allowed, background closes
            now[0] += 0.5
            interactive[0] = True
            s1 = reader.sample()
            self.assertTrue(s1["interactive_requests_active"])
            self.assertEqual(s1["session_input_idle_s"], 0.0)
            self.assertTrue(policy.observe(s1, now[0]))
            self.assertFalse(policy.yield_requested)
            self.assertFalse(policy.allows_class("background"))

            # Interactive /v1 request finishes: external idle must NOT be poisoned to 0s!
            now[0] += 0.5
            interactive[0] = False
            s2 = reader.sample()
            self.assertFalse(s2["interactive_requests_active"])
            self.assertGreaterEqual(s2["session_input_idle_s"], 120.0)
            self.assertTrue(policy.observe(s2, now[0]))
            self.assertFalse(policy.yield_requested)
            self.assertEqual(policy.reason, "foreground_clear")


    def test_self_mmap_restore_psi_some_ignored_only_when_ram_abundant_and_no_external_contenders(self):
        policy = ColabContentionPolicy(
            ignored_identities=[(100, 10)],
            recovery_s=0.0,
            psi_mem_threshold=10.0,
            min_available_gib=4.0,
        )
        # During adapter restore with abundant RAM (48 GiB >= 8 GiB) and zero external contenders,
        # clean page-cache reclaim (memory_some_avg10=28.0, memory_full_avg10=0.0) must NOT kill restore.
        s_restore = self._sample(1.0, ram=48.0, commit=48.0, psi_mem=28.0)
        s_restore["psi"]["memory_full_avg10"] = 0.0
        s_restore["adapter_restoring_active"] = True
        self.assertTrue(policy.observe(s_restore, 1.0))
        self.assertFalse(policy.yield_requested)

        # True system-wide thrashing (memory_full_avg10 >= 10.0) MUST still yield even during restore.
        s_full = self._sample(1.5, ram=48.0, commit=48.0, psi_mem=28.0)
        s_full["psi"]["memory_full_avg10"] = 12.5
        s_full["adapter_restoring_active"] = True
        self.assertFalse(policy.observe(s_full, 1.5))
        self.assertTrue(policy.yield_requested)
        self.assertEqual(policy.reason, "psi_memory_pressure")

        # Low available RAM (< 2 * min_available_gib) MUST still yield on memory_some_avg10 during restore.
        policy_low = ColabContentionPolicy(
            ignored_identities=[(100, 10)],
            recovery_s=0.0,
            psi_mem_threshold=10.0,
            min_available_gib=4.0,
        )
        s_low = self._sample(1.0, ram=6.0, commit=6.0, psi_mem=14.0)
        s_low["psi"]["memory_full_avg10"] = 0.0
        s_low["adapter_restoring_active"] = True
        self.assertFalse(policy_low.observe(s_low, 1.0))
        self.assertTrue(policy_low.yield_requested)
        self.assertEqual(policy_low.reason, "psi_memory_pressure")

        # Steady state (adapter_restoring_active=False) MUST still yield on memory_some_avg10 even with abundant RAM.
        policy_steady = ColabContentionPolicy(
            ignored_identities=[(100, 10)],
            recovery_s=0.0,
            psi_mem_threshold=10.0,
            min_available_gib=4.0,
        )
        s_steady = self._sample(1.0, ram=48.0, commit=48.0, psi_mem=14.0)
        s_steady["psi"]["memory_full_avg10"] = 0.0
        s_steady["adapter_restoring_active"] = False
        self.assertFalse(policy_steady.observe(s_steady, 1.0))
        self.assertTrue(policy_steady.yield_requested)
        self.assertEqual(policy_steady.reason, "psi_memory_pressure")


if __name__ == "__main__":
    unittest.main()
