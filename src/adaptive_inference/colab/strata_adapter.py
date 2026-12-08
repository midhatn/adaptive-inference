# SPDX-License-Identifier: Apache-2.0
"""Strata v0.2.29 Linux adapter, container RAM reader, IQ3_S validator, and Tier-1 VRAM shrink.

Adapts Strata's cgroup v2 memory accounting (`strata_control/cgroup_memory.py`),
`--owner-fd` pipe ownership (`serve/owner_guard.py`), HMAC launch attestation
(`serve/launch_identity.py`), and `POST /v1/vram` elastic cache shrink behind
the `HandoffController` async contract while keeping Tier-1 VRAM shrink strictly
separate from Tier-2 full drain/stop/PGID-verified release.

All Linux OS probes (`/proc/meminfo`, `/sys/fs/cgroup`, `PosixOps`, `LinuxNvmlReader`,
HTTP client, pipes) accept clean dependency injection for cross-platform unit tests.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import hmac
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, Callable, Sequence
import uuid

from aiohttp import ClientError, ClientSession, ClientTimeout

from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlDeviceSnapshot
from adaptive_inference.colab.posix_process import (
    PosixJob,
    PosixOps,
    PosixProcessHandle,
    is_port_free,
)

_KIB = 1024
_MIB = 1024 * 1024
_GIB = 1024 * 1024 * 1024

DEFAULT_STRATA_HOST = "127.0.0.1"
DEFAULT_STRATA_PORT = 18098
REQUIRED_MAX_CONTEXT = 65536
REQUIRED_MAX_TOKENS = 10923
REQUIRED_REASONING_EFFORT = "high"
REQUIRED_REASONING_BUDGET_TOKENS = 8192
REQUIRED_IQ3S_PACK_FILES = (
    "dense.bin",
    "index.txt",
    "native_experts.txt",
    "conversions.json",
)
REQUIRED_IQ3S_PACK_DIRS = ("tokenizer",)


class StrataAdapterError(RuntimeError):
    """Base error for Strata Linux adapter operations."""


class StrataConfigError(StrataAdapterError):
    """Raised when Strata config, quality settings, or IQ3_S pack assets are invalid."""


class StrataAttestationError(StrataAdapterError):
    """Raised when Strata HMAC launch attestation or instance binding fails."""


class StrataStartupError(StrataAdapterError):
    """Raised when Strata fails to start or reach verified ready state."""


class StrataReleaseError(StrataAdapterError):
    """Raised when Strata PGID or port release cannot be proved."""


class StrataVramError(StrataAdapterError):
    """Raised when Tier-1 elastic VRAM shrink/restore cannot be safely applied or verified."""


@dataclass(frozen=True, slots=True)
class ContainerMemorySnapshot:
    """Container-aware Linux RAM & commit headroom snapshot."""

    host_mem_total_bytes: int
    host_mem_available_bytes: int
    swap_total_bytes: int
    swap_free_bytes: int
    swapless: bool
    cgroup_current_bytes: int | None
    cgroup_limit_bytes: int | None
    cgroup_reclaimable_bytes: int | None
    cgroup_available_bytes: int | None
    effective_available_bytes: int
    available_ram_gib: float
    available_commit_gib: float
    sampled_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "host_mem_total_bytes": self.host_mem_total_bytes,
            "host_mem_available_bytes": self.host_mem_available_bytes,
            "swap_total_bytes": self.swap_total_bytes,
            "swap_free_bytes": self.swap_free_bytes,
            "swapless": self.swapless,
            "cgroup_current_bytes": self.cgroup_current_bytes,
            "cgroup_limit_bytes": self.cgroup_limit_bytes,
            "cgroup_reclaimable_bytes": self.cgroup_reclaimable_bytes,
            "cgroup_available_bytes": self.cgroup_available_bytes,
            "effective_available_bytes": self.effective_available_bytes,
            "available_ram_gib": self.available_ram_gib,
            "available_commit_gib": self.available_commit_gib,
            "sampled_at": self.sampled_at,
        }


def parse_proc_meminfo(raw: str) -> dict[str, int]:
    """Parse `/proc/meminfo` fields into byte counts."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("/proc/meminfo payload must be non-empty text")
    values: dict[str, int] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            num = int(parts[0])
        except ValueError:
            continue
        unit = parts[1].lower() if len(parts) > 1 else "b"
        if unit == "kb":
            num *= _KIB
        elif unit == "mb":
            num *= _MIB
        elif unit == "gb":
            num *= _GIB
        values[key.strip()] = num
    if "MemTotal" not in values:
        raise ValueError("/proc/meminfo missing MemTotal")
    if "MemAvailable" not in values:
        fallback = values.get("MemFree", 0) + values.get("Buffers", 0) + values.get("Cached", 0)
        values["MemAvailable"] = fallback
    return values


def _parse_cgroup_limit(raw: str) -> int | None:
    text = raw.strip()
    if not text or text == "max":
        return None
    val = int(text)
    if val < 0:
        raise ValueError(f"Invalid cgroup limit {raw!r}")
    return val


def _parse_cgroup_memory_stat(raw: str) -> dict[str, int]:
    stats: dict[str, int] = {}
    for line in raw.splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            try:
                stats[parts[0]] = int(parts[1])
            except ValueError:
                continue
    return stats


def _resolve_self_cgroup_dir(
    *,
    proc_self_cgroup_path: Path,
    cgroup_root: Path,
) -> Path | None:
    if not proc_self_cgroup_path.is_file() or not cgroup_root.is_dir():
        return None
    rel = None
    for line in proc_self_cgroup_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split(":", 2)
        if len(parts) == 3 and parts[0] == "0" and parts[1] == "":
            rel = parts[2].strip()
            break
    if not rel or rel == "/":
        return cgroup_root
    root_resolved = cgroup_root.resolve()
    candidate = (root_resolved / rel.lstrip("/")).resolve()
    if candidate.is_relative_to(root_resolved) and (candidate / "memory.current").is_file():
        return candidate
    return cgroup_root if (cgroup_root / "memory.current").is_file() else None


def read_cgroup_v2_memory(cgroup_dir: Path | str) -> dict[str, int | None]:
    """Read cgroup v2 memory.max, memory.high, memory.current, and memory.stat."""
    root = Path(cgroup_dir)
    if not root.is_dir():
        return {
            "limit_bytes": None,
            "current_bytes": None,
            "reclaimable_bytes": None,
            "available_bytes": None,
        }
    current_file = root / "memory.current"
    if not current_file.is_file():
        return {
            "limit_bytes": None,
            "current_bytes": None,
            "reclaimable_bytes": None,
            "available_bytes": None,
        }
    current_bytes = int(current_file.read_text(encoding="utf-8").strip())
    limits: list[int] = []
    for name in ("memory.max", "memory.high"):
        p = root / name
        if p.is_file():
            lim = _parse_cgroup_limit(p.read_text(encoding="utf-8"))
            if lim is not None:
                limits.append(lim)
    limit_bytes = min(limits) if limits else None

    stat_file = root / "memory.stat"
    reclaimable_bytes = 0
    if stat_file.is_file():
        stat = _parse_cgroup_memory_stat(stat_file.read_text(encoding="utf-8", errors="replace"))
        reclaimable_bytes = max(
            0,
            stat.get("active_file", 0)
            + stat.get("inactive_file", 0)
            - stat.get("dirty", 0)
            - stat.get("writeback", 0),
        )
    effective_used = max(0, current_bytes - reclaimable_bytes)
    available_bytes = max(0, limit_bytes - effective_used) if limit_bytes is not None else None
    return {
        "limit_bytes": limit_bytes,
        "current_bytes": current_bytes,
        "reclaimable_bytes": reclaimable_bytes,
        "available_bytes": available_bytes,
    }


def read_container_memory(
    *,
    proc_meminfo_path: Path | str = Path("/proc/meminfo"),
    cgroup_dir: Path | str | None = None,
    proc_self_cgroup_path: Path | str = Path("/proc/self/cgroup"),
    cgroup_root: Path | str = Path("/sys/fs/cgroup"),
    clock: Callable[[], float] = time.monotonic,
) -> ContainerMemorySnapshot:
    """Read container-aware available RAM and commit headroom.

    Adapts Strata's `cgroup_memory.py` accounting: cgroup v2 `memory.max` /
    `memory.high` minus `(memory.current - reclaimable_file_cache)`, bounded by
    `/proc/meminfo` `MemAvailable`. When `SwapTotal == 0`, `available_commit_gib`
    equals `available_ram_gib`.
    """
    mem_path = Path(proc_meminfo_path)
    meminfo = parse_proc_meminfo(mem_path.read_text(encoding="utf-8", errors="replace"))

    resolved_cg: Path | None
    if cgroup_dir is not None:
        resolved_cg = Path(cgroup_dir)
    else:
        resolved_cg = _resolve_self_cgroup_dir(
            proc_self_cgroup_path=Path(proc_self_cgroup_path),
            cgroup_root=Path(cgroup_root),
        )

    cg = (
        read_cgroup_v2_memory(resolved_cg)
        if resolved_cg is not None
        else {
            "limit_bytes": None,
            "current_bytes": None,
            "reclaimable_bytes": None,
            "available_bytes": None,
        }
    )

    host_avail = max(0, meminfo["MemAvailable"])
    cg_avail = cg["available_bytes"]
    effective_avail = min(host_avail, cg_avail) if cg_avail is not None else host_avail

    swap_total = max(0, meminfo.get("SwapTotal", 0))
    swap_free = max(0, meminfo.get("SwapFree", 0))
    swapless = swap_total == 0

    available_ram_gib = effective_avail / _GIB
    if swapless:
        available_commit_gib = available_ram_gib
    else:
        available_commit_gib = (effective_avail + swap_free) / _GIB

    return ContainerMemorySnapshot(
        host_mem_total_bytes=meminfo["MemTotal"],
        host_mem_available_bytes=host_avail,
        swap_total_bytes=swap_total,
        swap_free_bytes=swap_free,
        swapless=swapless,
        cgroup_current_bytes=cg["current_bytes"],
        cgroup_limit_bytes=cg["limit_bytes"],
        cgroup_reclaimable_bytes=cg["reclaimable_bytes"],
        cgroup_available_bytes=cg_avail,
        effective_available_bytes=effective_avail,
        available_ram_gib=available_ram_gib,
        available_commit_gib=available_commit_gib,
        sampled_at=float(clock()),
    )


def _arg_value(args: Sequence[Any], flag: str) -> str | None:
    str_args = [str(a) for a in args]
    for idx, tok in enumerate(str_args):
        if tok == flag and idx + 1 < len(str_args):
            return str_args[idx + 1]
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1]
    return None


def _has_flag(args: Sequence[Any], flag: str) -> bool:
    str_args = [str(a) for a in args]
    return any(tok == flag or tok.startswith(flag + "=") for tok in str_args)


def validate_iq3s_pack(pack_dir: Path | str) -> dict[str, Any]:
    """Validate completeness of a Strata IQ3_S pack directory."""
    root = Path(pack_dir)
    if not root.is_dir():
        raise StrataConfigError(f"IQ3_S pack directory does not exist: {root}")

    missing: list[str] = []
    empty: list[str] = []
    file_sizes: dict[str, int] = {}

    for name in REQUIRED_IQ3S_PACK_FILES:
        path = root / name
        if not path.is_file():
            missing.append(name)
        else:
            size = path.stat().st_size
            if size <= 0:
                empty.append(name)
            file_sizes[name] = size

    for dname in REQUIRED_IQ3S_PACK_DIRS:
        sub = root / dname
        if not sub.is_dir():
            missing.append(dname + "/")
        else:
            tok_files = [p for p in sub.iterdir() if p.is_file()]
            if not tok_files:
                empty.append(dname + "/")

    if missing or empty:
        parts = []
        if missing:
            parts.append("missing=" + ",".join(missing))
        if empty:
            parts.append("empty=" + ",".join(empty))
        raise StrataConfigError(f"Incomplete IQ3_S pack at {root}: {'; '.join(parts)}")

    try:
        conversions = json.loads((root / "conversions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StrataConfigError(f"Invalid IQ3_S conversions.json at {root}: {exc}") from exc
    if not isinstance(conversions, (dict, list)):
        raise StrataConfigError(f"Malformed IQ3_S conversions.json at {root}")

    return {
        "pack_dir": str(root),
        "files": file_sizes,
        "tokenizer_files": len([p for p in (root / "tokenizer").iterdir() if p.is_file()]),
    }


def validate_strata_assets(
    *,
    pack_dir: Path | str | None = None,
    model_shards: Sequence[Path | str] = (),
    mmproj_path: Path | str | None = None,
    require_mmproj: bool = False,
) -> dict[str, Any]:
    """Verify IQ3_S pack, GGUF shard files, and optional BF16 mmproj presence."""
    pack_info = validate_iq3s_pack(pack_dir) if pack_dir is not None else None
    verified_shards: list[str] = []
    for shard in model_shards:
        p = Path(shard)
        if not p.is_file() or p.stat().st_size <= 0:
            raise StrataConfigError(f"Required IQ3_S model shard missing or empty: {p}")
        verified_shards.append(str(p))

    verified_mmproj: str | None = None
    if mmproj_path is not None:
        mp = Path(mmproj_path)
        if not mp.is_file() or mp.stat().st_size <= 0:
            raise StrataConfigError(f"Required mmproj artifact missing or empty: {mp}")
        verified_mmproj = str(mp)
    elif require_mmproj:
        raise StrataConfigError("Vision mmproj path is required but missing")

    return {
        "pack": pack_info,
        "model_shards": verified_shards,
        "mmproj": verified_mmproj,
    }


def validate_strata_handoff_config(
    config: dict[str, Any],
    *,
    require_low_ram_flags: bool = False,
    check_assets: bool = False,
) -> dict[str, Any]:
    """Validate Strata v0.2.29 handoff config, idle_unload_s=0, and IQ3_S quality contract."""
    if not isinstance(config, dict):
        raise StrataConfigError("Strata configuration must be a JSON object")

    idle = config.get("idle_unload_s")
    if type(idle) is not int or idle != 0:
        raise StrataConfigError(
            "Handoff owner must disable its independent native idle timer (idle_unload_s=0)"
        )

    args = config.get("args", [])
    if not isinstance(args, list) or any(not isinstance(a, (str, int, float)) for a in args):
        raise StrataConfigError("Strata config 'args' must be a list of CLI arguments")

    arg_ctx = _arg_value(args, "--max-context")
    cfg_ctx = config.get("max_context")
    if cfg_ctx is not None:
        if type(cfg_ctx) is not int or cfg_ctx != REQUIRED_MAX_CONTEXT:
            raise StrataConfigError(f"max_context must remain {REQUIRED_MAX_CONTEXT}")
    if arg_ctx is not None:
        if arg_ctx != str(REQUIRED_MAX_CONTEXT):
            raise StrataConfigError(f"--max-context must remain {REQUIRED_MAX_CONTEXT}")
    if cfg_ctx is None and arg_ctx is None:
        raise StrataConfigError(f"Strata config must declare max_context={REQUIRED_MAX_CONTEXT}")

    max_tokens = config.get("max_tokens")
    sampling = config.get("sampling")
    if max_tokens is None and isinstance(sampling, dict):
        max_tokens = sampling.get("max_tokens")
    if type(max_tokens) is not int or max_tokens != REQUIRED_MAX_TOKENS:
        raise StrataConfigError(f"max_tokens must remain {REQUIRED_MAX_TOKENS}")

    effort = config.get("reasoning_effort")
    if effort != REQUIRED_REASONING_EFFORT:
        raise StrataConfigError(f"reasoning_effort must remain {REQUIRED_REASONING_EFFORT!r}")

    budget_tokens = config.get("reasoning_budget_tokens")
    if type(budget_tokens) is not int or budget_tokens != REQUIRED_REASONING_BUDGET_TOKENS:
        raise StrataConfigError(
            f"reasoning_budget_tokens must remain {REQUIRED_REASONING_BUDGET_TOKENS}"
        )

    if isinstance(sampling, dict) and "experimental_speed_projection" in sampling:
        proj = sampling["experimental_speed_projection"]
    else:
        proj = config.get("experimental_speed_projection")
    if proj is not False:
        raise StrataConfigError("experimental_speed_projection must remain False")

    ple_io = _arg_value(args, "--ple-io") or config.get("ple_io")
    if require_low_ram_flags and ple_io != "direct":
        raise StrataConfigError("Low-RAM T4 mode requires --ple-io direct")

    vram_elastic = bool(config.get("vram_elastic", False) or _has_flag(args, "--vram-elastic"))

    assets_info: dict[str, Any] | None = None
    if check_assets:
        pack_dir = config.get("pack_dir") or _arg_value(args, "--pack")
        shards: list[str] = []
        for flag in ("--native", "--ple-gguf"):
            val = _arg_value(args, flag)
            if val:
                shards.append(val)
        for extra in config.get("model_shards", ()):
            if extra and str(extra) not in shards:
                shards.append(str(extra))
        vision = config.get("vision") if isinstance(config.get("vision"), dict) else {}
        mmproj = config.get("mmproj") or vision.get("mmproj")
        assets_info = validate_strata_assets(
            pack_dir=pack_dir,
            model_shards=shards,
            mmproj_path=mmproj,
            require_mmproj=bool(vision or _has_flag(args, "--vision")),
        )

    return {
        "idle_unload_s": 0,
        "max_context": REQUIRED_MAX_CONTEXT,
        "max_tokens": REQUIRED_MAX_TOKENS,
        "reasoning_effort": REQUIRED_REASONING_EFFORT,
        "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
        "experimental_speed_projection": False,
        "ple_io": ple_io,
        "vram_elastic": vram_elastic,
        "assets": assets_info,
    }


def load_strata_attestation_fn(strata_control_dir: Path | str | None = None) -> Callable[[bytes, bytes, Sequence[str]], str] | None:
    """Optionally load upstream `serve.launch_identity.attestation` from Strata checkout."""
    if strata_control_dir is None:
        return None
    target = Path(strata_control_dir) / "serve" / "launch_identity.py"
    if not target.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_adaptive_strata_launch_identity", target)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fn = getattr(module, "attestation", None)
    return fn if callable(fn) else None


def compute_launch_attestation(
    key: bytes,
    config_bytes: bytes,
    args: Sequence[str],
) -> str:
    """Compute HMAC-SHA256 launch attestation matching `serve/launch_identity.py`."""
    if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
        raise ValueError("Attestation key must be at least 16 bytes")
    if not isinstance(config_bytes, (bytes, bytearray)):
        raise TypeError("config_bytes must be bytes")
    cfg_bytes = bytes(config_bytes)
    argv_bytes = json.dumps(
        [str(a) for a in args],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    message = (
        b"strata-owned-launch-v1\x00"
        + len(cfg_bytes).to_bytes(8, "big")
        + cfg_bytes
        + len(argv_bytes).to_bytes(8, "big")
        + argv_bytes
    )
    mac = hmac.new(bytes(key), message, hashlib.sha256)
    return mac.hexdigest()


def verify_launch_attestation(telemetry: dict[str, Any], expected_attestation: str) -> None:
    """Verify `GET /v1/telemetry` `instance.launch_attestation` using constant-time compare."""
    if not isinstance(telemetry, dict):
        raise StrataAttestationError("Telemetry payload must be a JSON object")
    instance = telemetry.get("instance")
    if not isinstance(instance, dict):
        raise StrataAttestationError("Telemetry missing instance object")
    actual = instance.get("launch_attestation")
    if not isinstance(actual, str) or not actual:
        raise StrataAttestationError("Telemetry missing instance.launch_attestation")
    if not isinstance(expected_attestation, str) or not expected_attestation:
        raise StrataAttestationError("Expected launch attestation is empty")
    try:
        actual_bytes = actual.encode("ascii")
        expected_bytes = expected_attestation.encode("ascii")
    except UnicodeEncodeError as exc:
        raise StrataAttestationError("Launch attestation must be an ASCII hex string") from exc
    if not hmac.compare_digest(actual_bytes, expected_bytes):
        raise StrataAttestationError(
            "Live Strata configuration/arguments do not match owned launch attestation"
        )


@dataclass(frozen=True)
class StrataLaunchSpec:
    """Immutable launch specification for Strata v0.2.29 on Linux/Colab."""

    executable: str
    config_path: Path
    ready_file: Path
    host: str = DEFAULT_STRATA_HOST
    port: int = DEFAULT_STRATA_PORT
    shutdown_timeout_s: float = 30.0
    profile: str | None = None
    mode: str = "serve_module"  # "serve_module" | "strata_cli" | "strata_py"
    vram_elastic: bool = False
    vram_segment_mib: int = 512
    low_ram_t4: bool = False
    use_owner_fd: bool = True
    cwd: Path | None = None
    env: dict[str, str] = field(default_factory=dict)
    extra_args: tuple[str, ...] = ()
    memory_limit_bytes: int | None = None
    strata_control_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.mode not in ("serve_module", "strata_cli", "strata_py"):
            raise ValueError(f"Unsupported Strata launch mode: {self.mode!r}")
        if not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ValueError(f"Invalid Strata port: {self.port!r}")
        if isinstance(self.shutdown_timeout_s, bool) or not math.isfinite(self.shutdown_timeout_s) or self.shutdown_timeout_s <= 0:
            raise ValueError("shutdown_timeout_s must be positive")
        if self.vram_segment_mib <= 0:
            raise ValueError("vram_segment_mib must be positive")

    def build_server_args(self, *, owner_fd: int | None = None) -> list[str]:
        """Build CLI arguments following `strata serve` / `serve.server` contracts."""
        args: list[str] = []
        if self.mode == "strata_cli":
            args.append("serve")
            if self.profile:
                args.extend(["--profile", self.profile])
            args.extend(["--config", str(self.config_path)])
        elif self.mode == "strata_py":
            args.extend(["serve", "--config", str(self.config_path)])
        else:
            args.extend(["--engine", "strata", "--config", str(self.config_path)])

        args.extend([
            "--host", self.host,
            "--port", str(self.port),
            "--ready-file", str(self.ready_file),
            "--shutdown-timeout", str(int(self.shutdown_timeout_s)),
        ])
        if self.use_owner_fd and owner_fd is not None:
            args.extend(["--owner-fd", str(owner_fd)])
        # --vram-elastic, --vram-segment-mib, and --ple-io are strata_cli wrapper flags;
        # serve_module (`python -m serve.server`) and strata_py (`strata.py serve`)
        # read them from config_path["args"] and bind config bytes via launch_identity.
        if self.mode == "strata_cli":
            if self.vram_elastic:
                args.append("--vram-elastic")
                if "--vram-segment-mib" not in self.extra_args:
                    args.extend(["--vram-segment-mib", str(self.vram_segment_mib)])
            if self.low_ram_t4 and "--ple-io" not in self.extra_args:
                args.extend(["--ple-io", "direct"])
        args.extend(str(a) for a in self.extra_args)
        return args

    def build_command(self, *, owner_fd: int | None = None) -> tuple[list[str], list[str]]:
        """Return `(full_command, attested_args)`."""
        server_args = self.build_server_args(owner_fd=owner_fd)
        if self.mode == "serve_module":
            full_command = [self.executable, "-B", "-m", "serve.server", *server_args]
        elif self.mode == "strata_py":
            full_command = [
                self.executable,
                str(Path(self.strata_control_dir or ".") / "strata.py"),
                *server_args,
            ]
        else:
            full_command = [self.executable, *server_args]
        return full_command, list(server_args)


class _DefaultHttpClient:
    """Async aiohttp client helper for Strata loopback endpoints."""

    def __init__(self, base_url: str, *, timeout_s: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    async def get_json(self, path: str) -> tuple[int, dict[str, Any]]:
        timeout = ClientTimeout(total=self._timeout_s)
        async with ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.get(self._base_url + path, allow_redirects=False) as resp:
                data = await resp.json(content_type=None)
                return resp.status, data

    async def post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout_s: float | None = None,
    ) -> tuple[int, dict[str, Any]]:
        effective_timeout = self._timeout_s if timeout_s is None else float(timeout_s)
        timeout = ClientTimeout(total=effective_timeout)
        async with ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(self._base_url + path, json=payload, allow_redirects=False) as resp:
                data = await resp.json(content_type=None)
                return resp.status, data


class StrataLinuxAdapter:
    """Async Strata v0.2.29 adapter implementing the `HandoffController` contract.

    Provides:
    - `status()`, `stop(expected_identity)`, `fresh_capacity()`, `start()`, `prepare_parked()`
    - `shrink_vram(reserve_mib, *, device=None)` and `restore_vram(*, device=None)`
      as explicit Tier-1 elastic VRAM helpers strictly separated from Tier-2 `stop()`.
    """

    def __init__(
        self,
        launch_spec: StrataLaunchSpec,
        *,
        job: PosixJob | None = None,
        posix_ops: PosixOps | None = None,
        nvml_reader: LinuxNvmlReader | None = None,
        nvml_factory: Callable[[], LinuxNvmlReader] | None = None,
        device_index: int = 0,
        http_client: Any = None,
        memory_reader: Callable[[], ContainerMemorySnapshot | dict[str, Any]] | None = None,
        proc_meminfo_path: Path | str = Path("/proc/meminfo"),
        cgroup_dir: Path | str | None = None,
        port_free_fn: Callable[[int, str], bool] | None = None,
        scheduler_probe: Callable[[], dict[str, Any]] | None = None,
        attestation_fn: Callable[[bytes, bytes, Sequence[str]], str] | None = None,
        pipe_fn: Callable[[], tuple[int, int]] | None = None,
        close_fd_fn: Callable[[int], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        async_sleep: Callable[[float], Any] = asyncio.sleep,
        ready_timeout_s: float = 120.0,
        vram_timeout_s: float = 30.0,
        require_low_ram_flags: bool | None = None,
        check_assets_on_start: bool = True,
        state_dir: Path | str | None = None,
    ) -> None:
        self.spec = launch_spec
        self._ops = posix_ops or (job._ops if job is not None else PosixOps())
        self.job = job or PosixJob("strata-linux-owner", ops=self._ops, cleanup_on_exit=False)
        self._nvml_reader = nvml_reader
        self._nvml_factory = nvml_factory
        self._owns_nvml = False
        self.device_index = int(device_index)
        self._http = http_client or _DefaultHttpClient(
            f"http://{launch_spec.host}:{launch_spec.port}"
        )
        self._proc_meminfo_path = Path(proc_meminfo_path)
        self._cgroup_dir = Path(cgroup_dir) if cgroup_dir is not None else None
        self._memory_reader = memory_reader
        self._port_free_fn = port_free_fn or is_port_free
        self._scheduler_probe = scheduler_probe
        self._attestation_fn = (
            attestation_fn
            or load_strata_attestation_fn(launch_spec.strata_control_dir)
            or compute_launch_attestation
        )
        self._pipe_fn = pipe_fn or os.pipe
        self._close_fd_fn = close_fd_fn or self._ops.close_fd
        self._clock = clock
        self._async_sleep = async_sleep
        self.ready_timeout_s = float(ready_timeout_s)
        if (
            isinstance(vram_timeout_s, bool)
            or not math.isfinite(float(vram_timeout_s))
            or float(vram_timeout_s) <= 0
        ):
            raise ValueError("vram_timeout_s must be positive")
        self.vram_timeout_s = float(vram_timeout_s)
        self.require_low_ram_flags = (
            launch_spec.low_ram_t4 if require_low_ram_flags is None else bool(require_low_ram_flags)
        )
        self.check_assets_on_start = bool(check_assets_on_start)
        self.state_dir = Path(state_dir) if state_dir is not None else None

        self._lock = asyncio.Lock()
        self._pgid_lock = threading.Lock()
        self._tracked_descendant_pgids: set[int] = set()
        self._startup_barrier_held = False
        self._cold_prepared = False
        self._handle: PosixProcessHandle | None = None
        self._owner_fd_write: int | None = None
        self._current_identity: dict[str, Any] | None = None
        self._expected_attestation: str | None = None
        self._previous_owner_id: str | None = None
        self._released_proof: dict[str, Any] | None = None
        self._startup_failure: Exception | None = None
        self._last_vram_shrink: dict[str, Any] | None = None

    def bind_scheduler_probe(self, probe: Callable[[], dict[str, Any]]) -> None:
        """Bind a gateway scheduler probe so Tier-1 VRAM shrink checks FIFO idleness."""
        self._scheduler_probe = probe

    def owned_pgids(self) -> set[int]:
        """Return live PGIDs owned by this adapter (server handle + descendant engine PGIDs)."""
        pgids = set(self.job.owned_pgids())
        with self._pgid_lock:
            if self._handle is not None:
                for desc_pgid in self._tracked_descendant_pgids:
                    if desc_pgid not in pgids and self.job._is_descendant_pgid_live(desc_pgid):
                        if self._ops.list_pgid_pids(desc_pgid):
                            pgids.add(desc_pgid)
            self._tracked_descendant_pgids.update(pgids)
        return pgids

    def _get_nvml_reader(self) -> LinuxNvmlReader:
        if self._nvml_reader is not None:
            return self._nvml_reader
        if self._nvml_factory is not None:
            self._nvml_reader = self._nvml_factory()
        else:
            self._nvml_reader = LinuxNvmlReader(clock=self._clock)
        self._owns_nvml = True
        return self._nvml_reader

    def _read_config_bytes(self) -> tuple[bytes, dict[str, Any]]:
        cfg_path = Path(self.spec.config_path)
        if not cfg_path.is_file():
            raise StrataConfigError(f"Strata config file does not exist: {cfg_path}")
        raw_bytes = cfg_path.read_bytes()
        try:
            parsed = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise StrataConfigError(f"Strata config is not valid JSON: {exc}") from exc
        return raw_bytes, parsed

    def validate_config(self) -> tuple[bytes, dict[str, Any], dict[str, Any]]:
        """Read and validate Strata config, quality contract, and optional IQ3_S assets."""
        raw_bytes, parsed = self._read_config_bytes()
        summary = validate_strata_handoff_config(
            parsed,
            require_low_ram_flags=self.require_low_ram_flags,
            check_assets=self.check_assets_on_start,
        )
        return raw_bytes, parsed, summary

    def _persist_owner_record(self, record: dict[str, Any]) -> None:
        if self.state_dir is None:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self.state_dir / "runtime-owner.json"
        tmp = self.state_dir / f".runtime-owner.{uuid.uuid4().hex}.tmp"
        payload = json.dumps(record, indent=2, sort_keys=True) + "\n"
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)

    def _close_owner_fd_write(self) -> None:
        if self._owner_fd_write is not None:
            fd = self._owner_fd_write
            self._owner_fd_write = None
            try:
                self._close_fd_fn(fd)
            except OSError:
                pass

    def _check_port_free(self) -> bool:
        return bool(self._port_free_fn(self.spec.port, self.spec.host))

    async def _probe_live_http(self, expected_attestation: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        t_status, telemetry = await self._http.get_json("/v1/telemetry")
        if t_status != 200 or not isinstance(telemetry, dict):
            raise StrataStartupError(f"GET /v1/telemetry returned HTTP {t_status}")
        if expected_attestation is not None:
            verify_launch_attestation(telemetry, expected_attestation)
        s_status, live_status = await self._http.get_json("/v1/status")
        if s_status != 200 or not isinstance(live_status, dict):
            raise StrataStartupError(f"GET /v1/status returned HTTP {s_status}")
        return telemetry, live_status

    async def prepare_parked(self) -> dict[str, Any]:
        """Verify cold parked state without launching Strata (HandoffController contract)."""
        async with self._lock:
            if self._startup_failure is not None:
                raise self._startup_failure
            if self._handle is not None and self._handle.poll() is None:
                raise StrataAdapterError("Cannot cold-park while an owned Strata process is alive")
            if self.job.active_pids():
                raise StrataAdapterError("Containing PosixJob is not empty")
            self.validate_config()
            if not self._check_port_free():
                raise StrataAdapterError(
                    f"Backend port {self.spec.host}:{self.spec.port} is not free for cold park"
                )
            self._startup_barrier_held = True
            self._cold_prepared = True
            proof = {
                "state": "parked",
                "running": False,
                "ready": False,
                "loaded": False,
                "owner_id": None,
                "previous_owner_id": self._previous_owner_id,
                "startup_barrier_held": True,
                "owner_lock_observed_idle": True,
                "backend_port_free": True,
                "containing_job_empty": True,
                "native_launch_attempted": False,
                "release": None,
                "scope": "Linux PosixJob and loopback port verified parked; no model loaded",
            }
            return deepcopy(proof)

    async def status(self) -> dict[str, Any]:
        """Return verified current owner status for `HandoffController`."""
        async with self._lock:
            if self._startup_failure is not None:
                raise self._startup_failure
            if self._handle is None or self._current_identity is None:
                return {
                    "owner_id": self._previous_owner_id if self._released_proof is not None else None,
                    "ready": False,
                    "loaded": False,
                    "running": False,
                    "state": "stopped",
                    "port": self.spec.port,
                    "cleanup_confirmed": self._released_proof is not None,
                    "processes": {"active": []},
                }

            if not self._handle.verify_identity() or self._handle.poll() is not None:
                self._close_owner_fd_write()
                return {
                    "owner_id": self._current_identity["owner_id"],
                    "ready": False,
                    "loaded": False,
                    "running": False,
                    "state": "owner_exited",
                    "port": self.spec.port,
                    "cleanup_confirmed": False,
                }

            telemetry, live_status = await self._probe_live_http(self._expected_attestation)
            loaded = live_status.get("loaded") is True
            native_ctx = (live_status.get("context") or {}).get("native")
            if native_ctx is not None and native_ctx != REQUIRED_MAX_CONTEXT:
                raise StrataConfigError(
                    f"Live Strata context {native_ctx} disagrees with required {REQUIRED_MAX_CONTEXT}"
                )
            result = deepcopy(self._current_identity)
            result.update(
                ready=loaded,
                loaded=loaded,
                running=True,
                state="ready" if loaded else "starting",
                native_status=live_status,
                telemetry=telemetry,
            )
            return result

    async def start(self) -> dict[str, Any]:
        """Spawn Strata v0.2.29 under PosixJob with `--owner-fd` and HMAC attestation."""
        async with self._lock:
            if self._startup_failure is not None:
                raise self._startup_failure
            if self._handle is not None and self._handle.poll() is None:
                raise StrataStartupError("Refusing to start a second Strata owner while current is live")
            if self.job.active_pids():
                raise StrataStartupError("Refusing to start Strata while PosixJob still has active PIDs")
            if not self._check_port_free():
                raise StrataStartupError(
                    f"Port {self.spec.host}:{self.spec.port} is already in use before Strata launch"
                )

            raw_config_bytes, _parsed, cfg_summary = self.validate_config()
            owner_id = f"strata-{uuid.uuid4().hex}"
            if owner_id == self._previous_owner_id:
                owner_id = f"strata-{uuid.uuid4().hex}"

            ready_file = Path(self.spec.ready_file)
            ready_file.parent.mkdir(parents=True, exist_ok=True)
            if ready_file.exists():
                ready_file.unlink()

            self._close_owner_fd_write()
            read_fd: int | None = None
            write_fd: int | None = None
            pass_fds: tuple[int, ...] = ()
            if self.spec.use_owner_fd:
                read_fd, write_fd = self._pipe_fn()
                pass_fds = (read_fd,)

            cmd, server_args = self.spec.build_command(owner_fd=read_fd)
            attest_key = secrets.token_bytes(32)
            expected_attestation = self._attestation_fn(attest_key, raw_config_bytes, server_args)

            child_env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith(("STRATA_", "HERMES_"))
            }
            child_env.update(self.spec.env)
            child_env["STRATA_OWNER_ATTEST_KEY"] = attest_key.hex()
            child_env.setdefault("PYTHONUTF8", "1")
            child_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")

            self._startup_barrier_held = True
            self._released_proof = None
            handle: PosixProcessHandle | None = None
            try:
                handle = self.job.spawn(
                    cmd,
                    cwd=self.spec.cwd,
                    env=child_env,
                    start_new_session=True,
                    memory_limit_bytes=self.spec.memory_limit_bytes,
                    pass_fds=pass_fds,
                    label="strata",
                )
                if read_fd is not None:
                    try:
                        self._close_fd_fn(read_fd)
                    except OSError:
                        pass
                    read_fd = None
                self._owner_fd_write = write_fd
                write_fd = None

                identity_record = {
                    "owner_id": owner_id,
                    "ready": False,
                    "loaded": False,
                    "running": True,
                    "state": "starting",
                    "port": self.spec.port,
                    "host": self.spec.host,
                    "vram_elastic": bool(self.spec.vram_elastic or cfg_summary["vram_elastic"]),
                    "owner": handle.identity(),
                    "expected_launch_attestation": expected_attestation,
                }
                self._persist_owner_record({
                    "active": True,
                    "owner_id": owner_id,
                    "pid": handle.pid,
                    "pgid": handle.pgid,
                    "starttime_ticks": handle.starttime_ticks,
                    "port": self.spec.port,
                    "host": self.spec.host,
                    "expected_launch_attestation": expected_attestation,
                })

                deadline = self._clock() + self.ready_timeout_s
                telemetry: dict[str, Any] | None = None
                live_status: dict[str, Any] | None = None
                while True:
                    code = handle.poll()
                    if code is not None:
                        raise StrataStartupError(
                            f"Strata exited before becoming ready (returncode={code})"
                        )
                    if ready_file.is_file():
                        try:
                            ready_payload = json.loads(ready_file.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            ready_payload = None
                        if isinstance(ready_payload, dict):
                            r_pid = ready_payload.get("pid")
                            if r_pid is not None and r_pid != handle.pid:
                                raise StrataStartupError(
                                    f"Ready file PID {r_pid} does not match spawned PID {handle.pid}"
                                )
                            try:
                                telemetry, live_status = await self._probe_live_http(expected_attestation)
                                inst_id = (telemetry.get("instance") or {}).get("id")
                                if ready_payload.get("instance_id") and inst_id != ready_payload.get("instance_id"):
                                    raise StrataAttestationError("Ready file instance_id mismatches /v1/telemetry")
                                if live_status.get("loaded") is True:
                                    ctx = (live_status.get("context") or {}).get("native")
                                    if ctx is not None and ctx != REQUIRED_MAX_CONTEXT:
                                        raise StrataConfigError(
                                            f"Live context {ctx} != required {REQUIRED_MAX_CONTEXT}"
                                        )
                                    break
                            except StrataAttestationError:
                                raise
                            except StrataConfigError:
                                raise
                            except (OSError, ClientError, TimeoutError, StrataStartupError, ValueError):
                                pass
                    if self._clock() >= deadline:
                        raise StrataStartupError(
                            f"Timed out waiting {self.ready_timeout_s}s for Strata readiness"
                        )
                    await self._async_sleep(0.05)

                identity_record.update(
                    ready=True,
                    loaded=True,
                    state="ready",
                    native_status=live_status,
                    telemetry=telemetry,
                )
                self._handle = handle
                self._current_identity = identity_record
                self._expected_attestation = expected_attestation
                self._startup_barrier_held = False
                self.owned_pgids()
                return deepcopy(identity_record)
            except BaseException as exc:
                if read_fd is not None:
                    try:
                        self._close_fd_fn(read_fd)
                    except OSError:
                        pass
                if write_fd is not None:
                    try:
                        self._close_fd_fn(write_fd)
                    except OSError:
                        pass
                self._close_owner_fd_write()
                if handle is not None:
                    try:
                        self.job.terminate_all(grace_s=min(5.0, self.spec.shutdown_timeout_s))
                    except Exception:
                        pass
                    handle.close()
                with self._pgid_lock:
                    self._tracked_descendant_pgids.clear()
                self._persist_owner_record({
                    "active": False,
                    "owner_id": owner_id,
                    "pid": handle.pid if handle is not None else None,
                    "pgid": handle.pgid if handle is not None else None,
                    "starttime_ticks": handle.starttime_ticks if handle is not None else None,
                    "port": self.spec.port,
                    "host": self.spec.host,
                    "startup_error": str(exc),
                })
                if isinstance(exc, StrataAdapterError):
                    self._startup_failure = exc
                    raise
                wrapped = StrataStartupError(f"Strata startup failed: {exc}")
                wrapped.__cause__ = exc
                self._startup_failure = wrapped
                raise wrapped from exc

    async def stop(self, expected_identity: dict[str, Any] | str) -> dict[str, Any]:
        """Tier-2 full drain/stop: close `--owner-fd`, terminate PGID, verify port free."""
        async with self._lock:
            if self._startup_failure is not None:
                raise self._startup_failure
            expected_id = (
                expected_identity
                if isinstance(expected_identity, str)
                else expected_identity.get("owner_id")
            )
            if self._current_identity is None or self._current_identity.get("owner_id") != expected_id:
                raise StrataReleaseError("Stop requires the exact active Strata owner_id")
            if isinstance(expected_identity, dict):
                exp_owner = expected_identity.get("owner")
                cur_owner = self._current_identity.get("owner")
                if exp_owner is not None and (
                    exp_owner.get("pid") != cur_owner.get("pid")
                    or exp_owner.get("pgid") != cur_owner.get("pgid")
                    or exp_owner.get("starttime_ticks") != cur_owner.get("starttime_ticks")
                ):
                    raise StrataReleaseError("Requested stop owner process identity differs")

            if self._released_proof is not None:
                return deepcopy(self._released_proof)

            if self._handle is None:
                raise StrataReleaseError("No retained PosixProcessHandle for active Strata owner")

            # Snapshot all live owned PGIDs (including new-session descendant engine PGIDs)
            # before closing --owner-fd in case serve.server exits before its child.
            pre_stop_pgids = self.owned_pgids()

            # Close --owner-fd write end first so Strata's owner_guard begins graceful exit.
            self._close_owner_fd_write()
            eof_deadline = self._clock() + min(2.0, self.spec.shutdown_timeout_s)
            while self._handle.poll() is None and self._clock() < eof_deadline:
                await self._async_sleep(0.02)

            # Verify PGID and terminate any remaining owned processes (including descendants)
            # with PidReuse protection BEFORE declaring port_free / released.
            term_proof = await asyncio.to_thread(
                self.job.terminate_all,
                grace_s=self.spec.shutdown_timeout_s,
            )
            with self._pgid_lock:
                tracked_pgids = (
                    pre_stop_pgids
                    | set(self._tracked_descendant_pgids)
                    | set(term_proof.get("descendant_pgids", ()))
                    | {self._handle.pgid}
                )
            remaining_pgid_pids: set[int] = {
                int(p) for p in term_proof.get("remaining_pgid_pids", ())
            }
            for pgid in sorted(tracked_pgids):
                if pgid > 0:
                    remaining_pgid_pids.update(self._ops.list_pgid_pids(pgid))

            retained = term_proof.get("retained_total", 0)
            confirmed = term_proof.get("confirmed_exits", 0)
            if (
                term_proof.get("cleanup_confirmed") is not True
                or retained < 1
                or confirmed != retained
                or remaining_pgid_pids
            ):
                raise StrataReleaseError(
                    f"Strata PGID release not confirmed: {term_proof}, "
                    f"remaining_pgid_pids={sorted(remaining_pgid_pids)}"
                )

            port_free = self._check_port_free()
            if not port_free:
                raise StrataReleaseError(
                    f"Strata PGID/port release not confirmed: {term_proof}, port_free={port_free}"
                )

            with self._pgid_lock:
                tracked_descendant_pgids = sorted(g for g in tracked_pgids if g != self._handle.pgid)
                self._tracked_descendant_pgids.clear()

            self._handle.close()
            self._previous_owner_id = expected_id
            self._persist_owner_record({
                "active": False,
                "owner_id": expected_id,
                "pid": self._handle.pid,
                "pgid": self._handle.pgid,
                "starttime_ticks": self._handle.starttime_ticks,
                "descendant_pgids": tracked_descendant_pgids,
                "port": self.spec.port,
                "host": self.spec.host,
                "cleanup_confirmed": True,
            })
            self._handle = None
            self._current_identity = None
            self._expected_attestation = None
            self._startup_barrier_held = True
            proof = {
                "owner_id": expected_id,
                "released": True,
                "cleanup_confirmed": True,
                "retained_processes": retained,
                "confirmed_process_exits": confirmed,
                "port_free": True,
                "handles": deepcopy(term_proof["handles"]),
                "descendant_pgids": tracked_descendant_pgids,
                "remaining_pgid_pids": [],
                "remaining_cgroup_pids": [],
                "scope": "Tier-2 full PGID termination and port release verified",
            }
            self._released_proof = proof
            return deepcopy(proof)

    async def fresh_capacity(self) -> dict[str, Any]:
        """Sample container RAM/commit and Linux NVML VRAM for `HandoffController`."""
        mem: ContainerMemorySnapshot | dict[str, Any]
        if self._memory_reader is not None:
            mem = self._memory_reader()
        else:
            mem = read_container_memory(
                proc_meminfo_path=self._proc_meminfo_path,
                cgroup_dir=self._cgroup_dir,
                clock=self._clock,
            )
        mem_dict = mem.to_dict() if isinstance(mem, ContainerMemorySnapshot) else dict(mem)

        nvml = self._get_nvml_reader()
        gpu: NvmlDeviceSnapshot = nvml.sample(self.device_index)
        gpu_dict = gpu.to_dict()

        return {
            "complete": True,
            "sampled_at": float(self._clock()),
            "available_ram_gib": float(mem_dict["available_ram_gib"]),
            "available_commit_gib": float(mem_dict["available_commit_gib"]),
            "available_vram_mib": float(gpu_dict["free_mib"]),
            "raw_host": mem_dict,
            "raw_gpu": gpu_dict,
            "scope": "Container cgroup/meminfo RAM and NVML VRAM; not an OS reservation",
        }

    async def _post_vram_json(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        post_fn = self._http.post_json
        try:
            params = inspect.signature(post_fn).parameters
            timeout_param = params.get("timeout_s")
            supports_timeout = (
                timeout_param is not None
                and timeout_param.kind != inspect.Parameter.POSITIONAL_ONLY
            ) or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            supports_timeout = False
        if supports_timeout:
            return await post_fn("/v1/vram", payload, timeout_s=self.vram_timeout_s)
        return await post_fn("/v1/vram", payload)

    async def shrink_vram(
        self,
        reserve_mib: int | None,
        *,
        device: int | None = None,
        verify_timeout_s: float = 2.0,
    ) -> dict[str, Any]:
        """Tier-1 Elastic VRAM Shrink via `POST /v1/vram` (never fakes `stop()`).

        Requires `--vram-elastic`, a live ready Strata owner, and zero active or
        queued requests on the gateway FIFO. Verifies `free_mib >= reserve_mib`
        via `LinuxNvmlReader` when `reserve_mib` is positive.
        """
        if reserve_mib is not None and (isinstance(reserve_mib, bool) or not isinstance(reserve_mib, int) or reserve_mib < 0):
            raise ValueError("reserve_mib must be a non-negative integer or None")
        if device is not None and (isinstance(device, bool) or not isinstance(device, int) or device < 0):
            raise ValueError("device must be a non-negative integer or None")

        async with self._lock:
            if not self.spec.vram_elastic:
                raise StrataVramError("Tier-1 VRAM shrink requires --vram-elastic")
            if self._handle is None or self._current_identity is None or self._handle.poll() is not None:
                raise StrataVramError("Tier-1 VRAM shrink requires a live Strata owner")
            if self._scheduler_probe is not None:
                sched = self._scheduler_probe()
                if sched.get("active") or int(sched.get("pending", 0)) > 0:
                    raise StrataVramError(
                        "Cannot apply Tier-1 VRAM shrink while gateway FIFO has active or queued requests"
                    )

            target_device = self.device_index if device is None else device
            payload = {"reserve_mib": reserve_mib, "device": target_device}
            status_code, body = await self._post_vram_json(payload)
            if status_code != 200:
                raise StrataVramError(
                    f"POST /v1/vram rejected request (HTTP {status_code}): {body}"
                )

            nvml = self._get_nvml_reader()
            snap = nvml.sample(target_device)
            effective_reserve = reserve_mib
            if reserve_mib is not None and reserve_mib > 0:
                deadline = self._clock() + verify_timeout_s
                if snap.free_mib < reserve_mib:
                    initial_deadline = min(
                        deadline,
                        self._clock() + min(verify_timeout_s * 0.4, 0.5),
                    )
                    while snap.free_mib < reserve_mib and self._clock() < initial_deadline:
                        await self._async_sleep(0.05)
                        snap = nvml.sample(target_device)
                if snap.free_mib < reserve_mib:
                    deficit = int(math.ceil(reserve_mib - snap.free_mib))
                    adjusted_reserve = (
                        int(reserve_mib)
                        + deficit
                        + min(int(self.spec.vram_segment_mib), 512)
                    )
                    if adjusted_reserve > reserve_mib:
                        corr_payload = {
                            "reserve_mib": adjusted_reserve,
                            "device": target_device,
                        }
                        corr_status, corr_body = await self._post_vram_json(corr_payload)
                        if corr_status != 200:
                            raise StrataVramError(
                                f"POST /v1/vram rejected corrective request (HTTP {corr_status}): {corr_body}"
                            )
                        effective_reserve = adjusted_reserve
                        body = corr_body
                        snap = nvml.sample(target_device)
                        while snap.free_mib < reserve_mib and self._clock() < deadline:
                            await self._async_sleep(0.05)
                            snap = nvml.sample(target_device)
                if snap.free_mib < reserve_mib:
                    raise StrataVramError(
                        f"NVML free VRAM {snap.free_mib:.1f} MiB remained below requested reserve {reserve_mib} MiB"
                    )

            receipt: dict[str, Any] = {
                "tier": "tier1_elastic_vram_shrink",
                "applied": True,
                "reserve_mib": reserve_mib,
                "device": target_device,
                "observed_free_mib": snap.free_mib,
                "observed_used_mib": snap.used_mib,
                "engine_response": body,
                # Explicit invariants: Tier-1 shrink never stops the server or frees the port.
                "stopped": False,
                "released": False,
                "port_free": False,
                "confirmed_process_exits": 0,
            }
            if effective_reserve != reserve_mib:
                receipt["requested_reserve_mib"] = effective_reserve
            self._last_vram_shrink = deepcopy(receipt)
            return receipt

    async def restore_vram(self, *, device: int | None = None) -> dict[str, Any]:
        """Restore Tier-1 elastic VRAM cache by clearing reserve (`reserve_mib=0`)."""
        receipt = await self.shrink_vram(0, device=device)
        receipt["tier"] = "tier1_elastic_vram_restore"
        return receipt

    async def close(self) -> None:
        """Close local resources (NVML reader / owner_fd); does not kill external processes silently."""
        async with self._lock:
            self._close_owner_fd_write()
            if self._handle is not None:
                self._handle.close()
            if self._owns_nvml and self._nvml_reader is not None:
                self._nvml_reader.close()
                self._nvml_reader = None
                self._owns_nvml = False


__all__ = [
    "ContainerMemorySnapshot",
    "DEFAULT_STRATA_HOST",
    "DEFAULT_STRATA_PORT",
    "REQUIRED_IQ3S_PACK_DIRS",
    "REQUIRED_IQ3S_PACK_FILES",
    "REQUIRED_MAX_CONTEXT",
    "REQUIRED_MAX_TOKENS",
    "REQUIRED_REASONING_BUDGET_TOKENS",
    "REQUIRED_REASONING_EFFORT",
    "StrataAdapterError",
    "StrataAttestationError",
    "StrataConfigError",
    "StrataLaunchSpec",
    "StrataLinuxAdapter",
    "StrataReleaseError",
    "StrataStartupError",
    "StrataVramError",
    "compute_launch_attestation",
    "load_strata_attestation_fn",
    "parse_proc_meminfo",
    "read_cgroup_v2_memory",
    "read_container_memory",
    "validate_iq3s_pack",
    "validate_strata_assets",
    "validate_strata_handoff_config",
    "verify_launch_attestation",
]
