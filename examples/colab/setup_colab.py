# SPDX-License-Identifier: Apache-2.0
"""Fresh reproducible Colab T4/L4 environment setup and preflight verifier."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from adaptive_inference.colab.boot_state import (
    assert_local_posix_storage,
    classify_persist_dir,
    observe_linux_boot,
    verify_posix_clock,
)
from adaptive_inference.colab.hermes_bridge import verify_hermes_installation
from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlUnavailableError
from adaptive_inference.colab.llamacpp_adapter import (
    DEFAULT_L4_MOE_CACHE_MIB,
    DEFAULT_LLAMACPP_PORT,
    DEFAULT_MODEL_ID,
    DEFAULT_T4_MOE_CACHE_MIB,
    LlamaCppLaunchSpec,
    read_container_memory,
    validate_llamacpp_assets,
)
from adaptive_inference.colab.profile import (
    DEFAULT_BACKEND_KIND,
    REQUIRED_KV_CACHE_TYPE,
    REQUIRED_MAX_CONTEXT,
    REQUIRED_MAX_TOKENS,
    REQUIRED_PLE_IO,
    REQUIRED_REASONING_BUDGET_TOKENS,
    REQUIRED_REASONING_EFFORT,
    ColabProfile,
    ToolBinaryPin,
    validate_hardware_envelope,
    verify_colab_environment,
    verify_colab_wheel_installation,
)
from adaptive_inference.colab.strata_adapter import validate_iq3s_pack

DEFAULT_TOOL_NAMES = ("cmake", "ctest", "g++", "ffmpeg", "ffprobe")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def discover_tool_pins(tool_names: tuple[str, ...] = DEFAULT_TOOL_NAMES) -> dict[str, ToolBinaryPin]:
    """Discover and SHA-256-pin required Linux toolchain binaries on PATH."""
    pins: dict[str, ToolBinaryPin] = {}
    for name in tool_names:
        located = shutil.which(name)
        if not located:
            continue
        resolved = Path(located).resolve(strict=True)
        if resolved.is_file():
            pins[name] = ToolBinaryPin(name=name, path=resolved, sha256=_sha256_file(resolved))
    return pins


def probe_host_glibc() -> dict[str, Any]:
    """Probe host glibc version on Linux to decide between Ubuntu 24.04 prebuilt vs CUDA 12.x source build."""
    if not sys.platform.startswith("linux"):
        return {"platform": sys.platform, "glibc_version": None, "ubuntu24_prebuilt_compatible": None}
    ldd = shutil.which("ldd")
    if not ldd:
        return {"platform": sys.platform, "glibc_version": None, "ubuntu24_prebuilt_compatible": None}
    proc = subprocess.run([ldd, "--version"], capture_output=True, text=True, check=False)
    first = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""
    m = re.search(r"(\d+)\.(\d+)", first)
    if not m:
        return {"platform": sys.platform, "glibc_version": None, "raw": first, "ubuntu24_prebuilt_compatible": None}
    major, minor = int(m.group(1)), int(m.group(2))
    return {
        "platform": sys.platform,
        "glibc_version": f"{major}.{minor}",
        "ubuntu24_prebuilt_compatible": (major, minor) >= (2, 39),
        "recommended_binary_strategy": (
            "b13171_ubuntu_cuda_12_8_prebuilt"
            if (major, minor) >= (2, 39)
            else "source_cmake_cuda_12_build_for_glibc_below_2_39"
        ),
    }


def build_llamacpp_iq3s_config(
    *,
    model_dir: Path,
    llamacpp_dir: Path | None = None,
    preset_path: Path | None = None,
    tier: str = "t4",
    port: int = DEFAULT_LLAMACPP_PORT,
    model_id: str = DEFAULT_MODEL_ID,
    moe_cache_mib: int | None = None,
    moe_cache_cpu_share: float = 0.0,
    tensor_split: str | None = None,
    include_vision: bool = True,
    direct_io_moe_cache: bool | None = None,
    host_ram_gib: float | None = None,
) -> LlamaCppLaunchSpec:
    """Build a `ggml-org/llama.cpp` Router Mode hybrid GPU/CPU/RAM/SSD spec preserving IQ3_S quality."""
    resolved_dir = llamacpp_dir if llamacpp_dir is not None else Path("/content/llama.cpp")
    exe = "llama-server"
    lib_dirs: tuple[str, ...] = ()
    for cand in (
        resolved_dir / "build" / "bin" / "llama-server",
        resolved_dir / "bin" / "llama-server",
        resolved_dir / "llama-server",
    ):
        if cand.is_file():
            exe = str(cand)
            lib_dirs = (str(cand.parent),)
            break
    else:
        which = shutil.which("llama-server")
        if which:
            exe = which
            lib_dirs = (str(Path(which).parent),)

    shards = (
        sorted(p for p in model_dir.glob("*.gguf") if "mmproj" not in p.name.lower())
        if model_dir.is_dir()
        else []
    )
    mmproj_candidates = (
        sorted(p for p in model_dir.glob("*mmproj*.gguf"))
        if include_vision and model_dir.is_dir()
        else []
    )
    primary_model = shards[0] if shards else (model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf")
    mmproj = mmproj_candidates[0] if mmproj_candidates else None
    is_t4 = tier == "t4"
    eff_moe_cache = (
        int(moe_cache_mib)
        if moe_cache_mib is not None
        else (DEFAULT_T4_MOE_CACHE_MIB if is_t4 else DEFAULT_L4_MOE_CACHE_MIB)
    )
    total_model_bytes = sum(p.stat().st_size for p in shards if p.is_file())
    if mmproj is not None and mmproj.is_file():
        total_model_bytes += mmproj.stat().st_size
    if is_t4:
        use_direct_io = True
    elif direct_io_moe_cache is not None:
        use_direct_io = bool(direct_io_moe_cache)
    else:
        eff_ram_gib = host_ram_gib
        if eff_ram_gib is None and sys.platform.startswith("linux"):
            try:
                from adaptive_inference.colab.llamacpp_adapter import read_container_memory

                eff_ram_gib = read_container_memory().total_ram_gib
            except Exception:
                eff_ram_gib = None
        if eff_ram_gib is None:
            eff_ram_gib = 52.0
        # When model GGUF exceeds 80% of container RAM (e.g. 84 GiB IQ3_S on 52 GiB Colab L4),
        # buffered page-cache mmap saturates cgroup v2 memory and spikes PSI memory full avg10.
        # Stream with lazy mmap + LLAMA_MOE_CACHE_DIRECT_IO=1 to keep host RAM clean.
        use_direct_io = total_model_bytes >= int(float(eff_ram_gib) * 0.80 * (1024**3))
    return LlamaCppLaunchSpec(
        executable=exe,
        model_path=primary_model,
        preset_path=preset_path if preset_path is not None else Path("/tmp/adaptive_state/llamacpp-models.ini"),
        model_id=model_id,
        mmproj_path=mmproj,
        port=int(port),
        low_ram_t4=is_t4,
        direct_io_moe_cache=use_direct_io,
        load_mode="mmap" if use_direct_io else "auto",
        lazy_mode="on" if use_direct_io else "auto",
        n_gpu_layers="all",
        cpu_moe=True,
        moe_cache_mib=eff_moe_cache,
        moe_cache_cpu_share=0.0 if is_t4 else float(moe_cache_cpu_share),
        fit="off",
        cache_ram_mib=0,
        ctx_size=REQUIRED_MAX_CONTEXT,
        max_tokens=REQUIRED_MAX_TOKENS,
        cache_type_k=REQUIRED_KV_CACHE_TYPE,
        cache_type_v=REQUIRED_KV_CACHE_TYPE,
        no_mmproj_offload=True,
        reasoning_effort=REQUIRED_REASONING_EFFORT,
        reasoning_budget_tokens=REQUIRED_REASONING_BUDGET_TOKENS,
        split_mode="layer",
        tensor_split=tensor_split,
        cwd=resolved_dir if resolved_dir.is_dir() else None,
        lib_dirs=lib_dirs,
    )


def build_strata_iq3s_config(
    *,
    model_dir: Path,
    pack_dir: Path,
    strata_dir: Path | None = None,
    tier: str = "t4",
    resident_experts: bool = False,
    log_path: Path | None = None,
    vram_elastic: bool = True,
    include_vision: bool = True,
) -> dict[str, Any]:
    """Build a Strata v0.2.29 `serve.server` config preserving the IQ3_S generation contract."""
    shards = (
        sorted(str(p) for p in model_dir.glob("*.gguf") if "mmproj" not in p.name.lower())
        if model_dir.is_dir()
        else []
    )
    mmproj_candidates = (
        sorted(str(p) for p in model_dir.glob("*mmproj*.gguf"))
        if include_vision and model_dir.is_dir()
        else []
    )
    resolved_strata = strata_dir if strata_dir is not None else Path("/content/strata")
    control_dir = resolved_strata / "control"
    engine_dir = resolved_strata / "engine"
    engine_exe = engine_dir / "strata"
    expert_profile = control_dir / "data" / "expert-profile.bin"
    lib_dirs = [str(engine_dir)]
    if (engine_dir / "lib").is_dir():
        lib_dirs.append(str(engine_dir / "lib"))

    args: list[str] = ["--pack", str(pack_dir)]
    if shards:
        args.extend(["--native", shards[0]])
    if len(shards) >= 2:
        args.extend(["--ple-gguf", shards[1]])
    if expert_profile.is_file():
        args.extend(["--expert-profile", str(expert_profile)])
    args.extend(
        [
            "--expert-cache",
            "auto",
            "--prefill",
            "auto",
            "--spec",
            "4",
            "--spec-min-p",
            "0.5",
            "--max-context",
            str(REQUIRED_MAX_CONTEXT),
            "--kv",
            "int8",
            "--ple-io",
            REQUIRED_PLE_IO,
        ]
    )
    if resident_experts:
        args.append("--resident-experts")
    elif tier == "t4":
        args.append("--mmap-experts")
    if vram_elastic:
        args.append("--vram-elastic")
    if mmproj_candidates:
        args.append("--vision")
    cfg: dict[str, Any] = {
        "exe": str(engine_exe),
        "tokenizer": str(pack_dir / "tokenizer"),
        "cwd": str(control_dir),
        "lib_dirs": lib_dirs,
        "log": str(log_path if log_path is not None else Path("/tmp/strata_engine.log")),
        "idle_unload_s": 0,
        "max_context": REQUIRED_MAX_CONTEXT,
        "max_tokens": REQUIRED_MAX_TOKENS,
        "reasoning_effort": REQUIRED_REASONING_EFFORT,
        "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
        "vram_elastic": bool(vram_elastic),
        "args": args,
        "model_shards": shards,
        "sampling": {"experimental_speed_projection": False},
    }
    if mmproj_candidates:
        cfg["vision"] = {"mmproj": mmproj_candidates[0]}
    return cfg


def setup_colab_environment(
    *,
    tier: str,
    backend_kind: str = DEFAULT_BACKEND_KIND,
    llamacpp_dir: Path = Path("/content/llama.cpp"),
    strata_dir: Path = Path("/content/strata"),
    model_dir: Path = Path("/content/models/iq3_s"),
    pack_dir: Path = Path("/content/packs/iq3_s"),
    local_state_dir: Path = Path("/tmp/adaptive_state"),
    persist_dir: Path | None = None,
    host_python: Path = Path(sys.executable),
    worker_python: Path = Path("/content/hermes-agent/.venv/bin/python"),
    hermes_source_dir: Path = Path("/content/hermes-agent"),
    profile_out: Path = Path("/tmp/adaptive_state/colab-profile.json"),
    llamacpp_config_out: Path | None = None,
    strata_config_out: Path | None = None,
    moe_cache_mib: int | None = None,
    moe_cache_cpu_share: float = 0.0,
    tensor_split: str | None = None,
    verify_only: bool = False,
    skip_wheel_check: bool = False,
    skip_hermes_check: bool = False,
    resident_experts: bool = False,
) -> dict[str, Any]:
    """Generate and verify ColabProfile, inference backend config, clock, storage, and hardware."""
    pins = discover_tool_pins()
    builder = ColabProfile.t4_preset if tier == "t4" else ColabProfile.l4_preset
    profile = builder(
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
        moe_cache_mib=moe_cache_mib,
        moe_cache_cpu_share=moe_cache_cpu_share,
        tensor_split=tensor_split,
        tool_pins=pins,
    )

    if not verify_only:
        profile_out.parent.mkdir(parents=True, exist_ok=True)
        profile_out.write_text(json.dumps(profile.to_dict(), indent=2) + "\n", encoding="utf-8")
        if backend_kind == "llamacpp":
            cfg_target = llamacpp_config_out or (local_state_dir / "llamacpp.json")
            preset_target = cfg_target.parent / "llamacpp-models.ini"
            cfg_target.parent.mkdir(parents=True, exist_ok=True)
            spec = build_llamacpp_iq3s_config(
                model_dir=model_dir,
                llamacpp_dir=llamacpp_dir,
                preset_path=preset_target,
                tier=tier,
                port=profile.backend_port,
                moe_cache_mib=profile.moe_cache_mib,
                moe_cache_cpu_share=profile.moe_cache_cpu_share,
                tensor_split=profile.tensor_split,
            )
            cfg_target.write_text(json.dumps(spec.to_dict(), indent=2) + "\n", encoding="utf-8")
            preset_target.write_bytes(spec.render_preset_ini().encode("utf-8"))
        else:
            strata_target = strata_config_out or (local_state_dir / "strata.json")
            strata_target.parent.mkdir(parents=True, exist_ok=True)
            strata_cfg = build_strata_iq3s_config(
                model_dir=model_dir,
                pack_dir=pack_dir,
                strata_dir=strata_dir,
                tier=tier,
                resident_experts=resident_experts,
                log_path=local_state_dir / "strata-engine.log",
                vram_elastic=profile.vram_elastic,
            )
            strata_target.write_text(json.dumps(strata_cfg, indent=2) + "\n", encoding="utf-8")

    report: dict[str, Any] = {
        "schema": "adaptive.colab.setup-report.v1",
        "tier": tier,
        "backend_kind": backend_kind,
        "profile_path": str(profile_out),
        "tool_pins": {k: v.to_dict() for k, v in sorted(pins.items())},
        "checks": {},
    }

    if not skip_wheel_check:
        report["checks"]["wheel"] = verify_colab_environment(profile)
    else:
        report["checks"]["wheel"] = {"skipped": True, "reason": "skip_wheel_check=True"}
        try:
            report["checks"]["wheel_probe"] = verify_colab_wheel_installation(
                require_regular_wheel=False,
                dependency_pins=profile.dependency_pins,
            )
        except Exception as exc:
            report["checks"]["wheel_probe"] = {"error": str(exc)}

    if not skip_hermes_check:
        worker_root = profile.worker_python.parent.parent
        worker_site_dirs = sorted(
            [
                *(worker_root / "lib").glob("python*/site-packages"),
                *([worker_root / "Lib" / "site-packages"] if (worker_root / "Lib" / "site-packages").is_dir() else []),
            ]
        )
        report["checks"]["hermes"] = verify_hermes_installation(
            min_version=profile.hermes_version,
            site_packages_paths=worker_site_dirs or None,
        )
    else:
        report["checks"]["hermes"] = {"skipped": True, "reason": "skip_hermes_check=True"}

    if backend_kind == "llamacpp":
        report["checks"]["glibc"] = probe_host_glibc()
        shards = sorted(p for p in model_dir.glob("*.gguf") if "mmproj" not in p.name.lower()) if model_dir.is_dir() else []
        mmprojs = sorted(p for p in model_dir.glob("*mmproj*.gguf")) if model_dir.is_dir() else []
        if shards:
            report["checks"]["iq3s_gguf"] = validate_llamacpp_assets(
                model_path=shards[0],
                mmproj_path=mmprojs[0] if mmprojs else None,
            )
        else:
            report["checks"]["iq3s_gguf"] = {"present": False, "model_dir": str(model_dir)}
    elif pack_dir.is_dir():
        report["checks"]["iq3s_pack"] = validate_iq3s_pack(pack_dir)
    else:
        report["checks"]["iq3s_pack"] = {"present": False, "pack_dir": str(pack_dir)}

    if sys.platform.startswith("linux"):
        local_state_dir.mkdir(parents=True, exist_ok=True)
        report["checks"]["posix_clock"] = verify_posix_clock()
        report["checks"]["boot_identity"] = observe_linux_boot()
        report["checks"]["local_storage"] = str(assert_local_posix_storage(local_state_dir))
        if persist_dir is not None:
            report["checks"]["persist_dir"] = classify_persist_dir(persist_dir)
        mem = read_container_memory()
        disk_free_gib = shutil.disk_usage(local_state_dir).free / (1024 * 1024 * 1024)
        try:
            nvml = LinuxNvmlReader()
            try:
                gpu = nvml.sample(0)
            finally:
                nvml.close()
            report["checks"]["hardware_envelope"] = validate_hardware_envelope(
                profile,
                available_ram_gib=mem.available_ram_gib,
                total_vram_mib=gpu.total_mib,
                available_disk_gib=disk_free_gib,
                gpu_name=gpu.name,
            )
        except NvmlUnavailableError as exc:
            report["checks"]["hardware_envelope"] = {"nvml_available": False, "reason": str(exc)}
    else:
        report["checks"]["platform_note"] = f"Non-Linux host ({sys.platform}); Linux runtime probes skipped"

    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=("t4", "l4"), default="t4")
    parser.add_argument("--backend", choices=("llamacpp", "strata"), default=DEFAULT_BACKEND_KIND)
    parser.add_argument("--llamacpp-dir", type=Path, default=Path("/content/llama.cpp"))
    parser.add_argument("--strata-dir", type=Path, default=Path("/content/strata"))
    parser.add_argument("--model-dir", type=Path, default=Path("/content/models/iq3_s"))
    parser.add_argument("--pack-dir", type=Path, default=Path("/content/packs/iq3_s"))
    parser.add_argument("--local-state-dir", type=Path, default=Path("/tmp/adaptive_state"))
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--host-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--worker-python", type=Path, default=Path("/content/hermes-agent/.venv/bin/python"))
    parser.add_argument("--hermes-source-dir", type=Path, default=Path("/content/hermes-agent"))
    parser.add_argument("--profile-out", type=Path, default=Path("/tmp/adaptive_state/colab-profile.json"))
    parser.add_argument("--llamacpp-config-out", type=Path)
    parser.add_argument("--strata-config-out", type=Path)
    parser.add_argument("--moe-cache-mib", type=int)
    parser.add_argument("--moe-cache-cpu-share", type=float, default=0.0)
    parser.add_argument("--tensor-split", type=str)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--skip-wheel-check", action="store_true")
    parser.add_argument("--skip-hermes-check", action="store_true")
    parser.add_argument("--resident-experts", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = setup_colab_environment(
            tier=args.tier,
            backend_kind=args.backend,
            llamacpp_dir=args.llamacpp_dir,
            strata_dir=args.strata_dir,
            model_dir=args.model_dir,
            pack_dir=args.pack_dir,
            local_state_dir=args.local_state_dir,
            persist_dir=args.persist_dir,
            host_python=args.host_python,
            worker_python=args.worker_python,
            hermes_source_dir=args.hermes_source_dir,
            profile_out=args.profile_out,
            llamacpp_config_out=args.llamacpp_config_out,
            strata_config_out=args.strata_config_out,
            moe_cache_mib=args.moe_cache_mib,
            moe_cache_cpu_share=args.moe_cache_cpu_share,
            tensor_split=args.tensor_split,
            verify_only=args.verify_only,
            skip_wheel_check=args.skip_wheel_check,
            skip_hermes_check=args.skip_hermes_check,
            resident_experts=args.resident_experts,
        )
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:
        print(f"setup_colab: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
