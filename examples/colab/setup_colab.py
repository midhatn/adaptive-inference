# SPDX-License-Identifier: Apache-2.0
"""Fresh reproducible Colab T4/L4 environment setup and preflight verifier."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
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
from adaptive_inference.colab.profile import (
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
from adaptive_inference.colab.strata_adapter import (
    read_container_memory,
    validate_iq3s_pack,
)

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


def build_strata_iq3s_config(
    *,
    model_dir: Path,
    pack_dir: Path,
    vram_elastic: bool = True,
) -> dict[str, Any]:
    """Build a Strata v0.2.29 handoff config preserving the IQ3_S generation contract."""
    shards = sorted(str(p) for p in model_dir.glob("*.gguf") if "mmproj" not in p.name.lower()) if model_dir.is_dir() else []
    mmproj_candidates = sorted(str(p) for p in model_dir.glob("*mmproj*.gguf")) if model_dir.is_dir() else []
    args: list[str] = [
        "--pack", str(pack_dir),
        "--max-context", str(REQUIRED_MAX_CONTEXT),
        "--ple-io", REQUIRED_PLE_IO,
    ]
    if shards:
        args.extend(["--native", shards[0]])
    if vram_elastic:
        args.append("--vram-elastic")
    cfg: dict[str, Any] = {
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
    strata_dir: Path,
    model_dir: Path,
    pack_dir: Path,
    local_state_dir: Path,
    persist_dir: Path | None,
    host_python: Path,
    worker_python: Path,
    hermes_source_dir: Path,
    profile_out: Path,
    strata_config_out: Path | None = None,
    verify_only: bool = False,
    skip_wheel_check: bool = False,
    skip_hermes_check: bool = False,
) -> dict[str, Any]:
    """Generate and verify ColabProfile, Strata config, clock, storage, and hardware."""
    pins = discover_tool_pins()
    builder = ColabProfile.t4_preset if tier == "t4" else ColabProfile.l4_preset
    profile = builder(
        strata_dir=strata_dir,
        model_dir=model_dir,
        pack_dir=pack_dir,
        local_state_dir=local_state_dir,
        persist_dir=persist_dir,
        host_python=host_python,
        worker_python=worker_python,
        hermes_source_dir=hermes_source_dir,
        tool_pins=pins,
    )

    if not verify_only:
        profile_out.parent.mkdir(parents=True, exist_ok=True)
        profile_out.write_text(json.dumps(profile.to_dict(), indent=2) + "\n", encoding="utf-8")
        strata_target = strata_config_out or (local_state_dir / "strata.json")
        strata_target.parent.mkdir(parents=True, exist_ok=True)
        strata_cfg = build_strata_iq3s_config(
            model_dir=model_dir,
            pack_dir=pack_dir,
            vram_elastic=profile.vram_elastic,
        )
        strata_target.write_text(json.dumps(strata_cfg, indent=2) + "\n", encoding="utf-8")

    report: dict[str, Any] = {
        "schema": "adaptive.colab.setup-report.v1",
        "tier": tier,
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

    if pack_dir.is_dir():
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
    parser.add_argument("--strata-dir", type=Path, default=Path("/content/strata"))
    parser.add_argument("--model-dir", type=Path, default=Path("/content/models/iq3_s"))
    parser.add_argument("--pack-dir", type=Path, default=Path("/content/packs/iq3_s"))
    parser.add_argument("--local-state-dir", type=Path, default=Path("/tmp/adaptive_state"))
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--host-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--worker-python", type=Path, default=Path("/content/hermes-agent/.venv/bin/python"))
    parser.add_argument("--hermes-source-dir", type=Path, default=Path("/content/hermes-agent"))
    parser.add_argument("--profile-out", type=Path, default=Path("/tmp/adaptive_state/colab-profile.json"))
    parser.add_argument("--strata-config-out", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--skip-wheel-check", action="store_true")
    parser.add_argument("--skip-hermes-check", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = setup_colab_environment(
            tier=args.tier,
            strata_dir=args.strata_dir,
            model_dir=args.model_dir,
            pack_dir=args.pack_dir,
            local_state_dir=args.local_state_dir,
            persist_dir=args.persist_dir,
            host_python=args.host_python,
            worker_python=args.worker_python,
            hermes_source_dir=args.hermes_source_dir,
            profile_out=args.profile_out,
            strata_config_out=args.strata_config_out,
            verify_only=args.verify_only,
            skip_wheel_check=args.skip_wheel_check,
            skip_hermes_check=args.skip_hermes_check,
        )
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:
        print(f"setup_colab: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
