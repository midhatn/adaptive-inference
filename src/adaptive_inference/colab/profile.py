# SPDX-License-Identifier: Apache-2.0
"""Colab T4/L4 deployment profile, tool binary pinning, and isolated wheel RECORD verification.

Implements `ColabProfile` (`adaptive.colab.linux-agent.v1`) for Google Colab T4
and L4 runtimes using Strata `v0.2.29` (`IQ3_S` checkpoint
`ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF`), Hermes `v0.23.6`, and ComfyUI
`v0.47.4`.

`verify_colab_wheel_installation` verifies regular-wheel `RECORD` SHA-256 digests
and dependency pins (`aiohttp==3.14.5`, `psutil==7.2.2`) inside isolated `uv`/venv
environments (`sys.prefix != sys.base_prefix` is permitted), while strictly
refusing editable installs and dirty checkout-injected module paths.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
from importlib import metadata
import json
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from adaptive_inference.config import Config
from adaptive_inference.handoff import ToolRequirements

COLAB_PROFILE_SCHEMA = "adaptive.colab.linux-agent.v1"
DEFAULT_BACKEND_KIND = "llamacpp"
SUPPORTED_BACKEND_KINDS: frozenset[str] = frozenset({"llamacpp", "strata"})
IQ3S_CHECKPOINT_REPO = "ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF"
IQ3S_QUANTIZATION = "IQ3_S"
LLAMACPP_TARGET_VERSION = "b13171"
STRATA_TARGET_VERSION = "0.2.29"
HERMES_TARGET_VERSION = "0.23.6"
COMFYUI_TARGET_VERSION = "0.47.4"

REQUIRED_MAX_CONTEXT = 65536
REQUIRED_MAX_TOKENS = 10923
REQUIRED_REASONING_EFFORT = "high"
REQUIRED_REASONING_BUDGET_TOKENS = 8192
REQUIRED_KV_CACHE_TYPE = "q8_0"
REQUIRED_PLE_IO = "direct"
DEFAULT_T4_MOE_CACHE_MIB = 6144
DEFAULT_L4_MOE_CACHE_MIB = 12288

REQUIRED_DEPENDENCY_PINS: dict[str, str] = {
    "aiohttp": "3.14.5",
    "psutil": "7.2.2",
}

REQUIRED_COLAB_WHEEL_MODULES: frozenset[str] = frozenset(
    {
        "__init__.py",
        "config.py",
        "gateway.py",
        "handoff.py",
        "task_spec.py",
        "task_store.py",
        "colab/__init__.py",
        "colab/posix_process.py",
        "colab/nvml_linux.py",
        "colab/boot_state.py",
        "colab/llamacpp_adapter.py",
        "colab/strata_adapter.py",
        "colab/linux_activity.py",
        "colab/colab_host.py",
        "colab/linux_recipes.py",
        "colab/hermes_bridge.py",
        "colab/profile.py",
    }
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

T4_PRESET_ENVELOPE: dict[str, Any] = {
    "runtime_tier": "t4",
    "gpu_name": "Tesla T4",
    "vram_total_mib": 15360,
    "min_ram_gib": 10.0,
    "min_vram_mib": 12000.0,
    "min_disk_gib": 40.0,
    "restore_disk_gib": 2.0,
    "require_low_ram_flags": True,
    "comfy_media_capable": False,
    "default_load_mode": "mmap",
    "default_lazy_mode": "on",
    "default_cache_ram_mib": 0,
    "default_moe_cache_mib": DEFAULT_T4_MOE_CACHE_MIB,
    "default_moe_cache_cpu_share": 0.0,
    "restore_requirements": {"ram_gib": 4.0, "commit_gib": 4.0, "vram_mib": 8000.0},
}

L4_PRESET_ENVELOPE: dict[str, Any] = {
    "runtime_tier": "l4",
    "gpu_name": "NVIDIA L4",
    "vram_total_mib": 23034,
    "min_ram_gib": 32.0,
    "min_vram_mib": 18000.0,
    "min_disk_gib": 80.0,
    "restore_disk_gib": 4.0,
    "require_low_ram_flags": False,
    "comfy_media_capable": True,
    "default_load_mode": "auto",
    "default_lazy_mode": "auto",
    "default_cache_ram_mib": 0,
    "default_moe_cache_mib": DEFAULT_L4_MOE_CACHE_MIB,
    "default_moe_cache_cpu_share": 0.0,
    "restore_requirements": {"ram_gib": 6.0, "commit_gib": 6.0, "vram_mib": 10000.0},
}


class ColabProfileError(ValueError):
    """Raised when a ColabProfile or hardware envelope fails validation."""


class WheelVerificationError(RuntimeError):
    """Raised when wheel RECORD, dependency pins, or module origin checks fail."""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _validate_sha256(value: Any, label: str) -> str:
    if type(value) is not str or _SHA256_RE.fullmatch(value) is None:
        raise ColabProfileError(f"{label} must be a 64-char lowercase SHA-256 hex digest")
    return value


def _is_abs_path(p: Path) -> bool:
    return p.is_absolute() or PurePosixPath(p.as_posix()).is_absolute()


def _validate_abs_path(value: Any, label: str) -> Path:
    if isinstance(value, Path):
        p = value
    elif isinstance(value, str) and value.strip():
        p = Path(value)
    else:
        raise ColabProfileError(f"{label} must be a non-empty path")
    if not _is_abs_path(p):
        raise ColabProfileError(f"{label} must be an absolute path: {p}")
    return p


@dataclass(frozen=True)
class ToolBinaryPin:
    """Absolute path + SHA-256 pin for a Linux runtime tool binary."""

    name: str
    path: Path
    sha256: str

    def verify(self) -> Path:
        if not self.name or not isinstance(self.name, str):
            raise ColabProfileError("ToolBinaryPin requires a non-empty tool name")
        _validate_sha256(self.sha256, f"tool_pins[{self.name!r}].sha256")
        if not self.path.is_absolute():
            raise ColabProfileError(f"tool_pins[{self.name!r}].path must be absolute")
        resolved = self.path.resolve(strict=True)
        if not resolved.is_file():
            raise ColabProfileError(f"Pinned tool {self.name!r} is not a file: {self.path}")
        actual = _sha256_file(resolved)
        if actual != self.sha256:
            raise ColabProfileError(
                f"Pinned tool {self.name!r} SHA-256 mismatch: expected {self.sha256}, got {actual}"
            )
        return resolved

    def to_dict(self) -> dict[str, str]:
        return {"path": str(self.path), "sha256": self.sha256}


@dataclass(frozen=True)
class ColabProfile:
    """Validated deployment profile (`adaptive.colab.linux-agent.v1`) for Colab T4 & L4."""

    runtime_tier: str
    strata_dir: Path
    model_dir: Path
    pack_dir: Path
    local_state_dir: Path
    gateway: Config
    persist_dir: Path | None = None
    backend_kind: str = DEFAULT_BACKEND_KIND
    llamacpp_dir: Path = Path("/content/llama.cpp")
    llamacpp_version: str = LLAMACPP_TARGET_VERSION
    backend_port: int = 18098
    strata_port: int = 18098
    host_python: Path = Path("/content/ai_venv/bin/python")
    worker_python: Path = Path("/content/hermes-agent/.venv/bin/python")
    hermes_source_dir: Path = Path("/content/hermes-agent")
    strata_version: str = STRATA_TARGET_VERSION
    hermes_version: str = HERMES_TARGET_VERSION
    comfyui_version: str = COMFYUI_TARGET_VERSION
    model_repo: str = IQ3S_CHECKPOINT_REPO
    quantization: str = IQ3S_QUANTIZATION
    max_context: int = REQUIRED_MAX_CONTEXT
    max_tokens: int = REQUIRED_MAX_TOKENS
    reasoning_effort: str = REQUIRED_REASONING_EFFORT
    reasoning_budget_tokens: int = REQUIRED_REASONING_BUDGET_TOKENS
    kv_cache_type: str = REQUIRED_KV_CACHE_TYPE
    load_mode: str = "mmap"
    lazy_mode: str = "on"
    cache_ram_mib: int = 0
    moe_cache_mib: int = DEFAULT_T4_MOE_CACHE_MIB
    moe_cache_cpu_share: float = 0.0
    no_mmproj_offload: bool = True
    split_mode: str = "layer"
    tensor_split: str | None = None
    experimental_speed_projection: bool = False
    ple_io: str = REQUIRED_PLE_IO
    vram_elastic: bool = False
    require_regular_wheel: bool = True
    tool_pins: dict[str, ToolBinaryPin] = field(default_factory=dict)
    restore_requirements: ToolRequirements = ToolRequirements(ram_gib=4.0, commit_gib=4.0, vram_mib=8000.0)
    dependency_pins: dict[str, str] = field(default_factory=lambda: dict(REQUIRED_DEPENDENCY_PINS))

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if self.runtime_tier not in ("t4", "l4"):
            raise ColabProfileError(f"Unsupported runtime_tier {self.runtime_tier!r}; expected 't4' or 'l4'")
        if self.backend_kind not in SUPPORTED_BACKEND_KINDS:
            raise ColabProfileError(
                f"Unsupported backend_kind {self.backend_kind!r}; expected one of {sorted(SUPPORTED_BACKEND_KINDS)}"
            )
        if self.hermes_version != HERMES_TARGET_VERSION:
            raise ColabProfileError(f"hermes_version must be {HERMES_TARGET_VERSION!r}")
        if self.comfyui_version != COMFYUI_TARGET_VERSION:
            raise ColabProfileError(f"comfyui_version must be {COMFYUI_TARGET_VERSION!r}")
        if self.model_repo != IQ3S_CHECKPOINT_REPO or self.quantization != IQ3S_QUANTIZATION:
            raise ColabProfileError(
                f"Profile must preserve {IQ3S_CHECKPOINT_REPO} ({IQ3S_QUANTIZATION})"
            )
        if type(self.max_context) is not int or self.max_context != REQUIRED_MAX_CONTEXT:
            raise ColabProfileError(f"max_context must remain {REQUIRED_MAX_CONTEXT}")
        if type(self.max_tokens) is not int or self.max_tokens != REQUIRED_MAX_TOKENS:
            raise ColabProfileError(f"max_tokens must remain {REQUIRED_MAX_TOKENS}")
        if self.reasoning_effort != REQUIRED_REASONING_EFFORT:
            raise ColabProfileError(f"reasoning_effort must remain {REQUIRED_REASONING_EFFORT!r}")
        if (
            type(self.reasoning_budget_tokens) is not int
            or self.reasoning_budget_tokens != REQUIRED_REASONING_BUDGET_TOKENS
        ):
            raise ColabProfileError(
                f"reasoning_budget_tokens must remain {REQUIRED_REASONING_BUDGET_TOKENS}"
            )
        if self.experimental_speed_projection is not False:
            raise ColabProfileError("experimental_speed_projection must remain False")

        if self.backend_kind == "llamacpp":
            if self.llamacpp_version != LLAMACPP_TARGET_VERSION:
                raise ColabProfileError(f"llamacpp_version must be {LLAMACPP_TARGET_VERSION!r}")
            if self.kv_cache_type != REQUIRED_KV_CACHE_TYPE:
                raise ColabProfileError(f"kv_cache_type must remain {REQUIRED_KV_CACHE_TYPE!r}")
            if self.load_mode == "dio":
                raise ColabProfileError("load_mode='dio' is forbidden (breaks moe_cache_reader O_DIRECT)")
            if self.load_mode not in ("mmap", "auto"):
                raise ColabProfileError(f"load_mode must be 'mmap' or 'auto', got {self.load_mode!r}")
            if self.runtime_tier == "t4" and self.load_mode != "mmap":
                raise ColabProfileError(f"T4 profile requires load_mode='mmap', got {self.load_mode!r}")
            if self.lazy_mode not in ("on", "auto"):
                raise ColabProfileError(f"lazy_mode must be 'on' or 'auto', got {self.lazy_mode!r}")
            if self.runtime_tier == "t4" and self.lazy_mode != "on":
                raise ColabProfileError(f"T4 profile requires lazy_mode='on', got {self.lazy_mode!r}")
            if type(self.cache_ram_mib) is not int or self.cache_ram_mib < 0:
                raise ColabProfileError(f"cache_ram_mib must be an integer >= 0, got {self.cache_ram_mib!r}")
            if self.runtime_tier == "t4" and self.cache_ram_mib != 0:
                raise ColabProfileError(f"T4 profile requires cache_ram_mib=0, got {self.cache_ram_mib!r}")
            if type(self.moe_cache_mib) is not int or self.moe_cache_mib < 0:
                raise ColabProfileError(f"moe_cache_mib must be an integer >= 0, got {self.moe_cache_mib!r}")
            if (
                not isinstance(self.moe_cache_cpu_share, (int, float))
                or isinstance(self.moe_cache_cpu_share, bool)
                or not 0.0 <= float(self.moe_cache_cpu_share) <= 1.0
            ):
                raise ColabProfileError(f"moe_cache_cpu_share must be in [0.0, 1.0], got {self.moe_cache_cpu_share!r}")
            if self.runtime_tier == "t4" and float(self.moe_cache_cpu_share) != 0.0:
                raise ColabProfileError(f"T4 profile requires moe_cache_cpu_share=0.0, got {self.moe_cache_cpu_share!r}")
            if self.no_mmproj_offload is not True:
                raise ColabProfileError("no_mmproj_offload must remain True (vision projector stays on CPU)")
            if self.vram_elastic is not False:
                raise ColabProfileError("llamacpp backend does not support Tier-1 vram_elastic; must be False")
            if self.split_mode not in ("none", "layer", "row", "tensor"):
                raise ColabProfileError(f"Unsupported split_mode {self.split_mode!r}")
        else:
            if self.strata_version != STRATA_TARGET_VERSION:
                raise ColabProfileError(f"strata_version must be {STRATA_TARGET_VERSION!r}")
            if self.ple_io != REQUIRED_PLE_IO:
                raise ColabProfileError(f"ple_io must remain {REQUIRED_PLE_IO!r}")

        for p, label in (
            (self.llamacpp_dir, "llamacpp_dir"),
            (self.strata_dir, "strata_dir"),
            (self.model_dir, "model_dir"),
            (self.pack_dir, "pack_dir"),
            (self.local_state_dir, "local_state_dir"),
            (self.host_python, "host_python"),
            (self.worker_python, "worker_python"),
            (self.hermes_source_dir, "hermes_source_dir"),
        ):
            if not isinstance(p, Path) or not _is_abs_path(p):
                raise ColabProfileError(f"{label} must be an absolute Path")
        if self.persist_dir is not None and (not isinstance(self.persist_dir, Path) or not _is_abs_path(self.persist_dir)):
            raise ColabProfileError("persist_dir must be None or an absolute Path")

        if not isinstance(self.gateway, Config):
            raise ColabProfileError("gateway must be a validated Config instance")
        self.gateway.validate()
        if self.gateway.backend_kind != self.backend_kind:
            raise ColabProfileError(
                f"ColabProfile backend_kind={self.backend_kind!r} disagrees with gateway.backend_kind={self.gateway.backend_kind!r}"
            )
        parsed_backend = urlsplit(self.gateway.backend_url)
        effective_port = self.backend_port if self.backend_kind == "llamacpp" else self.strata_port
        if (
            self.gateway.host != "127.0.0.1"
            or parsed_backend.hostname != "127.0.0.1"
            or parsed_backend.port != effective_port
            or self.gateway.port == effective_port
        ):
            raise ColabProfileError(
                f"Gateway must bind loopback 127.0.0.1 != backend port {effective_port} and target 127.0.0.1:{effective_port}"
            )
        if not isinstance(self.restore_requirements, ToolRequirements):
            raise ColabProfileError("restore_requirements must be ToolRequirements")
        for key, expected_ver in REQUIRED_DEPENDENCY_PINS.items():
            if self.dependency_pins.get(key) != expected_ver:
                raise ColabProfileError(
                    f"dependency_pins[{key!r}] must be {expected_ver!r}"
                )
        for name, pin in self.tool_pins.items():
            if not isinstance(pin, ToolBinaryPin) or pin.name != name:
                raise ColabProfileError(f"Invalid ToolBinaryPin entry for {name!r}")
            _validate_sha256(pin.sha256, f"tool_pins[{name!r}].sha256")
            if not pin.path.is_absolute():
                raise ColabProfileError(f"tool_pins[{name!r}].path must be absolute")

    @property
    def hardware_envelope(self) -> dict[str, Any]:
        return deepcopy(T4_PRESET_ENVELOPE if self.runtime_tier == "t4" else L4_PRESET_ENVELOPE)

    @property
    def operational_restore_disk_gib(self) -> float:
        """Runtime local_dir disk headroom for Strata restore (distinct from fresh-install min_disk_gib)."""
        return float(self.hardware_envelope["restore_disk_gib"])

    @classmethod
    def t4_preset(
        cls,
        *,
        backend_kind: str = DEFAULT_BACKEND_KIND,
        llamacpp_dir: Path | str = "/content/llama.cpp",
        strata_dir: Path | str = "/content/strata",
        model_dir: Path | str = "/content/models/iq3_s",
        pack_dir: Path | str = "/content/packs/iq3_s",
        local_state_dir: Path | str = "/tmp/adaptive_state",
        persist_dir: Path | str | None = None,
        host_python: Path | str = "/content/ai_venv/bin/python",
        worker_python: Path | str = "/content/hermes-agent/.venv/bin/python",
        hermes_source_dir: Path | str = "/content/hermes-agent",
        gateway_port: int = 18100,
        backend_port: int | None = None,
        strata_port: int = 18098,
        moe_cache_mib: int | None = None,
        moe_cache_cpu_share: float | None = None,
        load_mode: str | None = None,
        lazy_mode: str | None = None,
        cache_ram_mib: int | None = None,
        split_mode: str = "layer",
        tensor_split: str | None = None,
        tool_pins: Mapping[str, ToolBinaryPin | Mapping[str, str]] | None = None,
    ) -> ColabProfile:
        return cls._build_preset(
            runtime_tier="t4",
            backend_kind=backend_kind,
            llamacpp_dir=llamacpp_dir,
            strata_dir=strata_dir,
            model_dir=model_dir,
            pack_dir=pack_dir,
            local_state_dir=local_state_dir,
            persist_dir=persist_dir,
            host_python=host_python,
            worker_python=worker_python,
            hermes_source_dir=hermes_source_dir,
            gateway_port=gateway_port,
            backend_port=backend_port,
            strata_port=strata_port,
            moe_cache_mib=moe_cache_mib,
            moe_cache_cpu_share=moe_cache_cpu_share,
            load_mode=load_mode,
            lazy_mode=lazy_mode,
            cache_ram_mib=cache_ram_mib,
            split_mode=split_mode,
            tensor_split=tensor_split,
            tool_pins=tool_pins,
        )

    @classmethod
    def l4_preset(
        cls,
        *,
        backend_kind: str = DEFAULT_BACKEND_KIND,
        llamacpp_dir: Path | str = "/content/llama.cpp",
        strata_dir: Path | str = "/content/strata",
        model_dir: Path | str = "/content/models/iq3_s",
        pack_dir: Path | str = "/content/packs/iq3_s",
        local_state_dir: Path | str = "/tmp/adaptive_state",
        persist_dir: Path | str | None = None,
        host_python: Path | str = "/content/ai_venv/bin/python",
        worker_python: Path | str = "/content/hermes-agent/.venv/bin/python",
        hermes_source_dir: Path | str = "/content/hermes-agent",
        gateway_port: int = 18100,
        backend_port: int | None = None,
        strata_port: int = 18098,
        moe_cache_mib: int | None = None,
        moe_cache_cpu_share: float | None = None,
        load_mode: str | None = None,
        lazy_mode: str | None = None,
        cache_ram_mib: int | None = None,
        split_mode: str = "layer",
        tensor_split: str | None = None,
        tool_pins: Mapping[str, ToolBinaryPin | Mapping[str, str]] | None = None,
    ) -> ColabProfile:
        return cls._build_preset(
            runtime_tier="l4",
            backend_kind=backend_kind,
            llamacpp_dir=llamacpp_dir,
            strata_dir=strata_dir,
            model_dir=model_dir,
            pack_dir=pack_dir,
            local_state_dir=local_state_dir,
            persist_dir=persist_dir,
            host_python=host_python,
            worker_python=worker_python,
            hermes_source_dir=hermes_source_dir,
            gateway_port=gateway_port,
            backend_port=backend_port,
            strata_port=strata_port,
            moe_cache_mib=moe_cache_mib,
            moe_cache_cpu_share=moe_cache_cpu_share,
            load_mode=load_mode,
            lazy_mode=lazy_mode,
            cache_ram_mib=cache_ram_mib,
            split_mode=split_mode,
            tensor_split=tensor_split,
            tool_pins=tool_pins,
        )

    @classmethod
    def _build_preset(
        cls,
        *,
        runtime_tier: str,
        backend_kind: str,
        llamacpp_dir: Path | str,
        strata_dir: Path | str,
        model_dir: Path | str,
        pack_dir: Path | str,
        local_state_dir: Path | str,
        persist_dir: Path | str | None,
        host_python: Path | str,
        worker_python: Path | str,
        hermes_source_dir: Path | str,
        gateway_port: int,
        backend_port: int | None,
        strata_port: int,
        moe_cache_mib: int | None,
        moe_cache_cpu_share: float | None,
        load_mode: str | None,
        lazy_mode: str | None,
        cache_ram_mib: int | None,
        split_mode: str,
        tensor_split: str | None,
        tool_pins: Mapping[str, ToolBinaryPin | Mapping[str, str]] | None,
    ) -> ColabProfile:
        env_spec = T4_PRESET_ENVELOPE if runtime_tier == "t4" else L4_PRESET_ENVELOPE
        rr = env_spec["restore_requirements"]
        resolved_port = int(strata_port if backend_port is None else backend_port)
        parsed_pins: dict[str, ToolBinaryPin] = {}
        if tool_pins:
            for k, v in tool_pins.items():
                if isinstance(v, ToolBinaryPin):
                    parsed_pins[k] = v
                else:
                    parsed_pins[k] = ToolBinaryPin(
                        name=k,
                        path=_validate_abs_path(v.get("path"), f"tool_pins[{k!r}].path"),
                        sha256=_validate_sha256(v.get("sha256"), f"tool_pins[{k!r}].sha256"),
                    )
        gw = Config(
            host="127.0.0.1",
            port=gateway_port,
            backend_kind=backend_kind,
            backend_url=f"http://127.0.0.1:{resolved_port}/v1",
            backend_revision=(
                f"llamacpp-{LLAMACPP_TARGET_VERSION}"
                if backend_kind == "llamacpp"
                else f"strata-{STRATA_TARGET_VERSION}"
            ),
        )
        return cls(
            runtime_tier=runtime_tier,
            backend_kind=backend_kind,
            llamacpp_dir=_validate_abs_path(llamacpp_dir, "llamacpp_dir"),
            strata_dir=_validate_abs_path(strata_dir, "strata_dir"),
            model_dir=_validate_abs_path(model_dir, "model_dir"),
            pack_dir=_validate_abs_path(pack_dir, "pack_dir"),
            local_state_dir=_validate_abs_path(local_state_dir, "local_state_dir"),
            persist_dir=_validate_abs_path(persist_dir, "persist_dir") if persist_dir is not None else None,
            host_python=_validate_abs_path(host_python, "host_python"),
            worker_python=_validate_abs_path(worker_python, "worker_python"),
            hermes_source_dir=_validate_abs_path(hermes_source_dir, "hermes_source_dir"),
            gateway=gw,
            backend_port=resolved_port,
            strata_port=resolved_port,
            load_mode=str(env_spec["default_load_mode"] if load_mode is None else load_mode),
            lazy_mode=str(env_spec["default_lazy_mode"] if lazy_mode is None else lazy_mode),
            cache_ram_mib=int(env_spec["default_cache_ram_mib"] if cache_ram_mib is None else cache_ram_mib),
            moe_cache_mib=int(env_spec["default_moe_cache_mib"] if moe_cache_mib is None else moe_cache_mib),
            moe_cache_cpu_share=float(
                env_spec["default_moe_cache_cpu_share"] if moe_cache_cpu_share is None else moe_cache_cpu_share
            ),
            no_mmproj_offload=True,
            split_mode=split_mode,
            tensor_split=tensor_split,
            vram_elastic=(backend_kind == "strata"),
            tool_pins=parsed_pins,
            restore_requirements=ToolRequirements(**rr),
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ColabProfile:
        if not isinstance(data, Mapping):
            raise ColabProfileError("ColabProfile payload must be a JSON object")
        if data.get("schema") != COLAB_PROFILE_SCHEMA:
            raise ColabProfileError(f"Unsupported profile schema {data.get('schema')!r}")

        gw_raw = data.get("gateway")
        if not isinstance(gw_raw, Mapping):
            raise ColabProfileError("Profile missing gateway section")
        gateway = Config.from_dict(dict(gw_raw))

        pins_raw = data.get("tool_pins", {})
        if not isinstance(pins_raw, Mapping):
            raise ColabProfileError("tool_pins must be a mapping")
        tool_pins: dict[str, ToolBinaryPin] = {}
        for name, entry in pins_raw.items():
            if not isinstance(entry, Mapping):
                raise ColabProfileError(f"tool_pins[{name!r}] must be an object")
            tool_pins[str(name)] = ToolBinaryPin(
                name=str(name),
                path=_validate_abs_path(entry.get("path"), f"tool_pins[{name!r}].path"),
                sha256=_validate_sha256(entry.get("sha256"), f"tool_pins[{name!r}].sha256"),
            )

        rr_raw = data.get("restore_requirements")
        if rr_raw is None:
            tier = data.get("runtime_tier", "t4")
            env_spec = T4_PRESET_ENVELOPE if tier == "t4" else L4_PRESET_ENVELOPE
            rr_obj = ToolRequirements(**env_spec["restore_requirements"])
        elif isinstance(rr_raw, Mapping):
            rr_obj = ToolRequirements(
                ram_gib=float(rr_raw["ram_gib"]),
                commit_gib=float(rr_raw["commit_gib"]),
                vram_mib=float(rr_raw["vram_mib"]),
            )
        else:
            raise ColabProfileError("Invalid restore_requirements")

        persist_raw = data.get("persist_dir")
        tier = str(data.get("runtime_tier"))
        env_spec = T4_PRESET_ENVELOPE if tier == "t4" else L4_PRESET_ENVELOPE
        backend_kind = str(data.get("backend_kind", gateway.backend_kind))
        resolved_port = int(data.get("backend_port", data.get("strata_port", 18098)))
        return cls(
            runtime_tier=tier,
            backend_kind=backend_kind,
            llamacpp_dir=_validate_abs_path(data.get("llamacpp_dir", "/content/llama.cpp"), "llamacpp_dir"),
            llamacpp_version=str(data.get("llamacpp_version", LLAMACPP_TARGET_VERSION)),
            strata_dir=_validate_abs_path(data.get("strata_dir", "/content/strata"), "strata_dir"),
            model_dir=_validate_abs_path(data.get("model_dir"), "model_dir"),
            pack_dir=_validate_abs_path(data.get("pack_dir", "/content/packs/iq3_s"), "pack_dir"),
            local_state_dir=_validate_abs_path(data.get("local_state_dir"), "local_state_dir"),
            persist_dir=_validate_abs_path(persist_raw, "persist_dir") if persist_raw is not None else None,
            host_python=_validate_abs_path(data.get("host_python", "/content/ai_venv/bin/python"), "host_python"),
            worker_python=_validate_abs_path(data.get("worker_python", "/content/hermes-agent/.venv/bin/python"), "worker_python"),
            hermes_source_dir=_validate_abs_path(data.get("hermes_source_dir", "/content/hermes-agent"), "hermes_source_dir"),
            gateway=gateway,
            backend_port=resolved_port,
            strata_port=int(data.get("strata_port", resolved_port)),
            strata_version=str(data.get("strata_version", STRATA_TARGET_VERSION)),
            hermes_version=str(data.get("hermes_version", HERMES_TARGET_VERSION)),
            comfyui_version=str(data.get("comfyui_version", COMFYUI_TARGET_VERSION)),
            model_repo=str(data.get("model_repo", IQ3S_CHECKPOINT_REPO)),
            quantization=str(data.get("quantization", IQ3S_QUANTIZATION)),
            max_context=data.get("max_context", REQUIRED_MAX_CONTEXT),
            max_tokens=data.get("max_tokens", REQUIRED_MAX_TOKENS),
            reasoning_effort=data.get("reasoning_effort", REQUIRED_REASONING_EFFORT),
            reasoning_budget_tokens=data.get(
                "reasoning_budget_tokens", REQUIRED_REASONING_BUDGET_TOKENS
            ),
            kv_cache_type=str(data.get("kv_cache_type", REQUIRED_KV_CACHE_TYPE)),
            load_mode=str(data.get("load_mode", env_spec["default_load_mode"])),
            lazy_mode=str(data.get("lazy_mode", env_spec["default_lazy_mode"])),
            cache_ram_mib=data.get("cache_ram_mib", env_spec["default_cache_ram_mib"]),
            moe_cache_mib=data.get("moe_cache_mib", env_spec["default_moe_cache_mib"]),
            moe_cache_cpu_share=data.get("moe_cache_cpu_share", env_spec["default_moe_cache_cpu_share"]),
            no_mmproj_offload=bool(data.get("no_mmproj_offload", True)),
            split_mode=str(data.get("split_mode", "layer")),
            tensor_split=str(data["tensor_split"]) if data.get("tensor_split") else None,
            experimental_speed_projection=data.get("experimental_speed_projection", False),
            ple_io=data.get("ple_io", REQUIRED_PLE_IO),
            vram_elastic=bool(data.get("vram_elastic", backend_kind == "strata")),
            require_regular_wheel=bool(data.get("require_regular_wheel", True)),
            tool_pins=tool_pins,
            restore_requirements=rr_obj,
            dependency_pins=dict(data.get("dependency_pins", REQUIRED_DEPENDENCY_PINS)),
        )

    @classmethod
    def load(cls, path: Path | str) -> ColabProfile:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": COLAB_PROFILE_SCHEMA,
            "runtime_tier": self.runtime_tier,
            "backend_kind": self.backend_kind,
            "llamacpp_dir": str(self.llamacpp_dir),
            "llamacpp_version": self.llamacpp_version,
            "strata_dir": str(self.strata_dir),
            "model_dir": str(self.model_dir),
            "pack_dir": str(self.pack_dir),
            "local_state_dir": str(self.local_state_dir),
            "persist_dir": str(self.persist_dir) if self.persist_dir is not None else None,
            "host_python": str(self.host_python),
            "worker_python": str(self.worker_python),
            "hermes_source_dir": str(self.hermes_source_dir),
            "backend_port": self.backend_port,
            "strata_port": self.strata_port,
            "strata_version": self.strata_version,
            "hermes_version": self.hermes_version,
            "comfyui_version": self.comfyui_version,
            "model_repo": self.model_repo,
            "quantization": self.quantization,
            "max_context": self.max_context,
            "max_tokens": self.max_tokens,
            "reasoning_effort": self.reasoning_effort,
            "reasoning_budget_tokens": self.reasoning_budget_tokens,
            "kv_cache_type": self.kv_cache_type,
            "load_mode": self.load_mode,
            "lazy_mode": self.lazy_mode,
            "cache_ram_mib": self.cache_ram_mib,
            "moe_cache_mib": self.moe_cache_mib,
            "moe_cache_cpu_share": self.moe_cache_cpu_share,
            "no_mmproj_offload": self.no_mmproj_offload,
            "split_mode": self.split_mode,
            "tensor_split": self.tensor_split,
            "experimental_speed_projection": self.experimental_speed_projection,
            "ple_io": self.ple_io,
            "vram_elastic": self.vram_elastic,
            "require_regular_wheel": self.require_regular_wheel,
            "tool_pins": {k: v.to_dict() for k, v in sorted(self.tool_pins.items())},
            "restore_requirements": {
                "ram_gib": self.restore_requirements.ram_gib,
                "commit_gib": self.restore_requirements.commit_gib,
                "vram_mib": self.restore_requirements.vram_mib,
            },
            "dependency_pins": dict(self.dependency_pins),
            "gateway": {
                "listen": {
                    "host": self.gateway.host,
                    "port": self.gateway.port,
                    "api_key_env": self.gateway.api_key_env,
                },
                "backend": {
                    "kind": self.gateway.backend_kind,
                    "base_url": self.gateway.backend_url,
                    "api_key_env": self.gateway.backend_key_env,
                    "revision": self.gateway.backend_revision,
                },
                "default_class": self.gateway.default_class,
                "scheduler": {
                    "max_pending": self.gateway.max_pending,
                    "queue_timeout_s": self.gateway.queue_timeout_s,
                    "normal_boost_s": self.gateway.normal_boost_s,
                    "max_cost_delay_s": self.gateway.max_cost_delay_s,
                },
                "resources": {
                    "min_available_ram_gib": self.gateway.min_available_ram_gib,
                    "adaptive_headroom": self.gateway.adaptive_headroom,
                    "recovery_margin_gib": self.gateway.recovery_margin_gib,
                    "recovery_seconds": self.gateway.recovery_seconds,
                    "max_sample_age_s": self.gateway.max_sample_age_s,
                },
                "limits": {
                    "upstream_timeout_s": self.gateway.upstream_timeout_s,
                    "upstream_read_timeout_s": self.gateway.upstream_read_timeout_s,
                    "max_body_bytes": self.gateway.max_body_bytes,
                    "max_response_bytes": self.gateway.max_response_bytes,
                },
            },
        }


def verify_tool_pins(
    profile: ColabProfile,
    *,
    required_tools: Sequence[str] = (),
) -> dict[str, str]:
    """Verify every pinned binary exists on disk and matches its declared SHA-256."""
    missing = [name for name in required_tools if name not in profile.tool_pins]
    if missing:
        raise ColabProfileError(f"Profile missing required tool binary pins: {missing}")
    verified: dict[str, str] = {}
    for name, pin in sorted(profile.tool_pins.items()):
        resolved = pin.verify()
        verified[name] = str(resolved)
    return verified


def validate_hardware_envelope(
    profile: ColabProfile,
    *,
    available_ram_gib: float,
    total_vram_mib: float,
    available_disk_gib: float,
    gpu_name: str | None = None,
) -> dict[str, Any]:
    """Check observed Colab T4/L4 hardware metrics against the profile envelope."""
    env = profile.hardware_envelope
    deficit: dict[str, float] = {}
    if available_ram_gib < env["min_ram_gib"]:
        deficit["ram_gib"] = round(env["min_ram_gib"] - available_ram_gib, 4)
    if total_vram_mib < env["min_vram_mib"]:
        deficit["vram_mib"] = round(env["min_vram_mib"] - total_vram_mib, 2)
    if available_disk_gib < env["min_disk_gib"]:
        deficit["disk_gib"] = round(env["min_disk_gib"] - available_disk_gib, 4)
    fits = not deficit
    return {
        "fits": fits,
        "runtime_tier": profile.runtime_tier,
        "expected_gpu": env["gpu_name"],
        "observed_gpu": gpu_name,
        "comfy_media_capable": env["comfy_media_capable"],
        "waiting_reason": None if fits else "insufficient_resources",
        "capacity_deficit": None if fits else {"required": env, "deficit": deficit, "unit": "MiB|GiB"},
    }


def verify_colab_wheel_installation(
    *,
    require_regular_wheel: bool = True,
    dependency_pins: Mapping[str, str] | None = None,
    required_modules: frozenset[str] = REQUIRED_COLAB_WHEEL_MODULES,
    dist_finder: Callable[[str], Any] | None = None,
    modules_map: Mapping[str, Any] | None = None,
    sys_path: Sequence[str] | None = None,
    expected_pins: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Verify isolated uv/venv regular-wheel installation via RECORD SHA-256s.

    Deliberately permits virtualenvs (`sys.prefix != sys.base_prefix`), unlike
    Windows `desktop/installation.py`, while strictly refusing editable checkouts,
    checkout-injected `sys.path`/`sys.modules` shadows, RECORD hash mismatches,
    and mismatched dependency versions (`aiohttp==3.14.5`, `psutil==7.2.2`).
    """
    finder = dist_finder or metadata.distribution
    try:
        dist = finder("adaptive-inference")
    except metadata.PackageNotFoundError as exc:
        raise WheelVerificationError("adaptive-inference distribution is not installed") from exc

    direct_raw = dist.read_text("direct_url.json") if hasattr(dist, "read_text") else None
    direct_info: dict[str, Any] | None = None
    if direct_raw:
        try:
            direct_info = json.loads(direct_raw)
        except ValueError as exc:
            raise WheelVerificationError("Malformed direct_url.json in adaptive-inference") from exc
        if require_regular_wheel and (direct_info.get("dir_info") or {}).get("editable") is True:
            raise WheelVerificationError(
                "Colab runtime requires a built regular wheel in an isolated uv/venv, not an editable checkout"
            )

    files = list(getattr(dist, "files", None) or ())
    if not files:
        raise WheelVerificationError("adaptive-inference distribution lacks wheel RECORD entries")

    pkg_root = Path(dist.locate_file("adaptive_inference")).resolve(strict=True)
    if not pkg_root.is_dir():
        raise WheelVerificationError(f"Installed package root missing: {pkg_root}")

    pins: dict[str, str] = {}
    for item in files:
        rel_posix = item.as_posix() if hasattr(item, "as_posix") else str(item)
        if not rel_posix.startswith("adaptive_inference/") or not rel_posix.endswith(".py"):
            continue
        relative = rel_posix.removeprefix("adaptive_inference/")
        located = Path(dist.locate_file(item)).resolve(strict=True)
        expected_path = (pkg_root / relative).resolve()
        if located != expected_path or not located.is_relative_to(pkg_root):
            raise WheelVerificationError(f"Installed package file redirected outside site-packages: {relative}")

        digest = _sha256_file(located)
        encoded = base64.urlsafe_b64encode(bytes.fromhex(digest)).rstrip(b"=").decode("ascii")
        item_hash = getattr(item, "hash", None)
        if item_hash is None or getattr(item_hash, "mode", None) != "sha256" or getattr(item_hash, "value", None) != encoded:
            raise WheelVerificationError(f"Installed package differs from wheel RECORD: {relative}")
        if relative in pins:
            raise WheelVerificationError(f"Duplicate wheel RECORD entry: {relative}")
        pins[relative] = digest

    missing_modules = sorted(required_modules - pins.keys())
    if missing_modules:
        raise WheelVerificationError(
            f"Installed wheel misses required Colab modules: {missing_modules}"
        )

    # Reject checkout-injected sys.path directories containing src/adaptive_inference or adaptive_inference/
    search_paths = sys.path if sys_path is None else sys_path
    site_packages_root = pkg_root.parent
    if require_regular_wheel:
        for raw_entry in search_paths:
            if not isinstance(raw_entry, str) or not raw_entry:
                continue
            entry_path = Path(raw_entry).resolve() if Path(raw_entry).exists() else None
            if entry_path is None or entry_path == site_packages_root:
                continue
            candidate_pkg = entry_path / "adaptive_inference"
            if candidate_pkg.is_dir() and candidate_pkg.resolve() != pkg_root:
                raise WheelVerificationError(
                    f"Checkout/injected path {entry_path} shadows regular wheel package at {pkg_root}"
                )

    # Reject pre-imported adaptive_inference modules coming from outside the verified wheel RECORD
    loaded = sys.modules if modules_map is None else modules_map
    for mod_name, mod_obj in tuple(loaded.items()):
        if mod_name == "adaptive_inference" or mod_name.startswith("adaptive_inference."):
            mod_file = getattr(mod_obj, "__file__", None)
            relative = mod_name.removeprefix("adaptive_inference").lstrip(".").replace(".", "/")
            candidates = ("__init__.py",) if not relative else (f"{relative}.py", f"{relative}/__init__.py")
            recorded_paths = {pkg_root / c for c in candidates if c in pins}
            if mod_file is None:
                raise WheelVerificationError(f"Loaded module {mod_name!r} has no __file__")
            resolved_mod = Path(mod_file).resolve(strict=True)
            if resolved_mod not in recorded_paths:
                raise WheelVerificationError(
                    f"Mixed or checkout-shadowed module identity for {mod_name!r}: {resolved_mod}"
                )

    # Verify dependency pins (aiohttp==3.14.5, psutil==7.2.2)
    dep_targets = dict(REQUIRED_DEPENDENCY_PINS if dependency_pins is None else dependency_pins)
    verified_deps: dict[str, str] = {}
    for dep_name, expected_ver in dep_targets.items():
        try:
            dep_dist = finder(dep_name)
        except metadata.PackageNotFoundError as exc:
            raise WheelVerificationError(f"Required dependency {dep_name!r} is missing") from exc
        actual_ver = str(getattr(dep_dist, "version", "") or "")
        if actual_ver != expected_ver:
            raise WheelVerificationError(
                f"Dependency {dep_name!r} version mismatch: expected {expected_ver!r}, got {actual_ver!r}"
            )
        verified_deps[dep_name] = actual_ver

    if expected_pins is not None and pins != dict(expected_pins):
        raise WheelVerificationError("Installed wheel file hashes differ from expected pins")

    return {
        "package": "adaptive-inference",
        "version": str(getattr(dist, "version", "")),
        "regular_wheel": not ((direct_info or {}).get("dir_info") or {}).get("editable", False),
        "virtualenv_active": sys.prefix != sys.base_prefix,
        "package_root": str(pkg_root),
        "files": pins,
        "dependencies": verified_deps,
    }


def verify_colab_environment(
    profile: ColabProfile,
    *,
    required_tools: Sequence[str] = (),
    dist_finder: Callable[[str], Any] | None = None,
    modules_map: Mapping[str, Any] | None = None,
    sys_path: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run full Colab profile + wheel RECORD + dependency pin + tool SHA-256 verification."""
    profile.validate()
    wheel_info = verify_colab_wheel_installation(
        require_regular_wheel=profile.require_regular_wheel,
        dependency_pins=profile.dependency_pins,
        dist_finder=dist_finder,
        modules_map=modules_map,
        sys_path=sys_path,
    )
    tool_paths = verify_tool_pins(profile, required_tools=required_tools)
    return {
        "schema": COLAB_PROFILE_SCHEMA,
        "runtime_tier": profile.runtime_tier,
        "wheel": wheel_info,
        "tools": tool_paths,
    }


__all__ = [
    "COLAB_PROFILE_SCHEMA",
    "COMFYUI_TARGET_VERSION",
    "ColabProfile",
    "ColabProfileError",
    "HERMES_TARGET_VERSION",
    "IQ3S_CHECKPOINT_REPO",
    "IQ3S_QUANTIZATION",
    "L4_PRESET_ENVELOPE",
    "REQUIRED_COLAB_WHEEL_MODULES",
    "REQUIRED_DEPENDENCY_PINS",
    "REQUIRED_MAX_CONTEXT",
    "DEFAULT_BACKEND_KIND",
    "DEFAULT_L4_MOE_CACHE_MIB",
    "DEFAULT_T4_MOE_CACHE_MIB",
    "LLAMACPP_TARGET_VERSION",
    "REQUIRED_KV_CACHE_TYPE",
    "REQUIRED_MAX_TOKENS",
    "REQUIRED_PLE_IO",
    "REQUIRED_REASONING_BUDGET_TOKENS",
    "REQUIRED_REASONING_EFFORT",
    "STRATA_TARGET_VERSION",
    "SUPPORTED_BACKEND_KINDS",
    "T4_PRESET_ENVELOPE",
    "ToolBinaryPin",
    "WheelVerificationError",
    "validate_hardware_envelope",
    "verify_colab_environment",
    "verify_colab_wheel_installation",
    "verify_tool_pins",
]
