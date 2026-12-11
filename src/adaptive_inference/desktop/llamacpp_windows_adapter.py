# SPDX-License-Identifier: Apache-2.0
"""Native Windows `ggml-org/llama.cpp` Router Mode adapter for `PersistentDesktopHost` & `HandoffController`.

Implements the exact Windows `ColdStartAdapter` / `NativeOwnerAdapter` owner-identity,
Win32 Job Object containment, retained-handle exit confirmation, and fresh capacity
telemetry contracts while preserving the locked IQ3_S quality baseline and moving
Windows off the legacy Strata owner onto `ggml-org/llama.cpp` (`b13171`+, MIT,
externally acquired and never bundled).

Design & API references (no external code copied):
- ggml-org/llama.cpp Router Mode (`--models-preset`, `POST /models/load`,
  `POST /models/unload?wait=1`, `GET /models`, `GET /health`):
  https://github.com/ggml-org/llama.cpp/releases/tag/b13171
- Microsoft Win32 Job Objects (nested jobs on Windows 8+, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`,
  `QueryInformationJobObject`, `TerminateJobObject`):
  https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
- Microsoft Win32 Process Creation Time & Memory Status (`GetProcessTimes`, `GlobalMemoryStatusEx`):
  https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes
  https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-globalmemorystatusex
- NVIDIA Management Library (`nvml.dll` memory queries):
  https://docs.nvidia.com/deploy/nvml-api/
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import ctypes
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

from aiohttp import web

from adaptive_inference.config import Config
from adaptive_inference.demand import DemandRegistry
from adaptive_inference.desktop.cold_start import ColdStartAdapter
from adaptive_inference.desktop.native_owner_adapter import (
    OwnerStartupError,
    identity,
    sha256 as _file_sha256,
)
from adaptive_inference.desktop.persistent_host import LoadAwareController, PersistentDesktopHost
from adaptive_inference.gateway import GATEWAY, create_app

DEFAULT_WINDOWS_LLAMACPP_HOST = "127.0.0.1"
DEFAULT_WINDOWS_LLAMACPP_PORT = 18098
DEFAULT_WINDOWS_MODEL_ID = "qwen3.8-flash-next-iq3_s"
DEFAULT_WINDOWS_MOE_CACHE_MIB = 12288

REQUIRED_MAX_CONTEXT = 65536
REQUIRED_MAX_TOKENS = 10923
REQUIRED_REASONING = "on"
REQUIRED_REASONING_EFFORT = "high"
REQUIRED_REASONING_BUDGET = 8192
REQUIRED_REASONING_FORMAT = "deepseek"
REQUIRED_KV_CACHE_TYPE = "q8_0"

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_FORBIDDEN_DOWNGRADE_FLAGS = frozenset(
    {
        "--no-reasoning",
        "--reasoning-budget=0",
        "--reasoning-effort=none",
        "--reasoning-effort=low",
        "--reasoning-effort=minimal",
        "-c",
        "--ctx-size",
        "--cache-type-k",
        "--cache-type-v",
        "--sleep-idle-seconds",
    }
)
_GIB = float(1024**3)
_MIB = float(1024**2)

# Exact planner error string recognized by `load_feasibility.preview()`.
_PLANNER_CAPACITY_ERROR = "Startup lacks space for overhead, headroom and a 1 GiB resident cache"


class LlamaCppWindowsError(RuntimeError):
    """Base error for the native Windows `llama.cpp` adapter."""


class LlamaCppWindowsConfigError(LlamaCppWindowsError, ValueError):
    """Raised when `LlamaCppWindowsLaunchSpec` violates quality, loopback, or safety invariants."""


class LlamaCppWindowsUnsupportedOperationError(LlamaCppWindowsError):
    """Raised fail-closed when an unsupported backend control (e.g. live elastic VRAM shrink) is requested."""


def _is_finite_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(float(value))


def _check_sha256_pin(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise LlamaCppWindowsConfigError("executable_sha256 must be a 64-char lowercase hex SHA-256")
    return value


def _scan_forbidden_extra_args(extra_args: tuple[str, ...]) -> None:
    for arg in extra_args:
        token = str(arg).strip()
        lowered = token.lower()
        key = lowered.split("=", 1)[0]
        if lowered in _FORBIDDEN_DOWNGRADE_FLAGS or key in _FORBIDDEN_DOWNGRADE_FLAGS:
            raise LlamaCppWindowsConfigError(
                f"Forbidden quality-downgrade or independent-idle flag in extra_args: {arg!r}"
            )


def _is_loopback_host(host: str) -> bool:
    return isinstance(host, str) and host.strip().lower() in _LOOPBACK_HOSTS


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def is_windows_port_free(port: int, host: str = DEFAULT_WINDOWS_LLAMACPP_HOST) -> bool:
    """Confirm no listener occupies `(host, port)` via exclusive loopback bind probe."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# Win32 Job Object & Retained Process Handle Containment (Windows 8+ nested jobs)
# ---------------------------------------------------------------------------

class WindowsProcessHandle:
    """Retained exact-identity process handle implementing `NativeOwnerAdapter.retain()`."""

    def __init__(
        self,
        pid: int,
        record: Mapping[str, Any],
        *,
        _handle: int | None = None,
        _kernel32: Any = None,
        _exited_probe: Callable[[], bool] | None = None,
    ) -> None:
        self.pid = int(pid)
        self.record = dict(record)
        self._handle = _handle
        self._k32 = _kernel32
        self._exited_probe = _exited_probe
        self._closed = False

    @classmethod
    def open_live(cls, pid: int, expected_record: Mapping[str, Any]) -> WindowsProcessHandle:
        """Open a Win32 handle to `pid` and verify exact `created_filetime` before returning."""
        if sys.platform != "win32":
            raise LlamaCppWindowsError("WindowsProcessHandle.open_live requires Windows")
        from ctypes import wintypes as W

        k32 = _win32_kernel32()
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        SYNCHRONIZE = 0x00100000
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(pid))
        if not handle:
            raise LlamaCppWindowsError(f"Failed to open process handle for PID {pid}: {ctypes.WinError(ctypes.get_last_error())}")
        try:
            actual_ft = _query_handle_creation_filetime(k32, handle)
            expected_ft = expected_record.get("created_filetime")
            if type(expected_ft) is int and actual_ft != expected_ft:
                raise LlamaCppWindowsError(
                    f"PID {pid} creation filetime mismatch (expected {expected_ft}, got {actual_ft})"
                )
            rec = dict(expected_record)
            rec["pid"] = int(pid)
            rec["created_filetime"] = actual_ft
            return cls(pid, rec, _handle=int(handle), _kernel32=k32)
        except BaseException:
            k32.CloseHandle(W.HANDLE(handle))
            raise

    def exited(self, timeout_ms: int = 0) -> bool:
        if self._exited_probe is not None:
            return bool(self._exited_probe())
        if self._handle is None or self._k32 is None:
            return True
        from ctypes import wintypes as W

        WAIT_OBJECT_0 = 0x00000000
        res = self._k32.WaitForSingleObject(W.HANDLE(self._handle), int(max(0, timeout_ms)))
        return res == WAIT_OBJECT_0

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._handle is not None and self._k32 is not None:
            from ctypes import wintypes as W

            try:
                self._k32.CloseHandle(W.HANDLE(self._handle))
            finally:
                self._handle = None


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _NvmlMemory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_uint64),
        ("free", ctypes.c_uint64),
        ("used", ctypes.c_uint64),
    ]


def _win32_kernel32() -> Any:
    if sys.platform != "win32":
        raise LlamaCppWindowsError("Win32 kernel32 bindings require Windows")
    from ctypes import wintypes as W

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    k.CreateJobObjectW.restype = W.HANDLE
    k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k.SetInformationJobObject.restype = W.BOOL
    k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
    k.QueryInformationJobObject.restype = W.BOOL
    k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k.AssignProcessToJobObject.restype = W.BOOL
    k.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
    k.TerminateJobObject.restype = W.BOOL
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.OpenProcess.restype = W.HANDLE
    k.GetProcessTimes.argtypes = [
        W.HANDLE,
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
    ]
    k.GetProcessTimes.restype = W.BOOL
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.WaitForSingleObject.restype = W.DWORD
    k.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    k.GlobalMemoryStatusEx.restype = W.BOOL
    k.CloseHandle.argtypes = [W.HANDLE]
    k.CloseHandle.restype = W.BOOL
    return k


def _query_handle_creation_filetime(k32: Any, handle: int) -> int:
    from ctypes import wintypes as W

    ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
    ok = k32.GetProcessTimes(W.HANDLE(handle), ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut))
    if not ok:
        raise LlamaCppWindowsError(f"GetProcessTimes failed: {ctypes.WinError(ctypes.get_last_error())}")
    return int((ct.dwHighDateTime << 32) | ct.dwLowDateTime)


def query_windows_process_creation_filetime(pid: int) -> int:
    """Query exact 64-bit Win32 `FILETIME` creation timestamp for `pid`."""
    from ctypes import wintypes as W

    k32 = _win32_kernel32()
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        raise LlamaCppWindowsError(f"OpenProcess({pid}) failed: {ctypes.WinError(ctypes.get_last_error())}")
    try:
        return _query_handle_creation_filetime(k32, handle)
    finally:
        k32.CloseHandle(W.HANDLE(handle))


class WindowsJobBox:
    """Per-owner nested Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`).

    Contains the `llama-server.exe` Router Mode parent AND every worker process it
    spawns so `terminate()` guarantees zero surviving child processes.
    """

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise LlamaCppWindowsError("WindowsJobBox requires Windows")
        from ctypes import wintypes as W

        class _Basic(ctypes.Structure):
            _fields_ = [
                ("process_time", ctypes.c_longlong),
                ("job_time", ctypes.c_longlong),
                ("flags", W.DWORD),
                ("min_ws", ctypes.c_size_t),
                ("max_ws", ctypes.c_size_t),
                ("active", W.DWORD),
                ("affinity", ctypes.c_size_t),
                ("priority", W.DWORD),
                ("scheduling", W.DWORD),
            ]

        class _Io(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")
            ]

        class _Limits(ctypes.Structure):
            _fields_ = [
                ("basic", _Basic),
                ("io", _Io),
                ("process_mem", ctypes.c_size_t),
                ("job_mem", ctypes.c_size_t),
                ("peak_process", ctypes.c_size_t),
                ("peak_job", ctypes.c_size_t),
            ]

        self._k32 = _win32_kernel32()
        handle = self._k32.CreateJobObjectW(None, None)
        if not handle:
            raise LlamaCppWindowsError(f"CreateJobObjectW failed: {ctypes.WinError(ctypes.get_last_error())}")
        limits = _Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (no breakaway)
        if not self._k32.SetInformationJobObject(W.HANDLE(handle), 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            err = ctypes.get_last_error()
            self._k32.CloseHandle(W.HANDLE(handle))
            raise LlamaCppWindowsError(f"SetInformationJobObject failed: {ctypes.WinError(err)}")
        self._handle: int | None = int(handle)

    def assign_process(self, proc_handle: int) -> None:
        if self._handle is None:
            raise LlamaCppWindowsError("Cannot assign process to a closed WindowsJobBox")
        from ctypes import wintypes as W

        if not self._k32.AssignProcessToJobObject(W.HANDLE(self._handle), W.HANDLE(int(proc_handle))):
            raise LlamaCppWindowsError(
                f"AssignProcessToJobObject failed: {ctypes.WinError(ctypes.get_last_error())}"
            )

    def active_pids(self) -> set[int]:
        if self._handle is None:
            return set()
        from ctypes import wintypes as W

        capacity = 32
        while capacity <= 4096:
            buf = ctypes.create_string_buffer(8 + capacity * ctypes.sizeof(ctypes.c_size_t))
            returned = W.DWORD()
            ok = self._k32.QueryInformationJobObject(
                W.HANDLE(self._handle), 3, buf, len(buf), ctypes.byref(returned)
            )
            if not ok:
                err = ctypes.get_last_error()
                if err == 234:  # ERROR_MORE_DATA
                    capacity *= 2
                    continue
                raise LlamaCppWindowsError(f"QueryInformationJobObject failed: {ctypes.WinError(err)}")
            assigned, count = (W.DWORD * 2).from_buffer(buf)
            if count > capacity or assigned != count:
                capacity *= 2
                continue
            return {int(pid) for pid in (ctypes.c_size_t * count).from_buffer(buf, 8)}
        raise LlamaCppWindowsError("WindowsJobBox member count exceeded bounded query")

    def terminate(self, exit_code: int = 0) -> None:
        if self._handle is None:
            return
        from ctypes import wintypes as W

        if not self._k32.TerminateJobObject(W.HANDLE(self._handle), int(exit_code)):
            raise LlamaCppWindowsError(f"TerminateJobObject failed: {ctypes.WinError(ctypes.get_last_error())}")

    def close(self) -> None:
        if self._handle is None:
            return
        from ctypes import wintypes as W

        handle = self._handle
        self._handle = None
        self._k32.CloseHandle(W.HANDLE(handle))


# ---------------------------------------------------------------------------
# Live Windows Host RAM/Commit & NVML GPU Capacity Telemetry
# ---------------------------------------------------------------------------

def checked_windows_host_sample(sample: Mapping[str, Any]) -> dict[str, Any]:
    """Validate host RAM/commit snapshot matching `load_feasibility.preview()` contract."""
    if not isinstance(sample, Mapping):
        raise ValueError("Host sample must be a mapping")
    required = ("sampled_at", "total_ram_gib", "available_ram_gib", "available_commit_gib")
    out: dict[str, Any] = {}
    for key in required:
        val = sample.get(key)
        if not _is_finite_number(val) or float(val) < 0.0:
            raise ValueError(f"Invalid host memory field {key!r}: {val!r}")
        out[key] = float(val)
    if out["total_ram_gib"] <= 0.0 or out["available_ram_gib"] > out["total_ram_gib"] + 0.01:
        raise ValueError("Inconsistent host physical RAM bounds")
    return out


def checked_windows_gpu_sample(sample: Mapping[str, Any]) -> dict[str, Any]:
    """Validate GPU memory snapshot matching `load_feasibility.preview()` contract."""
    if not isinstance(sample, Mapping):
        raise ValueError("GPU sample must be a mapping")
    total = sample.get("total_bytes")
    used = sample.get("used_bytes")
    free = sample.get("free_bytes")
    if not all(_is_finite_number(v) and float(v) >= 0.0 for v in (total, used, free)):
        raise ValueError(f"Invalid GPU memory fields: {sample!r}")
    if float(total) <= 0.0 or float(used) > float(total) + _MIB:
        raise ValueError("Inconsistent GPU VRAM bounds")
    return {
        "total_bytes": int(total),
        "used_bytes": int(used),
        "free_bytes": int(free),
        "free_mib": round(float(free) / _MIB, 3),
        "used_mib": round(float(used) / _MIB, 3),
    }


def read_windows_host_memory() -> dict[str, Any]:
    """Read live Windows physical RAM and pagefile/commit headroom via `GlobalMemoryStatusEx`."""
    if sys.platform != "win32":
        raise LlamaCppWindowsError("read_windows_host_memory requires Windows")
    k32 = _win32_kernel32()
    ms = _MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not k32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        raise LlamaCppWindowsError(f"GlobalMemoryStatusEx failed: {ctypes.WinError(ctypes.get_last_error())}")
    return checked_windows_host_sample(
        {
            "sampled_at": time.time(),
            "total_ram_gib": ms.ullTotalPhys / _GIB,
            "available_ram_gib": ms.ullAvailPhys / _GIB,
            "available_commit_gib": ms.ullAvailPageFile / _GIB,
        }
    )


def read_windows_gpu_memory(device_index: int = 0) -> dict[str, Any]:
    """Read live Windows GPU VRAM via `nvml.dll` (with `nvidia-smi` fallback)."""
    if sys.platform != "win32":
        raise LlamaCppWindowsError("read_windows_gpu_memory requires Windows")
    try:
        nvml = ctypes.WinDLL("nvml.dll")
        nvml.nvmlInit_v2.restype = ctypes.c_int
        nvml.nvmlShutdown.restype = ctypes.c_int
        nvml.nvmlDeviceGetHandleByIndex_v2.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
        nvml.nvmlDeviceGetHandleByIndex_v2.restype = ctypes.c_int
        nvml.nvmlDeviceGetMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlMemory)]
        nvml.nvmlDeviceGetMemoryInfo.restype = ctypes.c_int
        rc = nvml.nvmlInit_v2()
        if rc != 0:
            raise OSError(f"nvmlInit_v2 rc={rc}")
        try:
            handle = ctypes.c_void_p()
            rc = nvml.nvmlDeviceGetHandleByIndex_v2(int(device_index), ctypes.byref(handle))
            if rc != 0:
                raise OSError(f"nvmlDeviceGetHandleByIndex_v2 rc={rc}")
            mem = _NvmlMemory()
            rc = nvml.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem))
            if rc != 0:
                raise OSError(f"nvmlDeviceGetMemoryInfo rc={rc}")
            return checked_windows_gpu_sample(
                {"total_bytes": int(mem.total), "used_bytes": int(mem.used), "free_bytes": int(mem.free)}
            )
        finally:
            nvml.nvmlShutdown()
    except OSError:
        res = subprocess.run(
            [
                "nvidia-smi",
                f"--id={int(device_index)}",
                "--query-gpu=memory.total,memory.used,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        line = res.stdout.strip().splitlines()[0]
        total_mib, used_mib, free_mib = [float(part.strip()) for part in line.split(",")]
        return checked_windows_gpu_sample(
            {
                "total_bytes": int(total_mib * _MIB),
                "used_bytes": int(used_mib * _MIB),
                "free_bytes": int(free_mib * _MIB),
            }
        )


def plan_llamacpp_windows_startup(
    config: Mapping[str, Any],
    reading: Mapping[str, Any],
    now_wall: float,
) -> dict[str, Any]:
    """Read-only startup feasibility planner compatible with `load_feasibility.preview()`."""
    del now_wall
    if not isinstance(config, Mapping):
        raise ValueError("Invalid llama.cpp Windows planner config")
    policy = config.get("memory_policy")
    if not isinstance(policy, Mapping) or policy.get("enabled") is not True:
        raise ValueError("llama.cpp Windows memory_policy must be explicitly enabled")
    min_ram_headroom_gib = float(policy.get("min_ram_headroom_gib", 4.0))
    overhead_ram_gib = float(policy.get("overhead_ram_gib", 2.0))
    min_vram_mib = float(policy.get("min_vram_mib", 2048.0))
    direct_io = bool(policy.get("direct_io_moe_cache", False))
    moe_cache_mib = int(policy.get("moe_cache_mib", DEFAULT_WINDOWS_MOE_CACHE_MIB))

    ram_total = float(reading["ram_total"])
    ram_used = float(reading["ram_used"])
    avail_ram_gib = max(0.0, (ram_total - ram_used) / _GIB)
    avail_commit_gib = float(reading["ram_commit_available"]) / _GIB
    effective_ram_gib = min(avail_ram_gib, avail_commit_gib)
    gpu_free_mib = max(0.0, (float(reading["gpu_mem_total"]) - float(reading["gpu_mem_used"])) / _MIB)

    # Under direct-IO lazy mmap, host RAM needs overhead + headroom + 1 GiB minimum cache;
    # otherwise reserve overhead + headroom + moe_cache_mib * cpu_share.
    required_ram_gib = overhead_ram_gib + min_ram_headroom_gib + (1.0 if direct_io else 2.0)
    if effective_ram_gib < required_ram_gib or gpu_free_mib < min_vram_mib:
        raise RuntimeError(_PLANNER_CAPACITY_ERROR)
    return {
        "backend_kind": "llamacpp",
        "direct_io_moe_cache": direct_io,
        "moe_cache_mib": moe_cache_mib,
        "effective_ram_gib": round(effective_ram_gib, 3),
        "gpu_free_mib": round(gpu_free_mib, 1),
    }


# ---------------------------------------------------------------------------
# Declarative Launch Spec & Router Mode Preset Rendering
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LlamaCppWindowsLaunchSpec:
    """Declarative Windows `llama-server.exe` Router Mode hybrid GPU/CPU/RAM/SSD spec."""

    executable: Path
    model_path: Path
    preset_path: Path
    state_dir: Path
    model_id: str = DEFAULT_WINDOWS_MODEL_ID
    executable_sha256: str | None = None
    mmproj_path: Path | None = None
    ple_shard_path: Path | None = None
    host: str = DEFAULT_WINDOWS_LLAMACPP_HOST
    port: int = DEFAULT_WINDOWS_LLAMACPP_PORT
    shutdown_timeout_s: float = 30.0
    direct_io_moe_cache: bool = False
    load_mode: str = "mmap"
    lazy_mode: str = "on"
    n_gpu_layers: str | int = "all"
    cpu_moe: bool = True
    moe_cache_mib: int = DEFAULT_WINDOWS_MOE_CACHE_MIB
    moe_cache_cpu_share: float = 0.0
    fit: str = "off"
    cache_ram_mib: int = 0
    ctx_size: int = REQUIRED_MAX_CONTEXT
    max_tokens: int = REQUIRED_MAX_TOKENS
    cache_type_k: str = REQUIRED_KV_CACHE_TYPE
    cache_type_v: str = REQUIRED_KV_CACHE_TYPE
    parallel: int = 1
    no_mmproj_offload: bool = True
    reasoning: str = REQUIRED_REASONING
    reasoning_effort: str = REQUIRED_REASONING_EFFORT
    reasoning_budget_tokens: int = REQUIRED_REASONING_BUDGET
    reasoning_format: str = REQUIRED_REASONING_FORMAT
    sleep_idle_seconds: int = 0
    models_max: int = 1
    models_autoload: bool = False
    load_on_startup: bool = False
    enable_slots: bool = True
    min_ram_headroom_gib: float = 4.0
    overhead_ram_gib: float = 2.0
    min_vram_mib: float = 2048.0
    dll_dirs: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    extra_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not _is_loopback_host(self.host):
            raise LlamaCppWindowsConfigError(
                f"Windows llama-server host must be loopback (127.0.0.1, ::1, localhost), got {self.host!r}"
            )
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise LlamaCppWindowsConfigError(f"Invalid llama-server port: {self.port!r}")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise LlamaCppWindowsConfigError("model_id must be a non-empty string")
        _check_sha256_pin(self.executable_sha256)
        if not _is_finite_number(self.shutdown_timeout_s) or float(self.shutdown_timeout_s) <= 0.0:
            raise LlamaCppWindowsConfigError("shutdown_timeout_s must be finite and > 0")
        if int(self.sleep_idle_seconds) != 0:
            raise LlamaCppWindowsConfigError(
                "Handoff owner must disable independent native idle timer (sleep_idle_seconds=0)"
            )
        if int(self.ctx_size) != REQUIRED_MAX_CONTEXT:
            raise LlamaCppWindowsConfigError(
                f"Refusing silent context downgrade: ctx_size must be {REQUIRED_MAX_CONTEXT}, got {self.ctx_size}"
            )
        if int(self.max_tokens) != REQUIRED_MAX_TOKENS:
            raise LlamaCppWindowsConfigError(
                f"Refusing silent output cap downgrade: max_tokens must be {REQUIRED_MAX_TOKENS}, got {self.max_tokens}"
            )
        if self.reasoning != REQUIRED_REASONING or self.reasoning_effort != REQUIRED_REASONING_EFFORT:
            raise LlamaCppWindowsConfigError("Refusing silent reasoning downgrade from on/high")
        if int(self.reasoning_budget_tokens) != REQUIRED_REASONING_BUDGET:
            raise LlamaCppWindowsConfigError(
                f"reasoning_budget_tokens must be {REQUIRED_REASONING_BUDGET}, got {self.reasoning_budget_tokens}"
            )
        if self.cache_type_k != REQUIRED_KV_CACHE_TYPE or self.cache_type_v != REQUIRED_KV_CACHE_TYPE:
            raise LlamaCppWindowsConfigError(
                f"KV cache types must remain {REQUIRED_KV_CACHE_TYPE!r}, got {self.cache_type_k!r}/{self.cache_type_v!r}"
            )
        object.__setattr__(self, "executable", Path(self.executable))
        object.__setattr__(self, "model_path", Path(self.model_path))
        object.__setattr__(self, "preset_path", Path(self.preset_path))
        object.__setattr__(self, "state_dir", Path(self.state_dir))
        if self.mmproj_path is not None:
            object.__setattr__(self, "mmproj_path", Path(self.mmproj_path))
        if self.ple_shard_path is not None:
            object.__setattr__(self, "ple_shard_path", Path(self.ple_shard_path))
        object.__setattr__(self, "dll_dirs", tuple(str(d) for d in self.dll_dirs if str(d).strip()))
        object.__setattr__(self, "extra_args", tuple(str(a) for a in self.extra_args))
        _scan_forbidden_extra_args(self.extra_args)

    def render_preset_ini(self) -> str:
        """Render canonical Router Mode `--models-preset` INI file (LF endings)."""
        lines = [
            "version = 1",
            "",
            f"[{self.model_id}]",
            f"model = {self.model_path}",
        ]
        if self.ple_shard_path is not None:
            lines.append(f"shard = {self.ple_shard_path}")
        if self.mmproj_path is not None:
            lines.append(f"mmproj = {self.mmproj_path}")
            lines.append("mmproj-offload = false" if self.no_mmproj_offload else "mmproj-offload = true")
        lines.extend(
            [
                f"load-mode = {self.load_mode}",
                f"lazy-mode = {self.lazy_mode}",
                f"n-gpu-layers = {self.n_gpu_layers}",
                f"cpu-moe = {'true' if self.cpu_moe else 'false'}",
                f"moe-cache-mib = {int(self.moe_cache_mib)}",
                f"moe-cache-cpu-share = {float(self.moe_cache_cpu_share)}",
                f"fit = {self.fit}",
                f"cache-ram = {int(self.cache_ram_mib)}",
                f"ctx-size = {int(self.ctx_size)}",
                f"cache-type-k = {self.cache_type_k}",
                f"cache-type-v = {self.cache_type_v}",
                f"parallel = {int(self.parallel)}",
                f"reasoning = {self.reasoning}",
                f"reasoning-effort = {self.reasoning_effort}",
                f"reasoning-budget = {int(self.reasoning_budget_tokens)}",
                f"reasoning-format = {self.reasoning_format}",
                f"load-on-startup = {'true' if self.load_on_startup else 'false'}",
                f"stop-timeout = {max(1, int(math.ceil(float(self.shutdown_timeout_s))))}",
                "",
            ]
        )
        return "\n".join(lines)

    def build_command(self) -> list[str]:
        """Return Router Mode CLI argv for `llama-server.exe`."""
        args = [
            str(self.executable),
            "--host",
            self.host,
            "--port",
            str(int(self.port)),
            "--models-preset",
            str(self.preset_path),
            "--models-max",
            str(int(self.models_max)),
        ]
        if not self.models_autoload:
            args.append("--no-models-autoload")
        args.append("--slots" if self.enable_slots else "--no-slots")
        args.extend(self.extra_args)
        return args

    def build_env(self, base_env: Mapping[str, str] | None = None) -> dict[str, str]:
        """Build isolated child env stripping `HERMES_*`/`STRATA_*`, adding CUDA DLL dirs & direct-IO."""
        source = os.environ if base_env is None else base_env
        merged = {
            str(k): str(v)
            for k, v in source.items()
            if not str(k).upper().startswith("HERMES_") and not str(k).upper().startswith("STRATA_")
        }
        if self.direct_io_moe_cache and "LLAMA_MOE_CACHE_DIRECT_IO" not in self.env:
            merged["LLAMA_MOE_CACHE_DIRECT_IO"] = "1"
        merged.update({str(k): str(v) for k, v in self.env.items()})
        if self.dll_dirs:
            path_key = next((k for k in merged if k.upper() == "PATH"), "PATH")
            sep = ";" if sys.platform == "win32" else ":"
            existing = [p for p in merged.get(path_key, "").split(sep) if p]
            combined: list[str] = []
            for entry in (*self.dll_dirs, *existing):
                if entry and entry not in combined:
                    combined.append(entry)
            merged[path_key] = sep.join(combined)
        return merged


def build_windows_llamacpp_spec(
    *,
    executable: Path | str,
    model_path: Path | str,
    state_dir: Path | str,
    mmproj_path: Path | str | None = None,
    executable_sha256: str | None = None,
    port: int = DEFAULT_WINDOWS_LLAMACPP_PORT,
    moe_cache_mib: int = DEFAULT_WINDOWS_MOE_CACHE_MIB,
    host_ram_gib: float | None = None,
    direct_io_moe_cache: bool | None = None,
    dll_dirs: tuple[str, ...] = (),
) -> LlamaCppWindowsLaunchSpec:
    """Build a Windows `LlamaCppWindowsLaunchSpec` auto-enabling direct-IO when model >= 80% of host RAM."""
    state = Path(state_dir)
    primary = Path(model_path)
    mmproj = Path(mmproj_path) if mmproj_path is not None else None
    total_bytes = 0
    if primary.parent.is_dir():
        stem_prefix = primary.name.split("-00001-of-")[0]
        shards = sorted(primary.parent.glob(f"{stem_prefix}*.gguf"))
        total_bytes = sum(p.stat().st_size for p in shards if p.is_file())
    if total_bytes == 0 and primary.is_file():
        total_bytes = primary.stat().st_size
    if mmproj is not None and mmproj.is_file():
        total_bytes += mmproj.stat().st_size

    if direct_io_moe_cache is not None:
        use_direct_io = bool(direct_io_moe_cache)
    else:
        eff_ram = host_ram_gib
        if eff_ram is None and sys.platform == "win32":
            try:
                eff_ram = read_windows_host_memory()["total_ram_gib"]
            except Exception:
                eff_ram = None
        if eff_ram is None:
            eff_ram = 64.0
        use_direct_io = total_bytes >= int(float(eff_ram) * 0.80 * _GIB)

    return LlamaCppWindowsLaunchSpec(
        executable=Path(executable),
        executable_sha256=executable_sha256,
        model_path=primary,
        preset_path=state / "llamacpp-models.ini",
        state_dir=state,
        mmproj_path=mmproj,
        port=int(port),
        direct_io_moe_cache=use_direct_io,
        load_mode="mmap" if use_direct_io else "auto",
        lazy_mode="on" if use_direct_io else "auto",
        moe_cache_mib=int(moe_cache_mib),
        dll_dirs=dll_dirs,
    )


# ---------------------------------------------------------------------------
# Cross-Platform Advisory File Lock + Sync HTTP Router Client
# ---------------------------------------------------------------------------

class _FileLockToken:
    def __init__(self, path: Path, fp: Any) -> None:
        self.path = path
        self.fp = fp
        self.released = False


def _acquire_file_lock(path: Path) -> _FileLockToken:
    path.parent.mkdir(parents=True, exist_ok=True)
    fp = path.open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            fp.seek(0)
            if path.stat().st_size == 0:
                fp.write(b"\x00")
                fp.flush()
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _FileLockToken(path, fp)
    except OSError as exc:
        fp.close()
        raise LlamaCppWindowsError(f"Lock {path} is already held: {exc}") from exc


def _release_file_lock(token: _FileLockToken) -> None:
    if token.released:
        return
    token.released = True
    try:
        if sys.platform == "win32":
            import msvcrt

            token.fp.seek(0)
            msvcrt.locking(token.fp.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(token.fp.fileno(), fcntl.LOCK_UN)
    finally:
        token.fp.close()


class _SyncRouterHttpClient:
    """Minimal loopback-only stdlib HTTP client for `LlamaCppWindowsDriver` (runs in worker thread)."""

    def __init__(self, base_url: str, *, timeout_s: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = float(timeout_s)

    def get_json(self, path: str, *, timeout_s: float | None = None) -> tuple[int, dict[str, Any]]:
        req = Request(self._base_url + path, method="GET")
        return self._send(req, timeout_s=timeout_s)

    def post_json(
        self, path: str, payload: dict[str, Any], *, timeout_s: float | None = None
    ) -> tuple[int, dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        req = Request(
            self._base_url + path,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        return self._send(req, timeout_s=timeout_s)

    def _send(self, req: Request, *, timeout_s: float | None) -> tuple[int, dict[str, Any]]:
        eff = self._timeout_s if timeout_s is None else float(timeout_s)
        try:
            with urlopen(req, timeout=eff) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw.strip() else {}
                return int(resp.status), data if isinstance(data, dict) else {"data": data}
        except HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw.strip() else {}
            except ValueError:
                data = {"error": raw[:500]}
            return int(err.code), data if isinstance(data, dict) else {"data": data}
        except URLError as err:
            raise ConnectionError(str(err)) from err


def _extract_model_entry(models_doc: Any, model_id: str) -> dict[str, Any] | None:
    if not isinstance(models_doc, Mapping):
        return None
    items = models_doc.get("data")
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, Mapping) and item.get("id") == model_id:
            return dict(item)
    return None


def _extract_model_status(entry: Mapping[str, Any] | None) -> str:
    if not isinstance(entry, Mapping):
        return "missing"
    status = entry.get("status")
    if isinstance(status, Mapping):
        val = status.get("value")
        if isinstance(val, str) and val:
            return val
    return "unknown"


# ---------------------------------------------------------------------------
# Synchronous Driver for `ColdStartAdapter` / `NativeOwnerAdapter`
# ---------------------------------------------------------------------------

class LlamaCppWindowsDriver:
    """`ColdOwnerPackage`-compatible synchronous driver backed by `ggml-org/llama.cpp` Router Mode.

    Plugs directly into `ColdStartAdapter(..., _driver=driver)` and `PersistentDesktopHost`
    without altering any of the 77 predecessor runtime modules.
    """

    def __init__(
        self,
        spec: LlamaCppWindowsLaunchSpec,
        *,
        device_index: int = 0,
        ready_timeout_s: float = 300.0,
        unload_timeout_s: float = 30.0,
        check_assets: bool = True,
        http_client: Any = None,
        port_free_fn: Callable[[int, str], bool] | None = None,
        host_memory_fn: Callable[[], Mapping[str, Any]] | None = None,
        gpu_memory_fn: Callable[[], Mapping[str, Any]] | None = None,
        spawn_fn: Callable[[list[str], dict[str, str], Path], Any] | None = None,
        job_box_factory: Callable[[], Any] | None = None,
        creation_filetime_fn: Callable[[int], int] | None = None,
        retain_handle_fn: Callable[[int, Mapping[str, Any]], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.spec = spec
        self.device_index = int(device_index)
        if not _is_finite_number(ready_timeout_s) or float(ready_timeout_s) <= 0.0:
            raise LlamaCppWindowsConfigError("ready_timeout_s must be finite and > 0")
        if not _is_finite_number(unload_timeout_s) or float(unload_timeout_s) <= 0.0:
            raise LlamaCppWindowsConfigError("unload_timeout_s must be finite and > 0")
        self.ready_timeout_s = float(ready_timeout_s)
        self.unload_timeout_s = float(unload_timeout_s)
        self._check_assets = bool(check_assets)
        self._http = http_client or _SyncRouterHttpClient(
            f"http://{_url_host(spec.host)}:{spec.port}", timeout_s=10.0
        )
        self._port_free_fn = port_free_fn or is_windows_port_free
        self._host_memory_fn = host_memory_fn or read_windows_host_memory
        self._gpu_memory_fn = gpu_memory_fn or (lambda: read_windows_gpu_memory(self.device_index))
        self._spawn_fn = spawn_fn
        self._job_box_factory = job_box_factory or WindowsJobBox
        self._creation_filetime_fn = creation_filetime_fn or query_windows_process_creation_filetime
        self._retain_handle_fn = retain_handle_fn or WindowsProcessHandle.open_live
        self._clock = clock
        self._wall_clock = wall_clock
        self._sleep = sleep_fn

        self._lock = threading.RLock()
        self._job_box: Any = None
        self._proc: Any = None
        self._owner_state: dict[str, Any] | None = None
        self._previous_owner_id: str | None = None

    @property
    def _state_dir(self) -> Path:
        return self.spec.state_dir

    def verify(self) -> dict[str, Any]:
        """Verify executable pin, model assets, and immutable quality configuration."""
        if self._check_assets:
            if not self.spec.executable.is_file():
                raise LlamaCppWindowsConfigError(f"llama-server executable not found: {self.spec.executable}")
            actual_sha = _file_sha256(self.spec.executable)
            if self.spec.executable_sha256 is not None and actual_sha != self.spec.executable_sha256:
                raise LlamaCppWindowsConfigError(
                    f"llama-server SHA-256 mismatch: expected {self.spec.executable_sha256}, got {actual_sha}"
                )
            if not self.spec.model_path.is_file():
                raise LlamaCppWindowsConfigError(f"Model GGUF not found: {self.spec.model_path}")
            if self.spec.mmproj_path is not None and not self.spec.mmproj_path.is_file():
                raise LlamaCppWindowsConfigError(f"mmproj GGUF not found: {self.spec.mmproj_path}")
            if self.spec.ple_shard_path is not None and not self.spec.ple_shard_path.is_file():
                raise LlamaCppWindowsConfigError(f"PLE shard not found: {self.spec.ple_shard_path}")
        else:
            actual_sha = self.spec.executable_sha256
        return {
            "backend_kind": "llamacpp",
            "executable": str(self.spec.executable),
            "executable_sha256": actual_sha,
            "model_id": self.spec.model_id,
            "ctx_size": self.spec.ctx_size,
            "max_tokens": self.spec.max_tokens,
            "reasoning_effort": self.spec.reasoning_effort,
            "reasoning_budget_tokens": self.spec.reasoning_budget_tokens,
            "sleep_idle_seconds": self.spec.sleep_idle_seconds,
        }

    def lock_start(self) -> _FileLockToken:
        return _acquire_file_lock(self._state_dir / "state" / "start.lock")

    def unlock_start(self, token: _FileLockToken) -> None:
        _release_file_lock(token)

    def owner_idle(self) -> bool:
        token = _acquire_file_lock(self._state_dir / "state" / "owner.lock")
        _release_file_lock(token)
        return True

    def port_free(self, port: int) -> bool:
        return bool(self._port_free_fn(int(port), self.spec.host))

    def _write_preset_atomic(self) -> None:
        target = self.spec.preset_path
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(self.spec.render_preset_ini().encode("utf-8"))
        os.replace(tmp, target)

    def _save_owner_receipt(self, run_dir: Path, doc: Mapping[str, Any]) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        target = run_dir / "owner.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dict(doc), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)

    def _active_child_records(self) -> list[dict[str, Any]]:
        if self._owner_state is None:
            return []
        owner_pid = self._owner_state["owner"]["pid"]
        pids: set[int] = set()
        if self._job_box is not None:
            try:
                pids.update(int(p) for p in self._job_box.active_pids())
            except Exception:
                pass
        records: list[dict[str, Any]] = []
        for pid in sorted(pids):
            if pid == owner_pid:
                continue
            try:
                ft = int(self._creation_filetime_fn(pid))
            except Exception:
                ft = 0
            records.append({"pid": pid, "created_filetime": ft, "exe": str(self.spec.executable)})
        return records

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._owner_state is None:
                return {
                    "state": "stopped",
                    "backend_kind": "llamacpp",
                    "running": False,
                    "ready": False,
                    "loaded": False,
                    "port": self.spec.port,
                    "processes": {"active": []},
                }
            st = deepcopy(self._owner_state)
            if st.get("running") is not True:
                return st
            # Verify router process is still alive and model is loaded
            if self._proc is None or self._proc.poll() is not None:
                st["running"] = False
                st["ready"] = False
                st["loaded"] = False
                st["state"] = "failed"
                st["cleanup_confirmed"] = False
                st["processes"] = {"active": self._active_child_records()}
                self._owner_state = st
                return deepcopy(st)

            health_ok = False
            model_status = "unreachable"
            try:
                hc, hb = self._http.get_json("/health")
                health_ok = hc == 200 and hb.get("status") == "ok"
                mc, mb = self._http.get_json("/models")
                if mc == 200:
                    entry = _extract_model_entry(mb, self.spec.model_id)
                    model_status = _extract_model_status(entry)
            except Exception:
                model_status = "unreachable"

            loaded = health_ok and model_status == "loaded"
            st["ready"] = loaded
            st["loaded"] = loaded
            st["state"] = "ready" if loaded else model_status
            st["processes"] = {"active": self._active_child_records()}
            self._owner_state = st
            return deepcopy(st)

    def retain(self, state: Mapping[str, Any]) -> list[Any]:
        records = [state["owner"], *state.get("processes", {}).get("active", [])]
        handles: list[Any] = []
        try:
            for rec in records:
                handles.append(self._retain_handle_fn(int(rec["pid"]), rec))
            return handles
        except BaseException:
            for h in handles:
                h.close()
            raise

    def _spawn_router(self, cmd: list[str], env: dict[str, str], log_path: Path) -> Any:
        if self._spawn_fn is not None:
            return self._spawn_fn(cmd, env, log_path)
        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NO_WINDOW
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("wb") as log_fp:
            return subprocess.Popen(
                cmd,
                cwd=str(self._state_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
                close_fds=True,
            )

    def start_owner(self, max_runtime_seconds: float) -> dict[str, Any]:
        del max_runtime_seconds
        with self._lock:
            self.verify()
            if not self.port_free(self.spec.port):
                raise OwnerStartupError(
                    f"Backend port {self.spec.host}:{self.spec.port} is already occupied",
                    owner_id="unlaunched",
                    run=self._state_dir / "runs" / "port-occupied",
                    process=None,
                    port=self.spec.port,
                )
            token = _acquire_file_lock(self._state_dir / "state" / "owner.lock")
            _release_file_lock(token)

            self._write_preset_atomic()
            owner_id = f"llamacpp-win-{uuid.uuid4().hex}"
            while owner_id == self._previous_owner_id:
                owner_id = f"llamacpp-win-{uuid.uuid4().hex}"
            run_dir = self._state_dir / "runs" / (time.strftime("%Y%m%d-%H%M%S") + "-" + owner_id[-8:])
            run_dir.mkdir(parents=True, exist_ok=True)

            cmd = self.spec.build_command()
            env = self.spec.build_env()
            proc = None
            job_box = None
            try:
                job_box = self._job_box_factory()
                proc = self._spawn_router(cmd, env, run_dir / "llama-server.log")
                proc_handle = getattr(proc, "_handle", None)
                if proc_handle is not None:
                    job_box.assign_process(int(proc_handle))
                created_ft = int(self._creation_filetime_fn(int(proc.pid)))
                owner_rec = {
                    "pid": int(proc.pid),
                    "created_filetime": created_ft,
                    "exe": str(self.spec.executable),
                }
                base_doc: dict[str, Any] = {
                    "owner_id": owner_id,
                    "run": str(run_dir),
                    "backend_kind": "llamacpp",
                    "model_id": self.spec.model_id,
                    "owner": owner_rec,
                    "port": int(self.spec.port),
                    "state": "starting",
                    "running": True,
                    "ready": False,
                    "loaded": False,
                    "cleanup_confirmed": False,
                    "processes": {"active": []},
                }
                self._save_owner_receipt(run_dir, base_doc)

                deadline = self._clock() + self.ready_timeout_s
                # 1. Wait for /health == ok
                health_ok = False
                while self._clock() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError(f"llama-server exited before /health ready (rc={proc.poll()})")
                    try:
                        hc, hb = self._http.get_json("/health")
                        if hc == 200 and hb.get("status") == "ok":
                            health_ok = True
                            break
                    except Exception:
                        pass
                    self._sleep(0.05)
                if not health_ok:
                    raise RuntimeError(f"Timed out waiting for llama-server /health within {self.ready_timeout_s}s")

                # 2. Trigger POST /models/load if unloaded
                mc, mb = self._http.get_json("/models")
                if mc != 200:
                    raise RuntimeError(f"GET /models failed during startup: HTTP {mc}")
                entry = _extract_model_entry(mb, self.spec.model_id)
                if entry is None:
                    raise RuntimeError(f"Configured model_id {self.spec.model_id!r} absent from GET /models")
                if _extract_model_status(entry) == "unloaded":
                    lc, lb = self._http.post_json(
                        "/models/load",
                        {"model": self.spec.model_id},
                        timeout_s=min(30.0, max(5.0, deadline - self._clock())),
                    )
                    if lc not in (200, 400):
                        raise RuntimeError(f"POST /models/load rejected ({lc}): {lb}")

                # 3. Poll GET /models until status.value == "loaded"
                loaded = False
                last_entry = entry
                while self._clock() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError(f"llama-server exited while loading {self.spec.model_id!r} (rc={proc.poll()})")
                    mc, mb = self._http.get_json("/models")
                    if mc == 200:
                        last_entry = _extract_model_entry(mb, self.spec.model_id)
                        st_obj = last_entry.get("status", {}) if isinstance(last_entry, Mapping) else {}
                        val = _extract_model_status(last_entry)
                        if val == "loaded":
                            loaded = True
                            break
                        if isinstance(st_obj, Mapping) and st_obj.get("failed") is True:
                            raise RuntimeError(f"Router failed to load {self.spec.model_id!r}: {st_obj}")
                    self._sleep(0.05)
                if not loaded:
                    raise RuntimeError(f"Timed out waiting for {self.spec.model_id!r} to reach loaded state: {last_entry}")

                self._job_box = job_box
                self._proc = proc
                self._previous_owner_id = owner_id
                base_doc["state"] = "ready"
                base_doc["ready"] = True
                base_doc["loaded"] = True
                base_doc["processes"] = {"active": self._active_child_records()}
                self._owner_state = base_doc
                self._save_owner_receipt(run_dir, base_doc)
                return deepcopy(base_doc)
            except Exception as exc:
                fail_doc = {
                    "owner_id": owner_id,
                    "run": str(run_dir),
                    "owner": {"pid": proc.pid if proc is not None else None},
                    "state": "failed",
                    "running": False,
                    "error": str(exc),
                }
                self._save_owner_receipt(run_dir, fail_doc)
                if job_box is not None:
                    try:
                        job_box.terminate(1)
                    except Exception:
                        pass
                    try:
                        job_box.close()
                    except Exception:
                        pass
                raise OwnerStartupError(str(exc), owner_id=owner_id, run=run_dir, process=proc, port=self.spec.port) from exc

    def stop_owner(self, expected: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            current = self.status()
            if identity(current) != identity(expected):
                raise RuntimeError("Owner changed before stop")
            all_records = [current["owner"], *current.get("processes", {}).get("active", [])]
            retained_total = len(all_records)

            # 1. Best-effort graceful Router Mode model unload first
            try:
                self._http.post_json(
                    "/models/unload?wait=1",
                    {"model": self.spec.model_id},
                    timeout_s=min(self.unload_timeout_s, 15.0),
                )
            except Exception:
                pass

            # 2. Terminate entire nested Win32 Job Object (router + all spawned workers)
            if self._job_box is not None:
                try:
                    self._job_box.terminate(0)
                finally:
                    self._job_box.close()
                    self._job_box = None
            elif self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()

            # 3. Wait for router process exit and port release
            wait_deadline = self._clock() + self.spec.shutdown_timeout_s
            if self._proc is not None:
                while self._proc.poll() is None and self._clock() < wait_deadline:
                    self._sleep(0.05)
                if self._proc.poll() is None:
                    self._proc.kill()
                    self._proc.wait(timeout=5.0)
            while not self.port_free(self.spec.port) and self._clock() < wait_deadline:
                self._sleep(0.05)

            port_now_free = self.port_free(self.spec.port)
            router_exited = self._proc is None or self._proc.poll() is not None
            cleanup_ok = bool(router_exited and port_now_free)
            stopped_doc = {
                "owner_id": current["owner_id"],
                "run": current["run"],
                "backend_kind": "llamacpp",
                "model_id": self.spec.model_id,
                "owner": dict(current["owner"]),
                "port": int(self.spec.port),
                "state": "stopped",
                "running": False,
                "ready": False,
                "loaded": False,
                "cleanup_confirmed": cleanup_ok,
                "server_exit_code": 0 if cleanup_ok else (self._proc.poll() if self._proc is not None else 1),
                "error": None if cleanup_ok else "Owned process or listener port did not clear cleanly",
                "processes": {
                    "active": [] if cleanup_ok else list(current.get("processes", {}).get("active", [])),
                    "retained_total": retained_total,
                    "confirmed_exits": retained_total if cleanup_ok else 0,
                },
            }
            self._proc = None
            self._owner_state = stopped_doc
            self._save_owner_receipt(Path(current["run"]), stopped_doc)
            return deepcopy(stopped_doc)

    def capacity(self) -> dict[str, Any]:
        host = checked_windows_host_sample(self._host_memory_fn())
        gpu = checked_windows_gpu_sample(self._gpu_memory_fn())
        return {
            "sampled_at": float(self._clock()),
            "complete": True,
            "available_ram_gib": float(host["available_ram_gib"]),
            "available_commit_gib": float(host["available_commit_gib"]),
            "available_vram_mib": float(gpu["free_bytes"]) / _MIB,
            "raw_host": dict(host),
            "raw_gpu": {
                "total_bytes": int(gpu["total_bytes"]),
                "used_bytes": int(gpu["used_bytes"]),
                "free_bytes": int(gpu["free_bytes"]),
            },
        }

    def load_plan_context(self) -> dict[str, Any]:
        """Return verified read-only planner inputs for `load_feasibility.preview()`."""
        self.verify()
        return {
            "config": {
                "backend_kind": "llamacpp",
                "model_id": self.spec.model_id,
                "memory_policy": {
                    "enabled": True,
                    "mode": "live",
                    "direct_io_moe_cache": self.spec.direct_io_moe_cache,
                    "moe_cache_mib": int(self.spec.moe_cache_mib),
                    "min_ram_headroom_gib": float(self.spec.min_ram_headroom_gib),
                    "overhead_ram_gib": float(self.spec.overhead_ram_gib),
                    "min_vram_mib": float(self.spec.min_vram_mib),
                },
            },
            "plan_startup_cache": plan_llamacpp_windows_startup,
            "checked_host_sample": checked_windows_host_sample,
            "checked_gpu_sample": checked_windows_gpu_sample,
        }

    def close(self) -> None:
        with self._lock:
            if self._job_box is not None:
                try:
                    self._job_box.close()
                finally:
                    self._job_box = None


class LlamaCppWindowsAdapter(ColdStartAdapter):
    """Drop-in `ColdStartAdapter` / `PersistentDesktopHost` native Windows `llama.cpp` adapter."""

    vram_elastic: bool = False

    def __init__(
        self,
        spec: LlamaCppWindowsLaunchSpec,
        *,
        job: Any,
        max_runtime_seconds: float = 900,
        driver: LlamaCppWindowsDriver | None = None,
        **driver_kwargs: Any,
    ) -> None:
        self.spec = spec
        resolved_driver = driver if driver is not None else LlamaCppWindowsDriver(spec, **driver_kwargs)
        super().__init__(_driver=resolved_driver, max_runtime_seconds=max_runtime_seconds, job=job)

    async def shrink_vram(self, target_mib: int) -> dict[str, Any]:
        """Fail closed: upstream `llama.cpp` does not support live elastic VRAM shrink."""
        raise LlamaCppWindowsUnsupportedOperationError(
            f"LlamaCppWindowsAdapter does not support live Tier-1 elastic VRAM shrink "
            f"(requested {target_mib} MiB); use Tier-2 Router Mode unload/park via stop()."
        )

    async def restore_vram(self, target_mib: int = 0) -> dict[str, Any]:
        """Fail closed: upstream `llama.cpp` does not support live elastic VRAM restore."""
        raise LlamaCppWindowsUnsupportedOperationError(
            f"LlamaCppWindowsAdapter does not support live Tier-1 elastic VRAM restore "
            f"(requested {target_mib} MiB); use Tier-2 Router Mode reload via start()."
        )


class LlamaCppWindowsHost(PersistentDesktopHost):
    """Persistent Windows desktop host backed by `LlamaCppWindowsAdapter` (`backend_kind='llamacpp'`).

    Inherits `PersistentDesktopHost`'s cold-parked lifecycle, `LoadAwareController`
    feasibility preview, durable `DemandRegistry` polling, foreground contention
    parking, and clean shutdown without modifying the frozen Strata-only guard in
    `DesktopHost.__init__`.
    """

    def __init__(
        self,
        gateway_config: Config,
        run: Path,
        policy: Any,
        *,
        demand: DemandRegistry,
        restore_requirements: Any,
        adapter: LlamaCppWindowsAdapter,
        reader: Any,
        job: Any,
        max_runtime_seconds: float | None = None,
        idle_grace_s: float = 30.0,
        demand_max_age_s: float = 1.0,
        _runner_factory: Any = web.AppRunner,
        _site_factory: Any = web.TCPSite,
        runtime_timing: bool = False,
    ) -> None:
        if type(demand) is not DemandRegistry or not isinstance(adapter, LlamaCppWindowsAdapter):
            raise TypeError("Explicit canonical DemandRegistry and LlamaCppWindowsAdapter required")
        if job is None or reader is None or adapter.job is not job:
            raise ValueError("One explicit containing job and activity reader required")
        if adapter.max_runtime_seconds != max_runtime_seconds:
            raise ValueError("Native owner and service lifetime policy must match")
        if max_runtime_seconds is not None and (
            type(max_runtime_seconds) not in (int, float)
            or not math.isfinite(float(max_runtime_seconds))
            or not 60 <= float(max_runtime_seconds) <= 3600
        ):
            raise ValueError("Dedicated host runtime must be 60 through 3600 seconds")

        gateway_config.validate()
        expected_backend_url = f"http://{_url_host(adapter.spec.host)}:{adapter.spec.port}/v1"
        if (
            not _is_loopback_host(gateway_config.host)
            or gateway_config.backend_kind != "llamacpp"
            or gateway_config.backend_url != expected_backend_url
            or gateway_config.port == adapter.spec.port
        ):
            raise ValueError(
                f"LlamaCppWindowsHost requires loopback gateway with backend_kind='llamacpp', "
                f"backend_url={expected_backend_url!r}, and distinct gateway port"
            )
        run_path = Path(run).absolute()
        if run_path.exists() or not run_path.parent.is_dir() or run_path.parent.resolve() != run_path.parent:
            raise ValueError("Use a new run directory under an existing non-redirected parent")

        controller = LoadAwareController(
            adapter,
            policy,
            demand=demand,
            restore_requirements=restore_requirements,
            idle_grace_s=idle_grace_s,
            demand_max_age_s=demand_max_age_s,
        )
        self.config = gateway_config
        self.owner_config = {
            "backend_kind": "llamacpp",
            "model_id": adapter.spec.model_id,
            "port": adapter.spec.port,
        }
        self.run = run_path
        self.max_runtime = max_runtime_seconds
        self.adapter = adapter
        self.controller = controller
        self.app = create_app(gateway_config, capacity=self.controller, runtime_timing=runtime_timing)
        self.gateway = self.app[GATEWAY]
        self.controller.bind_scheduler(self.gateway.scheduler)
        if runtime_timing:
            self.controller.on_verified_owner = self.gateway.activate_runtime
        self.job = job
        self.reader = reader
        self.runner = None
        self.site = None
        self.activity_thread = None
        self.activity_stop = threading.Event()
        self.watchdog_done = threading.Event()
        self.activity = None
        self.activity_error = None
        self.drive_task = None
        self.closing = False
        self.closed = False
        self.started_owner = False
        self.startup_exception = None
        self.started_at = None
        self.close_result = None
        self.phase = "created"
        self._close_lock = asyncio.Lock()
        self.demand_task = None
        self.setup_task = None
        self.demand_error = None
        self.primary_error = None
        self.cleanup_error = None
        self._close_work = None
        self._runner_factory = _runner_factory
        self._site_factory = _site_factory


__all__ = [
    "DEFAULT_WINDOWS_LLAMACPP_HOST",
    "DEFAULT_WINDOWS_LLAMACPP_PORT",
    "DEFAULT_WINDOWS_MODEL_ID",
    "DEFAULT_WINDOWS_MOE_CACHE_MIB",
    "LlamaCppWindowsAdapter",
    "LlamaCppWindowsConfigError",
    "LlamaCppWindowsDriver",
    "LlamaCppWindowsError",
    "LlamaCppWindowsHost",
    "LlamaCppWindowsLaunchSpec",
    "LlamaCppWindowsUnsupportedOperationError",
    "WindowsJobBox",
    "WindowsProcessHandle",
    "build_windows_llamacpp_spec",
    "checked_windows_gpu_sample",
    "checked_windows_host_sample",
    "is_windows_port_free",
    "plan_llamacpp_windows_startup",
    "query_windows_process_creation_filetime",
    "read_windows_gpu_memory",
    "read_windows_host_memory",
]
