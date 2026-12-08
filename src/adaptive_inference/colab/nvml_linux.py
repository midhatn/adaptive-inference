# SPDX-License-Identifier: Apache-2.0
"""Linux NVML telemetry reader via ctypes against libnvidia-ml.so.1.

NVIDIA Management Library (NVML) C API references (no external code copied):
- Initialization & device queries:
  https://docs.nvidia.com/deploy/nvml-api/group__nvmlInitializationAndCleanup.html
  https://docs.nvidia.com/deploy/nvml-api/group__nvmlDeviceQueries.html
- Process queries (`nvmlDeviceGetComputeRunningProcesses_v3`,
  `nvmlDeviceGetGraphicsRunningProcesses_v3`, `nvmlProcessInfo_t`):
  https://docs.nvidia.com/deploy/nvml-api/structnvmlProcessInfo__t.html

Supports dependency injection (`library=...`) so unit tests run cleanly on
Windows, macOS, and CPU-only Linux CI without requiring an NVIDIA GPU.
"""
from __future__ import annotations

import ctypes as C
from dataclasses import dataclass
import sys
import time
from typing import Any, Callable

NVML_SUCCESS = 0
NVML_ERROR_UNINITIALIZED = 1
NVML_ERROR_INVALID_ARGUMENT = 2
NVML_ERROR_NOT_SUPPORTED = 3
NVML_ERROR_NO_PERMISSION = 4
NVML_ERROR_ALREADY_INITIALIZED = 5
NVML_ERROR_NOT_FOUND = 6
NVML_ERROR_INSUFFICIENT_SIZE = 7
NVML_ERROR_DRIVER_NOT_LOADED = 9
NVML_VALUE_NOT_AVAILABLE = 0xFFFFFFFFFFFFFFFF
NVML_DEVICE_NAME_BUFFER_SIZE = 96

_MIB = 1024 * 1024


class NvmlError(RuntimeError):
    """Error returned by libnvidia-ml.so.1."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class NvmlUnavailableError(NvmlError):
    """Raised when NVML cannot be loaded or initialized on this host."""


class NvmlMemory(C.Structure):
    """C layout matching nvmlMemory_t."""

    _fields_ = [
        ("total", C.c_ulonglong),
        ("free", C.c_ulonglong),
        ("used", C.c_ulonglong),
    ]


class NvmlUtilization(C.Structure):
    """C layout matching nvmlUtilization_t."""

    _fields_ = [
        ("gpu", C.c_uint),
        ("memory", C.c_uint),
    ]


class NvmlProcessInfo(C.Structure):
    """C layout matching nvmlProcessInfo_t (v2/v3 process queries)."""

    _fields_ = [
        ("pid", C.c_uint),
        ("usedGpuMemory", C.c_ulonglong),
        ("gpuInstanceId", C.c_uint),
        ("computeInstanceId", C.c_uint),
    ]


@dataclass(frozen=True, slots=True)
class NvmlDeviceSnapshot:
    """Structured GPU VRAM, utilization, and running-PID snapshot."""

    device_index: int
    name: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    total_mib: float
    used_mib: float
    free_mib: float
    gpu_util_pct: int
    mem_util_pct: int
    compute_pids: tuple[int, ...]
    graphics_pids: tuple[int, ...]
    compute_process_memory_bytes: dict[int, int | None]
    graphics_process_memory_bytes: dict[int, int | None]
    sampled_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_index": self.device_index,
            "name": self.name,
            "total_bytes": self.total_bytes,
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "total_mib": self.total_mib,
            "used_mib": self.used_mib,
            "free_mib": self.free_mib,
            "gpu_util_pct": self.gpu_util_pct,
            "mem_util_pct": self.mem_util_pct,
            "compute_pids": list(self.compute_pids),
            "graphics_pids": list(self.graphics_pids),
            "compute_process_memory_bytes": dict(self.compute_process_memory_bytes),
            "graphics_process_memory_bytes": dict(self.graphics_process_memory_bytes),
            "sampled_at": self.sampled_at,
        }


def _configure_c_prototypes(lib: Any) -> None:
    """Set ctypes argtypes/restype when `lib` exposes real CFFI/ctypes symbols."""
    handle_p = C.c_void_p

    def _bind(name: str, argtypes: list[Any], restype: Any) -> None:
        fn = getattr(lib, name, None)
        if fn is None:
            return
        # Only mutate argtypes/restype on ctypes function objects (real CDLL).
        if isinstance(fn, C._CFuncPtr):
            fn.argtypes = argtypes
            fn.restype = restype

    _bind("nvmlInit_v2", [], C.c_int)
    _bind("nvmlShutdown", [], C.c_int)
    _bind("nvmlErrorString", [C.c_int], C.c_char_p)
    _bind("nvmlDeviceGetCount_v2", [C.POINTER(C.c_uint)], C.c_int)
    _bind("nvmlDeviceGetHandleByIndex_v2", [C.c_uint, C.POINTER(handle_p)], C.c_int)
    _bind("nvmlDeviceGetName", [handle_p, C.c_char_p, C.c_uint], C.c_int)
    _bind("nvmlDeviceGetMemoryInfo", [handle_p, C.POINTER(NvmlMemory)], C.c_int)
    _bind("nvmlDeviceGetUtilizationRates", [handle_p, C.POINTER(NvmlUtilization)], C.c_int)
    _bind(
        "nvmlDeviceGetComputeRunningProcesses_v3",
        [handle_p, C.POINTER(C.c_uint), C.POINTER(NvmlProcessInfo)],
        C.c_int,
    )
    _bind(
        "nvmlDeviceGetGraphicsRunningProcesses_v3",
        [handle_p, C.POINTER(C.c_uint), C.POINTER(NvmlProcessInfo)],
        C.c_int,
    )


class LinuxNvmlReader:
    """Read-only Linux NVML sampler using ctypes against libnvidia-ml.so.1."""

    def __init__(
        self,
        *,
        library_path: str = "libnvidia-ml.so.1",
        library: Any = None,
        clock: Callable[[], float] | None = None,
        initial_process_capacity: int = 16,
        max_process_capacity: int = 4096,
    ) -> None:
        if initial_process_capacity < 1 or max_process_capacity < initial_process_capacity:
            raise ValueError("Invalid process buffer capacity bounds")
        self._library_path = library_path
        self._clock = clock or time.monotonic
        self._initial_process_capacity = int(initial_process_capacity)
        self._max_process_capacity = int(max_process_capacity)
        self._initialized = False
        self._closed = False

        if library is None:
            if not sys.platform.startswith("linux"):
                raise NvmlUnavailableError(
                    "LinuxNvmlReader requires Linux libnvidia-ml.so.1 unless a mock library is injected"
                )
            try:
                library = C.CDLL(library_path)
            except OSError as exc:
                raise NvmlUnavailableError(
                    f"Unable to load NVML library {library_path!r}: {exc}"
                ) from exc

        self._lib = library
        _configure_c_prototypes(self._lib)
        rc = int(self._lib.nvmlInit_v2())
        if rc not in (NVML_SUCCESS, NVML_ERROR_ALREADY_INITIALIZED):
            raise NvmlUnavailableError(self._format_error(rc, "nvmlInit_v2 failed"), code=rc)
        self._initialized = True

    def _format_error(self, code: int, context: str) -> str:
        detail = None
        err_fn = getattr(self._lib, "nvmlErrorString", None)
        if err_fn is not None:
            try:
                raw = err_fn(int(code))
                if isinstance(raw, bytes):
                    detail = raw.decode("utf-8", errors="replace")
                elif isinstance(raw, str):
                    detail = raw
            except Exception:
                detail = None
        if detail:
            return f"{context} (code={code}: {detail})"
        return f"{context} (code={code})"

    def _check(self, code: int, context: str) -> None:
        if int(code) != NVML_SUCCESS:
            raise NvmlError(self._format_error(int(code), context), code=int(code))

    def _ensure_open(self) -> None:
        if self._closed or not self._initialized:
            raise NvmlError("LinuxNvmlReader has been closed")

    def device_count(self) -> int:
        self._ensure_open()
        count = C.c_uint(0)
        rc = self._lib.nvmlDeviceGetCount_v2(C.pointer(count))
        self._check(rc, "nvmlDeviceGetCount_v2 failed")
        return int(count.value)

    def _device_handle(self, device_index: int) -> C.c_void_p:
        if isinstance(device_index, bool) or not isinstance(device_index, int) or device_index < 0:
            raise ValueError("device_index must be a non-negative integer")
        handle = C.c_void_p()
        rc = self._lib.nvmlDeviceGetHandleByIndex_v2(device_index, C.pointer(handle))
        self._check(rc, f"nvmlDeviceGetHandleByIndex_v2({device_index}) failed")
        return handle

    def _device_name(self, handle: C.c_void_p) -> str:
        buf = C.create_string_buffer(NVML_DEVICE_NAME_BUFFER_SIZE)
        rc = self._lib.nvmlDeviceGetName(handle, buf, len(buf))
        self._check(rc, "nvmlDeviceGetName failed")
        return buf.value.decode("utf-8", errors="replace")

    def _query_processes(
        self,
        fn: Callable[..., int] | None,
        handle: C.c_void_p,
        *,
        label: str,
        allow_not_supported: bool = False,
    ) -> tuple[tuple[int, ...], dict[int, int | None]]:
        if fn is None:
            return (), {}
        capacity = self._initial_process_capacity
        while True:
            count = C.c_uint(capacity)
            buf = (NvmlProcessInfo * capacity)()
            rc = int(fn(handle, C.pointer(count), buf))
            if rc == NVML_SUCCESS:
                actual = min(int(count.value), capacity)
                pids: list[int] = []
                mem_map: dict[int, int | None] = {}
                for i in range(actual):
                    entry = buf[i]
                    pid = int(entry.pid)
                    if pid <= 0:
                        continue
                    used_mem = int(entry.usedGpuMemory)
                    mem_val = None if used_mem == NVML_VALUE_NOT_AVAILABLE else used_mem
                    if pid not in mem_map:
                        pids.append(pid)
                        mem_map[pid] = mem_val
                    elif mem_val is not None:
                        prev = mem_map[pid]
                        mem_map[pid] = mem_val if prev is None else prev + mem_val
                return tuple(pids), mem_map
            if allow_not_supported and rc == NVML_ERROR_NOT_SUPPORTED:
                return (), {}
            if rc == NVML_ERROR_INSUFFICIENT_SIZE:
                needed = int(count.value)
                next_cap = max(needed, capacity * 2)
                if next_cap <= capacity or next_cap > self._max_process_capacity:
                    raise NvmlError(
                        f"{label} exceeded bounded capacity ({self._max_process_capacity})",
                        code=rc,
                    )
                capacity = next_cap
                continue
            raise NvmlError(self._format_error(rc, f"{label} failed"), code=rc)

    def sample(self, device_index: int = 0) -> NvmlDeviceSnapshot:
        """Sample VRAM, utilization, and compute/graphics PIDs for one GPU."""
        self._ensure_open()
        handle = self._device_handle(device_index)
        name = self._device_name(handle)

        mem = NvmlMemory()
        rc = self._lib.nvmlDeviceGetMemoryInfo(handle, C.pointer(mem))
        self._check(rc, "nvmlDeviceGetMemoryInfo failed")

        util = NvmlUtilization()
        rc = self._lib.nvmlDeviceGetUtilizationRates(handle, C.pointer(util))
        self._check(rc, "nvmlDeviceGetUtilizationRates failed")

        compute_pids, compute_mem = self._query_processes(
            getattr(self._lib, "nvmlDeviceGetComputeRunningProcesses_v3", None),
            handle,
            label="nvmlDeviceGetComputeRunningProcesses_v3",
            allow_not_supported=False,
        )
        graphics_pids, graphics_mem = self._query_processes(
            getattr(self._lib, "nvmlDeviceGetGraphicsRunningProcesses_v3", None),
            handle,
            label="nvmlDeviceGetGraphicsRunningProcesses_v3",
            allow_not_supported=True,
        )

        sampled_at = float(self._clock())
        total_bytes = int(mem.total)
        used_bytes = int(mem.used)
        free_bytes = int(mem.free)

        return NvmlDeviceSnapshot(
            device_index=device_index,
            name=name,
            total_bytes=total_bytes,
            used_bytes=used_bytes,
            free_bytes=free_bytes,
            total_mib=total_bytes / _MIB,
            used_mib=used_bytes / _MIB,
            free_mib=free_bytes / _MIB,
            gpu_util_pct=int(util.gpu),
            mem_util_pct=int(util.memory),
            compute_pids=compute_pids,
            graphics_pids=graphics_pids,
            compute_process_memory_bytes=compute_mem,
            graphics_process_memory_bytes=graphics_mem,
            sampled_at=sampled_at,
        )

    def sample_all(self) -> tuple[NvmlDeviceSnapshot, ...]:
        """Sample every visible GPU index in order."""
        count = self.device_count()
        return tuple(self.sample(idx) for idx in range(count))

    def close(self) -> None:
        """Shut down NVML idempotently."""
        if not self._closed:
            self._closed = True
            if self._initialized:
                self._initialized = False
                shutdown = getattr(self._lib, "nvmlShutdown", None)
                if shutdown is not None:
                    shutdown()

    def __enter__(self) -> LinuxNvmlReader:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
