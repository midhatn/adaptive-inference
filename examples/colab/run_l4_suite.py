# SPDX-License-Identifier: Apache-2.0
"""Gate 3 Google Colab L4 preflight, Autonomous Media validation, and simulated soak runner.

Scope note: Emits `"evidence_tier": "preflight_and_simulated_soak"` when no real
`--media-path` MP4 is supplied, or `"media_validation_plus_simulated_soak"`
when a real rendered MP4 is validated via `validate_media_output`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
import sys
import time
from typing import Any

from adaptive_inference.colab.boot_state import (
    assert_local_posix_storage,
    observe_linux_boot,
    verify_posix_clock,
)
from adaptive_inference.colab.hermes_bridge import verify_hermes_installation
from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlUnavailableError
from adaptive_inference.colab.profile import ColabProfile, validate_hardware_envelope, verify_colab_environment
from adaptive_inference.colab.llamacpp_adapter import read_container_memory, validate_llamacpp_assets
from adaptive_inference.colab.strata_adapter import validate_iq3s_pack

try:
    from examples.colab.autonomous_media_runner import (
        DEFAULT_IMAGE_BUNDLE_BYTES,
        DEFAULT_VIDEO_BUNDLE_BYTES,
        run_autonomous_media,
    )
    from examples.colab.soak_runner import run_soak
except ImportError:
    _colab_examples_dir = str(Path(__file__).resolve().parent)
    if _colab_examples_dir not in sys.path:
        sys.path.insert(0, _colab_examples_dir)
    from autonomous_media_runner import (
        DEFAULT_IMAGE_BUNDLE_BYTES,
        DEFAULT_VIDEO_BUNDLE_BYTES,
        run_autonomous_media,
    )
    from soak_runner import run_soak


def evaluate_l4_suite_report(report: dict[str, Any], *, platform: str = sys.platform) -> tuple[bool, list[str]]:
    """Fail-closed evaluation of all L4 suite gates (hardware envelope, media stages, soak)."""
    failures: list[str] = []
    stages = report.get("stages")
    if not isinstance(stages, dict):
        return False, ["missing_stages"]

    dry_run = bool(report.get("dry_run", False))
    preflight = stages.get("preflight")
    if not isinstance(preflight, dict):
        failures.append("preflight_missing")
    else:
        if preflight.get("nvml_error"):
            failures.append(f"preflight_nvml_error:{preflight['nvml_error']}")
        env = preflight.get("hardware_envelope")
        if isinstance(env, dict):
            if env.get("fits") is not True:
                failures.append("preflight_hardware_envelope_failed")
        elif not dry_run and platform.startswith("linux"):
            failures.append("preflight_hardware_envelope_missing")

    media = stages.get("autonomous_media")
    if not isinstance(media, dict):
        failures.append("autonomous_media_missing")
    else:
        if media.get("passed") is False:
            failures.append("autonomous_media_failed")
        step0 = media.get("step0")
        if not isinstance(step0, dict) or step0.get("passed") is not True:
            failures.append("autonomous_media_step0_failed")
        if media.get("mode") == "full":
            step2 = media.get("step2")
            step3 = media.get("step3")
            step4 = media.get("step4")
            if not isinstance(step2, dict) or step2.get("feasible_on_observed_hardware") is not True:
                failures.append("autonomous_media_step2_infeasible")
            if not isinstance(step3, dict) or step3.get("feasible_on_observed_hardware") is not True:
                failures.append("autonomous_media_step3_infeasible")
            if not isinstance(step4, dict):
                failures.append("autonomous_media_step4_missing")
            else:
                tech = step4.get("technical_validity")
                if not isinstance(tech, dict) or tech.get("passed") is not True:
                    failures.append("autonomous_media_step4_technical_failed")
                audio = step4.get("audio_review")
                if isinstance(audio, dict) and audio.get("semantic_audio_passed") is False:
                    failures.append("autonomous_media_step4_audio_failed")

    soak = stages.get("soak")
    if not isinstance(soak, dict) or soak.get("passed") is not True:
        failures.append("soak_failed")

    return len(failures) == 0, failures


async def run_l4_suite(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    local_dir = args.local_dir.expanduser().resolve()
    persist_dir = args.persist_dir.expanduser().resolve() if args.persist_dir else None
    profile = ColabProfile.load(args.profile) if args.profile else ColabProfile.l4_preset(
        local_state_dir=local_dir,
        persist_dir=persist_dir,
    )
    if profile.runtime_tier != "l4":
        raise ValueError(f"Expected runtime_tier='l4', got {profile.runtime_tier!r}")

    media_path = args.media_path
    if media_path is None and args.media_dir is not None and args.media_dir.is_dir():
        mp4s = sorted(args.media_dir.glob("*.mp4"))
        if mp4s:
            media_path = mp4s[0]

    report: dict[str, Any] = {
        "schema": "adaptive.colab.l4-suite.v1",
        "evidence_tier": (
            "media_validation_plus_simulated_soak"
            if media_path is not None
            else "preflight_and_simulated_soak"
        ),
        "dry_run": bool(args.dry_run),
        "stages": {},
    }

    stage1: dict[str, Any] = {"profile_tier": profile.runtime_tier}
    if not args.dry_run and sys.platform.startswith("linux"):
        local_dir.mkdir(parents=True, exist_ok=True)
        stage1["wheel"] = verify_colab_environment(profile)
        if profile.backend_kind == "llamacpp":
            shards = sorted(p for p in profile.model_dir.glob("*.gguf") if "mmproj" not in p.name.lower())
            mmprojs = sorted(p for p in profile.model_dir.glob("*mmproj*.gguf"))
            stage1["iq3s_gguf"] = validate_llamacpp_assets(
                model_path=shards[0] if shards else (profile.model_dir / "missing.gguf"),
                mmproj_path=mmprojs[0] if mmprojs else None,
            )
        else:
            stage1["iq3s_pack"] = validate_iq3s_pack(profile.pack_dir)
        worker_site_dirs = sorted((profile.worker_python.parent.parent / "lib").glob("python*/site-packages"))
        stage1["hermes"] = verify_hermes_installation(
            min_version=profile.hermes_version,
            site_packages_paths=worker_site_dirs or None,
        )
        stage1["posix_clock"] = verify_posix_clock()
        stage1["boot"] = observe_linux_boot()
        stage1["local_posix"] = str(assert_local_posix_storage(local_dir))
        mem = read_container_memory()
        disk_gib = shutil.disk_usage(local_dir).free / (1024 * 1024 * 1024)
        try:
            nvml = LinuxNvmlReader()
            try:
                gpu = nvml.sample(0)
            finally:
                nvml.close()
            stage1["hardware_envelope"] = validate_hardware_envelope(
                profile,
                available_ram_gib=mem.available_ram_gib,
                total_vram_mib=gpu.total_mib,
                available_disk_gib=disk_gib,
                gpu_name=gpu.name,
            )
        except NvmlUnavailableError as exc:
            stage1["nvml_error"] = str(exc)
    else:
        stage1["note"] = "dry-run or non-Linux preflight check"
    report["stages"]["preflight"] = stage1

    media_args = argparse.Namespace(
        mode="preflight-only" if args.dry_run else "full",
        work_dir=args.media_dir,
        gateway_url=f"http://{profile.gateway.host}:{profile.gateway.port}/v1",
        media_path=media_path,
        audio_method=args.audio_method,
        audio_available=args.audio_available,
        listening_verdict=None,
        bundle_bytes_image=DEFAULT_IMAGE_BUNDLE_BYTES,
        bundle_bytes_video=DEFAULT_VIDEO_BUNDLE_BYTES,
        revalidated_ram_floor_gib=args.revalidated_ram_floor_gib,
        output=None,
    )
    report["stages"]["autonomous_media"] = run_autonomous_media(media_args)
    report["stages"]["soak"] = await run_soak(cycles=3)
    report["elapsed_s"] = round(time.monotonic() - started, 4)
    passed, failures = evaluate_l4_suite_report(report)
    report["passed"] = passed
    report["failures"] = failures
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--local-dir", type=Path, default=Path("/tmp/adaptive_state"))
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--media-dir", type=Path, default=Path("/tmp/adaptive_media_l4"))
    parser.add_argument("--media-path", type=Path)
    parser.add_argument("--audio-method")
    parser.add_argument("--audio-available", action="store_true")
    parser.add_argument("--revalidated-ram-floor-gib", type=float)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = asyncio.run(run_l4_suite(args))
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0 if report.get("passed") is True else 1
    except Exception as exc:
        print(f"run_l4_suite: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
