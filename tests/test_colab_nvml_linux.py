# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.nvml_linux (zero skips)."""
from __future__ import annotations

import ctypes as C
import unittest
from unittest import mock

from adaptive_inference.colab.nvml_linux import (
    NVML_ERROR_DRIVER_NOT_LOADED,
    NVML_ERROR_INSUFFICIENT_SIZE,
    NVML_ERROR_NOT_FOUND,
    NVML_ERROR_NOT_SUPPORTED,
    NVML_SUCCESS,
    NVML_VALUE_NOT_AVAILABLE,
    LinuxNvmlReader,
    NvmlError,
    NvmlUnavailableError,
)


class _FakeNvmlLib:
    def __init__(
        self,
        *,
        init_rc: int = NVML_SUCCESS,
        device_name: bytes = b"NVIDIA L4",
        total_bytes: int = 23034 * 1024 * 1024,
        used_bytes: int = 12000 * 1024 * 1024,
        gpu_util: int = 67,
        mem_util: int = 44,
        compute_procs: list[tuple[int, int]] | None = None,
        graphics_procs: list[tuple[int, int]] | None = None,
        graphics_not_supported: bool = False,
        report_needed_on_insufficient: bool = True,
    ):
        self.init_rc = init_rc
        self.shutdown_calls = 0
        self.device_name = device_name
        self.total_bytes = total_bytes
        self.used_bytes = used_bytes
        self.free_bytes = total_bytes - used_bytes
        self.gpu_util = gpu_util
        self.mem_util = mem_util
        self.compute_procs = list(compute_procs or [])
        self.graphics_procs = list(graphics_procs or [])
        self.graphics_not_supported = graphics_not_supported
        self.report_needed_on_insufficient = report_needed_on_insufficient
        self.compute_call_capacities: list[int] = []

    def nvmlInit_v2(self) -> int:
        return self.init_rc

    def nvmlShutdown(self) -> int:
        self.shutdown_calls += 1
        return NVML_SUCCESS

    def nvmlErrorString(self, code: int) -> bytes:
        names = {
            NVML_ERROR_DRIVER_NOT_LOADED: b"Driver Not Loaded",
            NVML_ERROR_INSUFFICIENT_SIZE: b"Insufficient Size",
            NVML_ERROR_NOT_FOUND: b"Not Found",
        }
        return names.get(code, b"Unknown Error")

    def nvmlDeviceGetCount_v2(self, count_ptr) -> int:
        count_ptr.contents.value = 1
        return NVML_SUCCESS

    def nvmlDeviceGetHandleByIndex_v2(self, index: int, handle_ptr) -> int:
        if index != 0:
            return NVML_ERROR_NOT_FOUND
        handle_ptr.contents.value = 0x1001
        return NVML_SUCCESS

    def nvmlDeviceGetName(self, handle, buf, length: int) -> int:
        raw = self.device_name[: max(0, length - 1)]
        C.memmove(buf, raw, len(raw))
        buf[len(raw)] = b"\x00"
        return NVML_SUCCESS

    def nvmlDeviceGetMemoryInfo(self, handle, mem_ptr) -> int:
        mem_ptr.contents.total = self.total_bytes
        mem_ptr.contents.used = self.used_bytes
        mem_ptr.contents.free = self.free_bytes
        return NVML_SUCCESS

    def nvmlDeviceGetUtilizationRates(self, handle, util_ptr) -> int:
        util_ptr.contents.gpu = self.gpu_util
        util_ptr.contents.memory = self.mem_util
        return NVML_SUCCESS

    def _fill_procs(self, procs, count_ptr, buf, *, track: bool) -> int:
        cap = int(count_ptr.contents.value)
        if track:
            self.compute_call_capacities.append(cap)
        if len(procs) > cap:
            if self.report_needed_on_insufficient:
                count_ptr.contents.value = len(procs)
            return NVML_ERROR_INSUFFICIENT_SIZE
        count_ptr.contents.value = len(procs)
        for idx, (pid, mem) in enumerate(procs):
            buf[idx].pid = pid
            buf[idx].usedGpuMemory = mem
            buf[idx].gpuInstanceId = 0xFFFFFFFF
            buf[idx].computeInstanceId = 0xFFFFFFFF
        return NVML_SUCCESS

    def nvmlDeviceGetComputeRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        return self._fill_procs(self.compute_procs, count_ptr, buf, track=True)

    def nvmlDeviceGetGraphicsRunningProcesses_v3(self, handle, count_ptr, buf) -> int:
        if self.graphics_not_supported:
            return NVML_ERROR_NOT_SUPPORTED
        return self._fill_procs(self.graphics_procs, count_ptr, buf, track=False)


class LinuxNvmlReaderTests(unittest.TestCase):
    def test_requires_linux_when_no_library_injected(self):
        with mock.patch("adaptive_inference.colab.nvml_linux.sys.platform", "win32"):
            with self.assertRaises(NvmlUnavailableError):
                LinuxNvmlReader()

    def test_init_error_surfaces_nvml_error_string(self):
        lib = _FakeNvmlLib(init_rc=NVML_ERROR_DRIVER_NOT_LOADED)
        with self.assertRaisesRegex(NvmlUnavailableError, "Driver Not Loaded"):
            LinuxNvmlReader(library=lib)

    def test_sample_returns_structured_snapshot_with_compute_and_graphics_pids(self):
        ticks = [42.5]
        lib = _FakeNvmlLib(
            device_name=b"Tesla T4",
            total_bytes=15360 * 1024 * 1024,
            used_bytes=9500 * 1024 * 1024,
            gpu_util=81,
            mem_util=52,
            compute_procs=[(1010, 8000 * 1024 * 1024), (1010, 500 * 1024 * 1024), (2020, NVML_VALUE_NOT_AVAILABLE)],
            graphics_procs=[(3030, 128 * 1024 * 1024)],
        )
        with LinuxNvmlReader(library=lib, clock=lambda: ticks[0]) as reader:
            self.assertEqual(reader.device_count(), 1)
            snaps = reader.sample_all()
            self.assertEqual(len(snaps), 1)
            snap = snaps[0]
            self.assertEqual(snap.name, "Tesla T4")
            self.assertEqual(snap.total_mib, 15360.0)
            self.assertEqual(snap.used_mib, 9500.0)
            self.assertEqual(snap.free_mib, 5860.0)
            self.assertEqual(snap.gpu_util_pct, 81)
            self.assertEqual(snap.mem_util_pct, 52)
            self.assertEqual(snap.compute_pids, (1010, 2020))
            self.assertEqual(snap.graphics_pids, (3030,))
            self.assertEqual(snap.compute_process_memory_bytes[1010], 8500 * 1024 * 1024)
            self.assertIsNone(snap.compute_process_memory_bytes[2020])
            self.assertEqual(snap.sampled_at, 42.5)
            as_dict = snap.to_dict()
            self.assertEqual(as_dict["compute_pids"], [1010, 2020])
            self.assertEqual(as_dict["graphics_pids"], [3030])

        self.assertEqual(lib.shutdown_calls, 1)
        reader.close()
        self.assertEqual(lib.shutdown_calls, 1)
        with self.assertRaises(NvmlError):
            reader.sample()

    def test_insufficient_size_retry_grows_buffer_using_reported_count_and_doubling(self):
        procs = [(1000 + i, 1024 * 1024) for i in range(25)]
        lib = _FakeNvmlLib(compute_procs=procs, report_needed_on_insufficient=True)
        with LinuxNvmlReader(library=lib, initial_process_capacity=4) as reader:
            snap = reader.sample(0)
            self.assertEqual(len(snap.compute_pids), 25)
            self.assertEqual(lib.compute_call_capacities, [4, 25])

        lib2 = _FakeNvmlLib(compute_procs=procs, report_needed_on_insufficient=False)
        with LinuxNvmlReader(library=lib2, initial_process_capacity=4) as reader2:
            snap2 = reader2.sample(0)
            self.assertEqual(len(snap2.compute_pids), 25)
            self.assertEqual(lib2.compute_call_capacities, [4, 8, 16, 32])

    def test_insufficient_size_respects_max_process_capacity_and_graphics_not_supported(self):
        procs = [(1000 + i, 1024) for i in range(40)]
        lib = _FakeNvmlLib(compute_procs=procs, graphics_not_supported=True)
        with LinuxNvmlReader(library=lib, initial_process_capacity=4, max_process_capacity=32) as reader:
            with self.assertRaises(NvmlError) as caught:
                reader.sample(0)
            self.assertEqual(caught.exception.code, NVML_ERROR_INSUFFICIENT_SIZE)

        lib_ok = _FakeNvmlLib(compute_procs=[(11, 1024)], graphics_not_supported=True)
        with LinuxNvmlReader(library=lib_ok) as reader_ok:
            snap = reader_ok.sample(0)
            self.assertEqual(snap.compute_pids, (11,))
            self.assertEqual(snap.graphics_pids, ())


if __name__ == "__main__":
    unittest.main()
