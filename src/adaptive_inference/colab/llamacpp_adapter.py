# SPDX-License-Identifier: Apache-2.0
"""Async ggml-org/llama.cpp Linux/Colab adapter with hybrid GPU/CPU/RAM/SSD offloading.

Replaces Strata as the generalized inference backend while preserving the exact
`HandoffController` / `ColabHost` contract (`prepare_parked`, `status`, `start`,
`stop`, `fresh_capacity`, `owned_pgids`) and locked `IQ3_S` quality baseline:
- Native `qwen4exp` + `GGML_TYPE_Q2_0` + lazy-mapped `per_layer_token_embd.weight` (PLE)
- Hybrid GPU/CPU/RAM/SSD placement via `-lm mmap|auto`, `-lzm on|auto`,
  `-ngl all`, `-cmoe` (`--cpu-moe`), `--moe-cache-mib`, `--moe-cache-cpu-share`,
  `--cache-ram`, `--fit off`, and `LLAMA_MOE_CACHE_DIRECT_IO=1` on low-RAM T4
- CPU vision projector via `--mmproj` + `mmproj-offload = false` (`--no-mmproj-offload`)
- Deterministic Router Mode (`--models-preset`, `--models-max 1`, `--no-models-autoload`,
  `POST /models/load`, `POST /models/unload?wait=1` with defensive `GET /models` fallback
  poll for `b13171` prebuilts) combined with `PosixJob` PGID containment on `stop()`
- Explicit fail-closed refusal of Tier-1 elastic VRAM shrink (`shrink_vram` / `restore_vram`)
  since `llama-server` releases VRAM only on full Tier-2 unload/park.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import uuid

from aiohttp import ClientSession, ClientTimeout

from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlDeviceSnapshot
from adaptive_inference.colab.posix_process import (
    PosixJob,
    PosixOps,
    PosixProcessHandle,
    is_port_free,
)
from adaptive_inference.colab.strata_adapter import (
    ContainerMemorySnapshot,
    parse_proc_meminfo,
    read_cgroup_v2_memory,
    read_container_memory,
)

DEFAULT_LLAMACPP_HOST = "127.0.0.1"
DEFAULT_LLAMACPP_PORT = 18098
DEFAULT_MODEL_ID = "qwen3.8-flash-next-iq3_s"

REQUIRED_MAX_CONTEXT = 65536
REQUIRED_MAX_TOKENS = 10923
REQUIRED_REASONING = "on"
REQUIRED_REASONING_EFFORT = "high"
REQUIRED_REASONING_BUDGET_TOKENS = 8192
REQUIRED_REASONING_FORMAT = "deepseek"
REQUIRED_KV_CACHE_TYPE = "q8_0"

FORBIDDEN_LEGACY_FLAGS: frozenset[str] = frozenset(
    {
        "--mmap",
        "--no-mmap",
        "--mlock",
        "-dio",
        "--direct-io",
        "-ndio",
        "--no-direct-io",
    }
)
ALLOWED_LOAD_MODES: frozenset[str] = frozenset({"mmap", "auto"})
ALLOWED_LAZY_MODES: frozenset[str] = frozenset({"on", "auto"})
ALLOWED_SPLIT_MODES: frozenset[str] = frozenset({"none", "layer", "row", "tensor"})

DEFAULT_T4_MOE_CACHE_MIB = 6144
DEFAULT_L4_MOE_CACHE_MIB = 12288

_SPLIT_GGUF_RE = re.compile(r"^(?P<prefix>.+)-(?P<idx>\d{5})-of-(?P<total>\d{5})\.gguf$")


class LlamaCppAdapterError(RuntimeError):
    """Base error for `LlamaCppLinuxAdapter`."""


class LlamaCppConfigError(LlamaCppAdapterError):
    """Raised when `llama-server` config, flags, preset, or GGUF assets violate policy."""


class LlamaCppStartupError(LlamaCppAdapterError):
    """Raised when `llama-server` Router Mode fails to start or load the locked model."""


class LlamaCppReleaseError(LlamaCppAdapterError):
    """Raised when Tier-2 unload, PGID termination, or port-free proof cannot be confirmed."""


class LlamaCppVramError(LlamaCppAdapterError):
    """Base error for VRAM operations on `LlamaCppLinuxAdapter`."""


class LlamaCppUnsupportedOperationError(LlamaCppVramError):
    """Raised fail-closed when an engine-unsupported operation (e.g. Tier-1 shrink) is called."""


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def discover_split_gguf_shards(model_path: Path | str) -> list[Path]:
    """Return all expected shard paths for a numbered split GGUF, or `[Path(model_path)]`."""
    p = Path(model_path)
    match = _SPLIT_GGUF_RE.match(p.name)
    if not match:
        return [p]
    prefix = match.group("prefix")
    total = int(match.group("total"))
    if total < 1:
        raise LlamaCppConfigError(f"Invalid GGUF split total in {p.name!r}")
    return [p.parent / f"{prefix}-{idx:05d}-of-{total:05d}.gguf" for idx in range(1, total + 1)]


def validate_llamacpp_assets(
    *,
    model_path: Path | str,
    ple_shard_path: Path | str | None = None,
    mmproj_path: Path | str | None = None,
    require_mmproj: bool = False,
) -> dict[str, Any]:
    """Verify GGUF model shard(s), optional external PLE shard, and optional `mmproj`."""
    primary = Path(model_path)
    if not primary.is_file() or primary.stat().st_size <= 0:
        raise LlamaCppConfigError(f"Primary GGUF model missing or empty: {primary}")

    expected_shards = discover_split_gguf_shards(primary)
    ple_resolved: str | None = None
    if ple_shard_path is not None:
        ple = Path(ple_shard_path)
        if not ple.is_file() or ple.stat().st_size <= 0:
            raise LlamaCppConfigError(f"External PLE shard missing or empty: {ple}")
        ple_resolved = str(ple)

    verified_shards: list[str] = [str(primary)]
    for idx, shard in enumerate(expected_shards[1:], start=2):
        if idx == 2 and ple_resolved is not None:
            continue
        if not shard.is_file() or shard.stat().st_size <= 0:
            raise LlamaCppConfigError(
                f"Split GGUF shard {idx}/{len(expected_shards)} missing or empty: {shard}"
            )
        verified_shards.append(str(shard))

    mmproj_resolved: str | None = None
    if mmproj_path is not None:
        mm = Path(mmproj_path)
        if not mm.is_file() or mm.stat().st_size <= 0:
            raise LlamaCppConfigError(f"Vision mmproj GGUF missing or empty: {mm}")
        mmproj_resolved = str(mm)
    elif require_mmproj:
        raise LlamaCppConfigError("Vision mmproj GGUF required but mmproj_path is None")

    return {
        "model_path": str(primary),
        "model_shards": verified_shards,
        "ple_shard": ple_resolved,
        "mmproj": mmproj_resolved,
    }


def _scan_forbidden_flags(args: Sequence[str]) -> None:
    for item in args:
        token = str(item).strip()
        key = token.split("=", 1)[0]
        if key in FORBIDDEN_LEGACY_FLAGS:
            raise LlamaCppConfigError(
                f"Removed llama.cpp flag {key!r} is forbidden (PR #28334); use --load-mode / --lazy-mode"
            )
        if key == "--mmproj-offload":
            raise LlamaCppConfigError("GPU --mmproj-offload is forbidden; keep vision projector on CPU")
        if key in ("-lm", "--load-mode") and "=" in token:
            val = token.split("=", 1)[1].strip().lower()
            if val == "dio":
                raise LlamaCppConfigError("load_mode='dio' is forbidden; breaks moe_cache_reader O_DIRECT streaming")


def _validate_tensor_split(tensor_split: str) -> None:
    parts = [p.strip() for p in tensor_split.split(",")]
    if not parts or any(not p for p in parts):
        raise LlamaCppConfigError(f"Invalid tensor_split {tensor_split!r}")
    for part in parts:
        try:
            val = float(part)
        except ValueError as exc:
            raise LlamaCppConfigError(f"Non-numeric tensor_split entry {part!r}") from exc
        if not math.isfinite(val) or val <= 0:
            raise LlamaCppConfigError(f"tensor_split entries must be finite and > 0, got {part!r}")


@dataclass(frozen=True)
class LlamaCppLaunchSpec:
    """Declarative Router Mode launch spec for `llama-server` hybrid GPU/CPU/RAM/SSD."""

    executable: str
    model_path: Path
    preset_path: Path
    model_id: str = DEFAULT_MODEL_ID
    mmproj_path: Path | None = None
    ple_shard_path: Path | None = None
    host: str = DEFAULT_LLAMACPP_HOST
    port: int = DEFAULT_LLAMACPP_PORT
    shutdown_timeout_s: float = 30.0
    low_ram_t4: bool = False
    direct_io_moe_cache: bool = False
    load_mode: str = "mmap"
    lazy_mode: str = "on"
    n_gpu_layers: str | int = "all"
    cpu_moe: bool = True
    moe_cache_mib: int = DEFAULT_T4_MOE_CACHE_MIB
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
    reasoning_budget_tokens: int = REQUIRED_REASONING_BUDGET_TOKENS
    reasoning_format: str = REQUIRED_REASONING_FORMAT
    experimental_speed_projection: bool = False
    models_max: int = 1
    models_memory_margin_mib: int = 0
    models_autoload: bool = False
    load_on_startup: bool = False
    sleep_idle_seconds: int = -1
    split_mode: str = "layer"
    tensor_split: str | None = None
    enable_slots: bool = True
    cwd: Path | None = None
    lib_dirs: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    extra_args: tuple[str, ...] = ()
    memory_limit_bytes: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.executable, str) or not self.executable.strip():
            raise LlamaCppConfigError("LlamaCppLaunchSpec requires a non-empty executable")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise LlamaCppConfigError("LlamaCppLaunchSpec requires a non-empty model_id")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise LlamaCppConfigError(f"Invalid llama-server port: {self.port!r}")
        if not _is_finite_number(self.shutdown_timeout_s) or float(self.shutdown_timeout_s) <= 0:
            raise LlamaCppConfigError(f"shutdown_timeout_s must be finite and > 0, got {self.shutdown_timeout_s!r}")
        object.__setattr__(self, "model_path", Path(self.model_path))
        object.__setattr__(self, "preset_path", Path(self.preset_path))
        if self.mmproj_path is not None:
            object.__setattr__(self, "mmproj_path", Path(self.mmproj_path))
        if self.ple_shard_path is not None:
            object.__setattr__(self, "ple_shard_path", Path(self.ple_shard_path))
        if self.cwd is not None:
            object.__setattr__(self, "cwd", Path(self.cwd))
        object.__setattr__(self, "lib_dirs", tuple(str(d) for d in self.lib_dirs if str(d).strip()))
        object.__setattr__(self, "extra_args", tuple(str(a) for a in self.extra_args))
        _scan_forbidden_flags(self.extra_args)

    def render_preset_ini(self) -> str:
        """Render the canonical Router Mode `--models-preset` INI file (LF endings)."""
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
            ]
        )
        if self.tensor_split is not None:
            lines.append(f"split-mode = {self.split_mode}")
            lines.append(f"tensor-split = {self.tensor_split}")
        if self.sleep_idle_seconds > 0:
            lines.append(f"sleep-idle-seconds = {int(self.sleep_idle_seconds)}")
        lines.append("")
        return "\n".join(lines)

    def build_router_args(self) -> list[str]:
        """Build `llama-server` Router Mode CLI arguments (omitting `-m`/`-hf`/`-dr`)."""
        args = [
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--models-preset",
            str(self.preset_path),
            "--models-max",
            str(int(self.models_max)),
        ]
        if not self.models_autoload:
            args.append("--no-models-autoload")
        if int(self.models_memory_margin_mib) > 0:
            args.extend(["--models-memory-margin", str(int(self.models_memory_margin_mib))])
        args.append("--slots" if self.enable_slots else "--no-slots")
        args.extend(self.extra_args)
        return args

    def build_command(self) -> list[str]:
        """Return the complete argv list for launching `llama-server` in Router Mode."""
        return [self.executable, *self.build_router_args()]

    def build_env(self, base_env: Mapping[str, str] | None = None) -> dict[str, str]:
        """Build a clean child environment with `LD_LIBRARY_PATH` and `LLAMA_MOE_CACHE_DIRECT_IO`."""
        source = os.environ if base_env is None else base_env
        merged = {
            k: v
            for k, v in source.items()
            if not k.startswith("HERMES_") and not k.startswith("STRATA_")
        }
        if (self.low_ram_t4 or self.direct_io_moe_cache) and "LLAMA_MOE_CACHE_DIRECT_IO" not in self.env:
            merged["LLAMA_MOE_CACHE_DIRECT_IO"] = "1"
        merged.update({str(k): str(v) for k, v in self.env.items()})
        if self.lib_dirs:
            existing = [p for p in merged.get("LD_LIBRARY_PATH", "").split(":") if p]
            combined: list[str] = []
            for entry in (*self.lib_dirs, *existing):
                if entry and entry not in combined:
                    combined.append(entry)
            merged["LD_LIBRARY_PATH"] = ":".join(combined)
        return merged

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "adaptive.colab.llamacpp-config.v1",
            "executable": self.executable,
            "model_path": str(self.model_path),
            "preset_path": str(self.preset_path),
            "model_id": self.model_id,
            "mmproj_path": str(self.mmproj_path) if self.mmproj_path is not None else None,
            "ple_shard_path": str(self.ple_shard_path) if self.ple_shard_path is not None else None,
            "host": self.host,
            "port": self.port,
            "shutdown_timeout_s": float(self.shutdown_timeout_s),
            "low_ram_t4": bool(self.low_ram_t4),
            "direct_io_moe_cache": bool(self.direct_io_moe_cache),
            "load_mode": self.load_mode,
            "lazy_mode": self.lazy_mode,
            "n_gpu_layers": self.n_gpu_layers,
            "cpu_moe": bool(self.cpu_moe),
            "moe_cache_mib": int(self.moe_cache_mib),
            "moe_cache_cpu_share": float(self.moe_cache_cpu_share),
            "fit": self.fit,
            "cache_ram_mib": int(self.cache_ram_mib),
            "ctx_size": int(self.ctx_size),
            "max_tokens": int(self.max_tokens),
            "cache_type_k": self.cache_type_k,
            "cache_type_v": self.cache_type_v,
            "parallel": int(self.parallel),
            "no_mmproj_offload": bool(self.no_mmproj_offload),
            "reasoning": self.reasoning,
            "reasoning_effort": self.reasoning_effort,
            "reasoning_budget_tokens": int(self.reasoning_budget_tokens),
            "reasoning_format": self.reasoning_format,
            "experimental_speed_projection": bool(self.experimental_speed_projection),
            "models_max": int(self.models_max),
            "models_memory_margin_mib": int(self.models_memory_margin_mib),
            "models_autoload": bool(self.models_autoload),
            "load_on_startup": bool(self.load_on_startup),
            "sleep_idle_seconds": int(self.sleep_idle_seconds),
            "split_mode": self.split_mode,
            "tensor_split": self.tensor_split,
            "enable_slots": bool(self.enable_slots),
            "cwd": str(self.cwd) if self.cwd is not None else None,
            "lib_dirs": list(self.lib_dirs),
            "env": dict(self.env),
            "extra_args": list(self.extra_args),
            "memory_limit_bytes": self.memory_limit_bytes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LlamaCppLaunchSpec:
        if not isinstance(data, Mapping):
            raise LlamaCppConfigError("LlamaCppLaunchSpec config must be a JSON object")
        return cls(
            executable=str(data["executable"]),
            model_path=Path(data["model_path"]),
            preset_path=Path(data["preset_path"]),
            model_id=str(data.get("model_id", DEFAULT_MODEL_ID)),
            mmproj_path=Path(data["mmproj_path"]) if data.get("mmproj_path") else None,
            ple_shard_path=Path(data["ple_shard_path"]) if data.get("ple_shard_path") else None,
            host=str(data.get("host", DEFAULT_LLAMACPP_HOST)),
            port=int(data.get("port", DEFAULT_LLAMACPP_PORT)),
            shutdown_timeout_s=float(data.get("shutdown_timeout_s", 30.0)),
            low_ram_t4=bool(data.get("low_ram_t4", False)),
            direct_io_moe_cache=bool(data.get("direct_io_moe_cache", False)),
            load_mode=str(data.get("load_mode", "mmap")),
            lazy_mode=str(data.get("lazy_mode", "on")),
            n_gpu_layers=data.get("n_gpu_layers", "all"),
            cpu_moe=bool(data.get("cpu_moe", True)),
            moe_cache_mib=int(data.get("moe_cache_mib", DEFAULT_T4_MOE_CACHE_MIB)),
            moe_cache_cpu_share=float(data.get("moe_cache_cpu_share", 0.0)),
            fit=str(data.get("fit", "off")),
            cache_ram_mib=int(data.get("cache_ram_mib", 0)),
            ctx_size=int(data.get("ctx_size", REQUIRED_MAX_CONTEXT)),
            max_tokens=int(data.get("max_tokens", REQUIRED_MAX_TOKENS)),
            cache_type_k=str(data.get("cache_type_k", REQUIRED_KV_CACHE_TYPE)),
            cache_type_v=str(data.get("cache_type_v", REQUIRED_KV_CACHE_TYPE)),
            parallel=int(data.get("parallel", 1)),
            no_mmproj_offload=bool(data.get("no_mmproj_offload", True)),
            reasoning=str(data.get("reasoning", REQUIRED_REASONING)),
            reasoning_effort=str(data.get("reasoning_effort", REQUIRED_REASONING_EFFORT)),
            reasoning_budget_tokens=int(data.get("reasoning_budget_tokens", REQUIRED_REASONING_BUDGET_TOKENS)),
            reasoning_format=str(data.get("reasoning_format", REQUIRED_REASONING_FORMAT)),
            experimental_speed_projection=bool(data.get("experimental_speed_projection", False)),
            models_max=int(data.get("models_max", 1)),
            models_memory_margin_mib=int(data.get("models_memory_margin_mib", 0)),
            models_autoload=bool(data.get("models_autoload", False)),
            load_on_startup=bool(data.get("load_on_startup", False)),
            sleep_idle_seconds=int(data.get("sleep_idle_seconds", -1)),
            split_mode=str(data.get("split_mode", "layer")),
            tensor_split=str(data["tensor_split"]) if data.get("tensor_split") else None,
            enable_slots=bool(data.get("enable_slots", True)),
            cwd=Path(data["cwd"]) if data.get("cwd") else None,
            lib_dirs=tuple(data.get("lib_dirs", ())),
            env=dict(data.get("env", {})),
            extra_args=tuple(data.get("extra_args", ())),
            memory_limit_bytes=data.get("memory_limit_bytes"),
        )

    @classmethod
    def from_config_file(cls, path: Path | str) -> LlamaCppLaunchSpec:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)


def validate_llamacpp_config(
    spec_or_dict: LlamaCppLaunchSpec | Mapping[str, Any],
    *,
    require_low_ram_flags: bool = False,
    check_assets: bool = False,
    require_mmproj: bool = False,
) -> dict[str, Any]:
    """Validate hybrid GPU/CPU/RAM/SSD flags and locked `IQ3_S` quality parameters."""
    spec = spec_or_dict if isinstance(spec_or_dict, LlamaCppLaunchSpec) else LlamaCppLaunchSpec.from_dict(spec_or_dict)
    _scan_forbidden_flags(spec.extra_args)

    load_mode = spec.load_mode.strip().lower()
    if load_mode == "dio":
        raise LlamaCppConfigError("load_mode='dio' is forbidden (disables mmap and breaks moe_cache_reader O_DIRECT)")
    if load_mode not in ALLOWED_LOAD_MODES:
        raise LlamaCppConfigError(f"load_mode must be in {sorted(ALLOWED_LOAD_MODES)}, got {spec.load_mode!r}")
    if require_low_ram_flags and load_mode != "mmap":
        raise LlamaCppConfigError(
            f"Low-RAM T4 requires load_mode='mmap' (prevents cudaHostRegister RAM starvation), got {spec.load_mode!r}"
        )

    lazy_mode = spec.lazy_mode.strip().lower()
    if lazy_mode not in ALLOWED_LAZY_MODES:
        raise LlamaCppConfigError(
            f"lazy_mode must be in {sorted(ALLOWED_LAZY_MODES)} to keep 27 GB PLE lazy-mapped, got {spec.lazy_mode!r}"
        )
    if require_low_ram_flags and lazy_mode != "on":
        raise LlamaCppConfigError(f"Low-RAM T4 requires lazy_mode='on', got {spec.lazy_mode!r}")

    if type(spec.cache_ram_mib) is not int or spec.cache_ram_mib < 0:
        raise LlamaCppConfigError(f"cache_ram_mib must be an integer >= 0, got {spec.cache_ram_mib!r}")
    if require_low_ram_flags and spec.cache_ram_mib != 0:
        raise LlamaCppConfigError(
            f"Low-RAM T4 requires cache_ram_mib=0 (overrides 8192 MiB upstream default), got {spec.cache_ram_mib!r}"
        )

    if (spec.mmproj_path is not None or require_mmproj) and not spec.no_mmproj_offload:
        raise LlamaCppConfigError("Vision projector must stay on CPU (no_mmproj_offload=True)")

    if spec.fit.strip().lower() != "off":
        raise LlamaCppConfigError(
            f"fit must be 'off' with explicit hybrid GPU/MoE cache profiles, got {spec.fit!r}"
        )

    if isinstance(spec.n_gpu_layers, bool):
        raise LlamaCppConfigError("n_gpu_layers must be 'all', 'auto', or a positive integer")
    if isinstance(spec.n_gpu_layers, int):
        if spec.n_gpu_layers <= 0:
            raise LlamaCppConfigError(f"n_gpu_layers integer must be > 0, got {spec.n_gpu_layers!r}")
    elif str(spec.n_gpu_layers).strip().lower() not in ("all", "auto"):
        raise LlamaCppConfigError(f"Unsupported n_gpu_layers value: {spec.n_gpu_layers!r}")

    if type(spec.cpu_moe) is not bool:
        raise LlamaCppConfigError("cpu_moe must be a boolean")
    if type(spec.moe_cache_mib) is not int or spec.moe_cache_mib < 0:
        raise LlamaCppConfigError(f"moe_cache_mib must be an integer >= 0, got {spec.moe_cache_mib!r}")
    if not _is_finite_number(spec.moe_cache_cpu_share) or not 0.0 <= float(spec.moe_cache_cpu_share) <= 1.0:
        raise LlamaCppConfigError(
            f"moe_cache_cpu_share must be finite in [0.0, 1.0], got {spec.moe_cache_cpu_share!r}"
        )
    if require_low_ram_flags and float(spec.moe_cache_cpu_share) != 0.0:
        raise LlamaCppConfigError(
            f"Low-RAM T4 requires moe_cache_cpu_share=0.0, got {spec.moe_cache_cpu_share!r}"
        )

    if spec.split_mode.strip().lower() not in ALLOWED_SPLIT_MODES:
        raise LlamaCppConfigError(f"split_mode must be in {sorted(ALLOWED_SPLIT_MODES)}, got {spec.split_mode!r}")
    if spec.tensor_split is not None:
        _validate_tensor_split(spec.tensor_split)

    # Locked IQ3_S generation & quality contract
    if type(spec.ctx_size) is not int or spec.ctx_size != REQUIRED_MAX_CONTEXT:
        raise LlamaCppConfigError(f"ctx_size must be locked to {REQUIRED_MAX_CONTEXT}, got {spec.ctx_size!r}")
    if type(spec.max_tokens) is not int or spec.max_tokens != REQUIRED_MAX_TOKENS:
        raise LlamaCppConfigError(f"max_tokens must be locked to {REQUIRED_MAX_TOKENS}, got {spec.max_tokens!r}")
    if spec.cache_type_k != REQUIRED_KV_CACHE_TYPE or spec.cache_type_v != REQUIRED_KV_CACHE_TYPE:
        raise LlamaCppConfigError(
            f"KV cache types must be locked to {REQUIRED_KV_CACHE_TYPE!r}, got k={spec.cache_type_k!r}, v={spec.cache_type_v!r}"
        )
    if type(spec.parallel) is not int or spec.parallel < 1:
        raise LlamaCppConfigError(f"parallel must be an integer >= 1, got {spec.parallel!r}")
    if spec.reasoning != REQUIRED_REASONING:
        raise LlamaCppConfigError(f"reasoning must be {REQUIRED_REASONING!r}, got {spec.reasoning!r}")
    if spec.reasoning_effort != REQUIRED_REASONING_EFFORT:
        raise LlamaCppConfigError(
            f"reasoning_effort must be {REQUIRED_REASONING_EFFORT!r}, got {spec.reasoning_effort!r}"
        )
    if type(spec.reasoning_budget_tokens) is not int or spec.reasoning_budget_tokens != REQUIRED_REASONING_BUDGET_TOKENS:
        raise LlamaCppConfigError(
            f"reasoning_budget_tokens must be {REQUIRED_REASONING_BUDGET_TOKENS}, got {spec.reasoning_budget_tokens!r}"
        )
    if spec.reasoning_format != REQUIRED_REASONING_FORMAT:
        raise LlamaCppConfigError(
            f"reasoning_format must be {REQUIRED_REASONING_FORMAT!r}, got {spec.reasoning_format!r}"
        )
    if spec.experimental_speed_projection is not False:
        raise LlamaCppConfigError("experimental_speed_projection must be False")

    if type(spec.models_max) is not int or spec.models_max != 1:
        raise LlamaCppConfigError(f"models_max must be 1 for single-owner deterministic Tier-2 park, got {spec.models_max!r}")
    if type(spec.models_memory_margin_mib) is not int or spec.models_memory_margin_mib < 0:
        raise LlamaCppConfigError(f"models_memory_margin_mib must be >= 0, got {spec.models_memory_margin_mib!r}")
    if type(spec.sleep_idle_seconds) is not int or spec.sleep_idle_seconds == 0 or spec.sleep_idle_seconds < -1:
        raise LlamaCppConfigError(
            f"sleep_idle_seconds must be -1 (disabled) or a positive integer, got {spec.sleep_idle_seconds!r}"
        )

    assets: dict[str, Any] | None = None
    if check_assets:
        assets = validate_llamacpp_assets(
            model_path=spec.model_path,
            ple_shard_path=spec.ple_shard_path,
            mmproj_path=spec.mmproj_path,
            require_mmproj=require_mmproj,
        )

    return {
        "valid": True,
        "backend_kind": "llamacpp",
        "model_id": spec.model_id,
        "load_mode": load_mode,
        "lazy_mode": lazy_mode,
        "cache_ram_mib": spec.cache_ram_mib,
        "moe_cache_mib": spec.moe_cache_mib,
        "ctx_size": spec.ctx_size,
        "max_tokens": spec.max_tokens,
        "reasoning_budget_tokens": spec.reasoning_budget_tokens,
        "assets": assets,
    }


class _DefaultHttpClient:
    """Async aiohttp client helper for `llama-server` loopback endpoints."""

    def __init__(self, base_url: str, *, timeout_s: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    async def get_json(self, path: str) -> tuple[int, dict[str, Any]]:
        timeout = ClientTimeout(total=self._timeout_s)
        async with ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.get(self._base_url + path, allow_redirects=False) as resp:
                data = await resp.json(content_type=None)
                return resp.status, data if isinstance(data, dict) else {"data": data}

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
                return resp.status, data if isinstance(data, dict) else {"data": data}


def _extract_model_entry(models_doc: Any, model_id: str) -> dict[str, Any] | None:
    if not isinstance(models_doc, dict):
        return None
    items = models_doc.get("data")
    if not isinstance(items, list):
        return None
    for entry in items:
        if isinstance(entry, dict) and entry.get("id") == model_id:
            return entry
    return None


def _extract_model_status_value(entry: dict[str, Any] | None) -> str:
    if not isinstance(entry, dict):
        return "missing"
    status = entry.get("status")
    if isinstance(status, dict):
        val = status.get("value")
        if isinstance(val, str) and val:
            return val
    return "unknown"


class LlamaCppLinuxAdapter:
    """Async `ggml-org/llama.cpp` Router Mode adapter implementing the `HandoffController` contract."""

    vram_elastic: bool = False

    def __init__(
        self,
        launch_spec: LlamaCppLaunchSpec,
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
        clock: Callable[[], float] = time.monotonic,
        async_sleep: Callable[[float], Any] = asyncio.sleep,
        ready_timeout_s: float = 300.0,
        unload_timeout_s: float = 30.0,
        require_low_ram_flags: bool | None = None,
        check_assets_on_start: bool = True,
        write_preset_on_start: bool = True,
        state_dir: Path | str | None = None,
    ) -> None:
        self.spec = launch_spec
        self._ops = posix_ops or (job._ops if job is not None else PosixOps())
        self.job = job or PosixJob("llamacpp-linux-owner", ops=self._ops, cleanup_on_exit=False)
        self._nvml_reader = nvml_reader
        self._nvml_factory = nvml_factory
        self._owns_nvml = False
        self.device_index = int(device_index)
        self._http = http_client or _DefaultHttpClient(f"http://{launch_spec.host}:{launch_spec.port}")
        self._proc_meminfo_path = Path(proc_meminfo_path)
        self._cgroup_dir = Path(cgroup_dir) if cgroup_dir is not None else None
        self._memory_reader = memory_reader
        self._port_free_fn = port_free_fn or is_port_free
        self._scheduler_probe = scheduler_probe
        self._clock = clock
        self._async_sleep = async_sleep
        if not _is_finite_number(ready_timeout_s) or float(ready_timeout_s) <= 0:
            raise ValueError(f"ready_timeout_s must be finite and > 0, got {ready_timeout_s!r}")
        if not _is_finite_number(unload_timeout_s) or float(unload_timeout_s) <= 0:
            raise ValueError(f"unload_timeout_s must be finite and > 0, got {unload_timeout_s!r}")
        self.ready_timeout_s = float(ready_timeout_s)
        self.unload_timeout_s = float(unload_timeout_s)
        self._require_low_ram_flags = (
            bool(launch_spec.low_ram_t4) if require_low_ram_flags is None else bool(require_low_ram_flags)
        )
        self._check_assets_on_start = bool(check_assets_on_start)
        self._write_preset_on_start = bool(write_preset_on_start)
        self._state_dir = Path(state_dir) if state_dir is not None else None

        self._lifecycle_lock = asyncio.Lock()
        self._pgid_lock = threading.Lock()
        self._handle: PosixProcessHandle | None = None
        self._current_identity: dict[str, Any] | None = None
        self._previous_owner_id: str | None = None
        self._tracked_descendant_pgids: set[int] = set()
        self._released_proof: dict[str, Any] | None = None
        self._startup_failure: str | None = None
        self._startup_barrier_held: bool = True

    @property
    def owner_id(self) -> str | None:
        if self._current_identity is None:
            return None
        val = self._current_identity.get("owner_id")
        return str(val) if isinstance(val, str) else None

    def bind_scheduler_probe(self, probe: Callable[[], dict[str, Any]]) -> None:
        """Bind a gateway scheduler probe used to verify idle state before Router unload."""
        self._scheduler_probe = probe

    def owned_pgids(self) -> set[int]:
        """Return thread-safe live PGIDs owned by this adapter (router handle + live descendant PGIDs)."""
        pgids = set(self.job.owned_pgids())
        with self._pgid_lock:
            if self._handle is not None:
                for desc_pgid in list(self._tracked_descendant_pgids):
                    if desc_pgid not in pgids and self.job._is_descendant_pgid_live(desc_pgid):
                        if self._ops.list_pgid_pids(desc_pgid):
                            pgids.add(desc_pgid)
            self._tracked_descendant_pgids.update(pgids)
        return {int(g) for g in pgids if int(g) > 0}

    def _get_nvml_reader(self) -> LinuxNvmlReader:
        if self._nvml_reader is None:
            self._nvml_reader = self._nvml_factory() if self._nvml_factory is not None else LinuxNvmlReader()
            self._owns_nvml = True
        return self._nvml_reader

    def validate_config(self) -> dict[str, Any]:
        return validate_llamacpp_config(
            self.spec,
            require_low_ram_flags=self._require_low_ram_flags,
            check_assets=self._check_assets_on_start,
        )

    def _persist_owner_record(self, record: dict[str, Any]) -> None:
        if self._state_dir is None:
            return
        self._state_dir.mkdir(parents=True, exist_ok=True)
        target = self._state_dir / "runtime-owner.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)

    def _write_preset_atomic(self) -> None:
        target = self.spec.preset_path
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(self.spec.render_preset_ini().encode("utf-8"))
        os.replace(tmp, target)

    def _check_port_free(self) -> bool:
        return bool(self._port_free_fn(self.spec.port, self.spec.host))

    async def _post_json(self, path: str, payload: dict[str, Any], *, timeout_s: float) -> tuple[int, dict[str, Any]]:
        try:
            return await self._http.post_json(path, payload, timeout_s=timeout_s)
        except TypeError:
            return await self._http.post_json(path, payload)

    async def prepare_parked(self) -> dict[str, Any]:
        """Verify cold-park preconditions without spawning `llama-server`."""
        async with self._lifecycle_lock:
            if self._startup_failure is not None:
                raise LlamaCppStartupError(f"Previous startup failed: {self._startup_failure}")
            if self._handle is not None or self._current_identity is not None:
                raise LlamaCppAdapterError("Cannot prepare_parked while llama-server owner is active")
            if self.job.active_pids():
                raise LlamaCppAdapterError("Cannot prepare_parked while PosixJob has active processes")
            self.validate_config()
            if not self._check_port_free():
                raise LlamaCppStartupError(
                    f"Cannot prepare_parked: backend port {self.spec.host}:{self.spec.port} is occupied"
                )
            self._startup_barrier_held = True
            return {
                "state": "parked",
                "backend_kind": "llamacpp",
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
                "release": deepcopy(self._released_proof),
            }

    async def status(self) -> dict[str, Any]:
        """Probe router process liveness, `/health`, and `/models` load state."""
        if self._handle is None or self._current_identity is None:
            return {
                "state": "stopped",
                "backend_kind": "llamacpp",
                "running": False,
                "ready": False,
                "loaded": False,
                "owner_id": None,
                "port": self.spec.port,
                "cleanup_confirmed": self._released_proof is not None,
                "processes": {"active": []},
            }

        if not self._handle.verify_identity() or self._handle.poll() is not None:
            return {
                "state": "owner_exited",
                "backend_kind": "llamacpp",
                "running": False,
                "ready": False,
                "loaded": False,
                "owner_id": self._current_identity.get("owner_id"),
                "owner": deepcopy(self._current_identity.get("owner")),
                "port": self.spec.port,
                "cleanup_confirmed": False,
                "processes": {"active": sorted(self.job.active_pids())},
            }

        health_code = 0
        health_body: dict[str, Any] = {}
        model_entry: dict[str, Any] | None = None
        model_status = "unreachable"
        try:
            health_code, health_body = await self._http.get_json("/health")
            m_code, m_body = await self._http.get_json("/models")
            if m_code == 200:
                model_entry = _extract_model_entry(m_body, self.spec.model_id)
                model_status = _extract_model_status_value(model_entry)
        except Exception:
            model_status = "unreachable"

        loaded = health_code == 200 and model_status == "loaded"
        state = "ready" if loaded else model_status
        return {
            "state": state,
            "backend_kind": "llamacpp",
            "running": True,
            "ready": loaded,
            "loaded": loaded,
            "owner_id": self._current_identity["owner_id"],
            "owner": deepcopy(self._current_identity["owner"]),
            "port": self.spec.port,
            "model_id": self.spec.model_id,
            "model_status": model_status,
            "health": {"http_status": health_code, "body": health_body},
            "models_entry": deepcopy(model_entry),
            "processes": {"active": sorted(self.job.active_pids())},
        }

    async def start(self) -> dict[str, Any]:
        """Launch `llama-server` Router Mode in a `PosixJob`, load the locked model, and verify readiness."""
        async with self._lifecycle_lock:
            if self._startup_failure is not None:
                raise LlamaCppStartupError(f"Adapter faulted from prior startup error: {self._startup_failure}")
            if self._handle is not None or self._current_identity is not None:
                raise LlamaCppAdapterError("LlamaCppLinuxAdapter already has an active owner")
            if self.job.active_pids():
                raise LlamaCppAdapterError("PosixJob is not empty before llama-server start")
            if not self._check_port_free():
                raise LlamaCppStartupError(
                    f"Backend port {self.spec.host}:{self.spec.port} is already occupied"
                )

            self.validate_config()
            if self._write_preset_on_start:
                self._write_preset_atomic()

            owner_id = f"llamacpp-{uuid.uuid4().hex}"
            while owner_id == self._previous_owner_id:
                owner_id = f"llamacpp-{uuid.uuid4().hex}"

            cmd = self.spec.build_command()
            env = self.spec.build_env()
            handle: PosixProcessHandle | None = None
            try:
                handle = self.job.spawn(
                    cmd,
                    cwd=self.spec.cwd,
                    env=env,
                    start_new_session=True,
                    memory_limit_bytes=self.spec.memory_limit_bytes,
                    label="llama-server-router",
                )
                self._handle = handle
                self._released_proof = None
                self._startup_barrier_held = False
                owner_info = {
                    "pid": handle.pid,
                    "pgid": handle.pgid,
                    "starttime_ticks": handle.starttime_ticks,
                    "port": self.spec.port,
                    "host": self.spec.host,
                }
                self._current_identity = {
                    "owner_id": owner_id,
                    "backend_kind": "llamacpp",
                    "model_id": self.spec.model_id,
                    "owner": owner_info,
                }
                self._persist_owner_record(
                    {
                        "active": True,
                        "backend_kind": "llamacpp",
                        "owner_id": owner_id,
                        "pid": handle.pid,
                        "pgid": handle.pgid,
                        "starttime_ticks": handle.starttime_ticks,
                        "port": self.spec.port,
                        "host": self.spec.host,
                        "model_id": self.spec.model_id,
                        "preset_path": str(self.spec.preset_path),
                    }
                )

                deadline = self._clock() + self.ready_timeout_s

                # Phase 1: wait for router /health 200
                health_ok = False
                while self._clock() < deadline:
                    if handle.poll() is not None:
                        raise LlamaCppStartupError(
                            f"llama-server exited before /health ready (rc={handle.poll()})"
                        )
                    try:
                        h_code, h_body = await self._http.get_json("/health")
                        if h_code == 200 and h_body.get("status") == "ok":
                            health_ok = True
                            break
                    except Exception:
                        pass
                    await self._async_sleep(0.05)
                if not health_ok:
                    raise LlamaCppStartupError(
                        f"Timed out waiting for llama-server /health within {self.ready_timeout_s}s"
                    )

                # Phase 2: trigger POST /models/load if currently unloaded
                m_code, m_body = await self._http.get_json("/models")
                if m_code != 200:
                    raise LlamaCppStartupError(f"GET /models failed during startup: HTTP {m_code}")
                entry = _extract_model_entry(m_body, self.spec.model_id)
                if entry is None:
                    raise LlamaCppStartupError(
                        f"Configured model_id {self.spec.model_id!r} absent from router GET /models"
                    )
                model_state = _extract_model_status_value(entry)
                if model_state == "unloaded":
                    l_code, l_body = await self._post_json(
                        "/models/load",
                        {"model": self.spec.model_id},
                        timeout_s=min(30.0, max(5.0, deadline - self._clock())),
                    )
                    if l_code not in (200, 400):
                        raise LlamaCppStartupError(
                            f"POST /models/load rejected ({l_code}): {l_body}"
                        )

                # Phase 3: poll GET /models until status.value == "loaded"
                last_entry = entry
                while self._clock() < deadline:
                    if handle.poll() is not None:
                        raise LlamaCppStartupError(
                            f"llama-server exited while loading {self.spec.model_id!r} (rc={handle.poll()})"
                        )
                    m_code, m_body = await self._http.get_json("/models")
                    if m_code == 200:
                        last_entry = _extract_model_entry(m_body, self.spec.model_id)
                        st = last_entry.get("status", {}) if isinstance(last_entry, dict) else {}
                        val = _extract_model_status_value(last_entry)
                        if val == "loaded":
                            break
                        if isinstance(st, dict) and st.get("failed") is True:
                            raise LlamaCppStartupError(
                                f"Router failed to load {self.spec.model_id!r}: {st}"
                            )
                    await self._async_sleep(0.05)
                else:
                    raise LlamaCppStartupError(
                        f"Timed out waiting for model {self.spec.model_id!r} to reach loaded state: {last_entry}"
                    )

                discovered = self.owned_pgids()
                descendant_pgids = sorted(g for g in discovered if g != handle.pgid)
                self._persist_owner_record(
                    {
                        "active": True,
                        "backend_kind": "llamacpp",
                        "owner_id": owner_id,
                        "pid": handle.pid,
                        "pgid": handle.pgid,
                        "starttime_ticks": handle.starttime_ticks,
                        "descendant_pgids": descendant_pgids,
                        "port": self.spec.port,
                        "host": self.spec.host,
                        "model_id": self.spec.model_id,
                        "preset_path": str(self.spec.preset_path),
                    }
                )
                return {
                    "state": "ready",
                    "backend_kind": "llamacpp",
                    "running": True,
                    "ready": True,
                    "loaded": True,
                    "owner_id": owner_id,
                    "owner": deepcopy(owner_info),
                    "model_id": self.spec.model_id,
                    "model_status": "loaded",
                    "models_entry": deepcopy(last_entry),
                    "port": self.spec.port,
                    "descendant_pgids": descendant_pgids,
                }
            except BaseException as exc:
                self._startup_failure = f"{type(exc).__name__}: {exc}"
                try:
                    await asyncio.to_thread(self.job.terminate_all, grace_s=min(10.0, self.spec.shutdown_timeout_s))
                finally:
                    if handle is not None:
                        self._persist_owner_record(
                            {
                                "active": False,
                                "backend_kind": "llamacpp",
                                "owner_id": owner_id,
                                "pid": handle.pid,
                                "pgid": handle.pgid,
                                "starttime_ticks": handle.starttime_ticks,
                                "port": self.spec.port,
                                "host": self.spec.host,
                                "startup_error": self._startup_failure,
                            }
                        )
                        handle.close()
                    self._handle = None
                    self._current_identity = None
                    with self._pgid_lock:
                        self._tracked_descendant_pgids.clear()
                    self._startup_barrier_held = True
                if isinstance(exc, LlamaCppAdapterError):
                    raise
                raise LlamaCppStartupError(f"llama-server startup failed: {exc}") from exc

    async def _unload_router_model(self, *, timeout_s: float) -> dict[str, Any]:
        """Invoke `POST /models/unload?wait=1` plus defensive `GET /models` fallback poll."""
        deadline = self._clock() + max(0.5, float(timeout_s))
        u_code, u_body = await self._post_json(
            "/models/unload?wait=1",
            {"model": self.spec.model_id},
            timeout_s=max(1.0, deadline - self._clock()),
        )
        if u_code not in (200, 400, 404):
            raise LlamaCppReleaseError(f"POST /models/unload?wait=1 failed ({u_code}): {u_body}")

        # Defensive fallback poll required for b13171 prebuilts (which predate PR #34351 sync wait).
        polls = 0
        sync_wait_confirmed = False
        while True:
            m_code, m_body = await self._http.get_json("/models")
            if m_code == 200:
                entry = _extract_model_entry(m_body, self.spec.model_id)
                val = _extract_model_status_value(entry)
                if val in ("unloaded", "missing"):
                    sync_wait_confirmed = polls == 0
                    break
            polls += 1
            if self._clock() >= deadline:
                raise LlamaCppReleaseError(
                    f"Timed out waiting for router model {self.spec.model_id!r} to unload"
                )
            await self._async_sleep(0.05)

        return {
            "http_status": u_code,
            "response": u_body,
            "sync_wait_confirmed": sync_wait_confirmed,
            "fallback_poll_iterations": polls,
        }

    async def unload_model(self, *, timeout_s: float | None = None) -> dict[str, Any]:
        """Tier-2 router model park: unload model (releasing 100% VRAM/model RAM) while keeping router alive."""
        async with self._lifecycle_lock:
            if self._handle is None or self._current_identity is None:
                raise LlamaCppReleaseError("Cannot unload_model without an active llama-server router")
            if self._scheduler_probe is not None:
                probe = self._scheduler_probe()
                if probe.get("active", 0) or probe.get("pending", 0):
                    raise LlamaCppReleaseError(
                        f"Cannot unload_model while gateway FIFO has active/pending work: {probe}"
                    )
            eff_timeout = self.unload_timeout_s if timeout_s is None else float(timeout_s)
            unload_info = await self._unload_router_model(timeout_s=eff_timeout)
            vram_free_mib: float | None = None
            try:
                vram_free_mib = float(self._get_nvml_reader().sample(self.device_index).free_mib)
            except Exception:
                vram_free_mib = None
            return {
                "tier": "tier2_router_model_unload",
                "backend_kind": "llamacpp",
                "model_id": self.spec.model_id,
                "unloaded": True,
                "router_running": True,
                "vram_free_mib": vram_free_mib,
                **unload_info,
            }

    async def load_model(self, *, timeout_s: float | None = None) -> dict[str, Any]:
        """Tier-2 router model resume: reload model on an already-running `llama-server` router."""
        async with self._lifecycle_lock:
            if self._handle is None or self._current_identity is None:
                raise LlamaCppStartupError("Cannot load_model without an active llama-server router")
            eff_timeout = self.ready_timeout_s if timeout_s is None else float(timeout_s)
            deadline = self._clock() + max(0.5, eff_timeout)
            l_code, l_body = await self._post_json(
                "/models/load",
                {"model": self.spec.model_id},
                timeout_s=min(30.0, max(1.0, deadline - self._clock())),
            )
            if l_code not in (200, 400):
                raise LlamaCppStartupError(f"POST /models/load failed ({l_code}): {l_body}")
            last_entry = None
            while self._clock() < deadline:
                if self._handle.poll() is not None:
                    raise LlamaCppStartupError(
                        f"llama-server exited during load_model (rc={self._handle.poll()})"
                    )
                m_code, m_body = await self._http.get_json("/models")
                if m_code == 200:
                    last_entry = _extract_model_entry(m_body, self.spec.model_id)
                    st = last_entry.get("status", {}) if isinstance(last_entry, dict) else {}
                    if _extract_model_status_value(last_entry) == "loaded":
                        return {
                            "tier": "tier2_router_model_load",
                            "backend_kind": "llamacpp",
                            "model_id": self.spec.model_id,
                            "loaded": True,
                            "ready": True,
                            "model_status": "loaded",
                            "models_entry": deepcopy(last_entry),
                        }
                    if isinstance(st, dict) and st.get("failed") is True:
                        raise LlamaCppStartupError(f"Router load_model failed: {st}")
                await self._async_sleep(0.05)
            raise LlamaCppStartupError(
                f"Timed out waiting for load_model({self.spec.model_id!r}): {last_entry}"
            )

    async def stop(self, expected_identity: dict[str, Any] | str) -> dict[str, Any]:
        """Tier-2 full stop: graceful router unload + PGID termination + port-free proof."""
        async with self._lifecycle_lock:
            expected_id = (
                expected_identity
                if isinstance(expected_identity, str)
                else expected_identity.get("owner_id")
            )
            if self._current_identity is None or self._current_identity.get("owner_id") != expected_id:
                raise LlamaCppReleaseError("Stop requires the exact active llama-server owner_id")
            if isinstance(expected_identity, dict):
                exp_owner = expected_identity.get("owner")
                cur_owner = self._current_identity.get("owner")
                if exp_owner is not None and (
                    exp_owner.get("pid") != cur_owner.get("pid")
                    or exp_owner.get("pgid") != cur_owner.get("pgid")
                    or exp_owner.get("starttime_ticks") != cur_owner.get("starttime_ticks")
                ):
                    raise LlamaCppReleaseError("Requested stop owner process identity differs")

            if self._released_proof is not None:
                return deepcopy(self._released_proof)
            if self._handle is None:
                raise LlamaCppReleaseError("No retained PosixProcessHandle for active llama-server owner")

            pre_stop_pgids = self.owned_pgids()

            # Step A: best-effort graceful Router Mode unload so worker CUDA contexts close cleanly
            model_unloaded = False
            try:
                await self._unload_router_model(
                    timeout_s=min(self.unload_timeout_s, max(1.0, self.spec.shutdown_timeout_s * 0.5))
                )
                model_unloaded = True
            except Exception:
                model_unloaded = False

            # Step B: terminate entire PosixJob + verify zero remaining PGID PIDs & free port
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
                raise LlamaCppReleaseError(
                    f"llama-server PGID release not confirmed: {term_proof}, "
                    f"remaining_pgid_pids={sorted(remaining_pgid_pids)}"
                )

            port_free = self._check_port_free()
            if not port_free:
                raise LlamaCppReleaseError(
                    f"llama-server PGID/port release not confirmed: {term_proof}, port_free={port_free}"
                )

            with self._pgid_lock:
                tracked_descendant_pgids = sorted(g for g in tracked_pgids if g != self._handle.pgid)
                self._tracked_descendant_pgids.clear()

            pid = self._handle.pid
            pgid = self._handle.pgid
            starttime = self._handle.starttime_ticks
            self._handle.close()
            self._previous_owner_id = expected_id
            self._persist_owner_record(
                {
                    "active": False,
                    "backend_kind": "llamacpp",
                    "owner_id": expected_id,
                    "pid": pid,
                    "pgid": pgid,
                    "starttime_ticks": starttime,
                    "descendant_pgids": tracked_descendant_pgids,
                    "port": self.spec.port,
                    "host": self.spec.host,
                    "cleanup_confirmed": True,
                }
            )
            self._handle = None
            self._current_identity = None
            self._startup_barrier_held = True
            proof = {
                "owner_id": expected_id,
                "backend_kind": "llamacpp",
                "released": True,
                "cleanup_confirmed": True,
                "retained_processes": retained,
                "confirmed_process_exits": confirmed,
                "port_free": True,
                "model_unloaded": model_unloaded,
                "handles": deepcopy(term_proof["handles"]),
                "descendant_pgids": tracked_descendant_pgids,
                "remaining_pgid_pids": [],
                "remaining_cgroup_pids": [],
                "scope": "Tier-2 llama-server router unload, PGID termination, and port release verified",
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
        gpu: NvmlDeviceSnapshot = self._get_nvml_reader().sample(self.device_index)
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

    async def shrink_vram(
        self,
        reserve_mib: int | None,
        *,
        device: int | None = None,
        verify_timeout_s: float = 2.0,
    ) -> dict[str, Any]:
        """Fail closed: `llama-server` does not support in-place Tier-1 elastic VRAM shrink."""
        del reserve_mib, device, verify_timeout_s
        raise LlamaCppUnsupportedOperationError(
            "llama-server does not support Tier-1 elastic VRAM shrink; use Tier-2 unload_model() or stop() instead"
        )

    async def restore_vram(self, *, device: int | None = None) -> dict[str, Any]:
        """Fail closed: `llama-server` does not support in-place Tier-1 elastic VRAM restore."""
        del device
        raise LlamaCppUnsupportedOperationError(
            "llama-server does not support Tier-1 elastic VRAM restore; use Tier-2 load_model() or start() instead"
        )

    async def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
        if self._owns_nvml and self._nvml_reader is not None:
            self._nvml_reader.close()
            self._nvml_reader = None
            self._owns_nvml = False


__all__ = [
    "ALLOWED_LAZY_MODES",
    "ALLOWED_LOAD_MODES",
    "ALLOWED_SPLIT_MODES",
    "ContainerMemorySnapshot",
    "DEFAULT_L4_MOE_CACHE_MIB",
    "DEFAULT_LLAMACPP_HOST",
    "DEFAULT_LLAMACPP_PORT",
    "DEFAULT_MODEL_ID",
    "DEFAULT_T4_MOE_CACHE_MIB",
    "FORBIDDEN_LEGACY_FLAGS",
    "LlamaCppAdapterError",
    "LlamaCppConfigError",
    "LlamaCppLaunchSpec",
    "LlamaCppLinuxAdapter",
    "LlamaCppReleaseError",
    "LlamaCppStartupError",
    "LlamaCppUnsupportedOperationError",
    "LlamaCppVramError",
    "REQUIRED_KV_CACHE_TYPE",
    "REQUIRED_MAX_CONTEXT",
    "REQUIRED_MAX_TOKENS",
    "REQUIRED_REASONING",
    "REQUIRED_REASONING_BUDGET_TOKENS",
    "REQUIRED_REASONING_EFFORT",
    "REQUIRED_REASONING_FORMAT",
    "discover_split_gguf_shards",
    "parse_proc_meminfo",
    "read_cgroup_v2_memory",
    "read_container_memory",
    "validate_llamacpp_assets",
    "validate_llamacpp_config",
]
