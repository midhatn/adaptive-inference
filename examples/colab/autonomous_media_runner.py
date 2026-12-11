# SPDX-License-Identifier: Apache-2.0
"""Steps 0-4 Autonomous Media Test runner (`docs/adaptive-hermes-media-autonomous-test.md`).

Scope note: Without live Strata/ComfyUI subprocess execution, Steps 2-3 and
fixture-based Step 4 emit `"evidence_tier": "component_and_simulated"` and must
never be conflated with live `real_end_to_end` media qualification. When a real
rendered `--media-path` MP4 is supplied, Step 4 marks technical checks with
`"evidence_tier": "real_media_technical_validation"`.

Implements:
- Step 0: Preflight version lock, Hermes delegation audit, audio-review preflight,
  and predeclared `MediaValidationTolerances` proven against BOTH timestamp-offset
  AND content-delayed-audio-with-valid-timestamps faulty fixtures.
- Step 1: Individual engine tuning & `2 * bundle_bytes + 7 GiB` vs Linux envelope check.
- Step 2: Co-optimized unattended non-adaptive baseline capacity/contract check.
- Step 3: Frozen adaptive candidate (`HandoffController` / `ColabCapacityController`,
  max 2 image attempts, max 2 video attempts, 4 sequential workers, 4h budget).
- Step 4: Independent `validate_media_output` + `evaluate_audio_review_preflight` +
  Strata CPU vision review summary & <=800-word final report.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import time
from typing import Any

from adaptive_inference.colab.hermes_bridge import (
    EXPECTED_IQ3S_MODEL,
    HERMES_TARGET_VERSION,
    audit_advanced_delegation,
)
from adaptive_inference.colab.linux_recipes import (
    COLAB_COMFY_IMAGE_REQUIREMENTS,
    COLAB_COMFY_VIDEO_REQUIREMENTS,
    COMFYUI_TARGET_VERSION,
    MINIMAX_H3_VIDEO_SPEC,
    TURBO_IMAGE_SPEC,
    InsufficientHardwareCapacityError,
    MediaValidationTolerances,
    check_comfy_media_capacity,
    evaluate_audio_review_preflight,
    validate_h3_prompt_spec,
    validate_media_output,
)
from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlUnavailableError
from adaptive_inference.colab.llamacpp_adapter import read_container_memory
from adaptive_inference.colab.profile import (
    DEFAULT_BACKEND_KIND,
    LLAMACPP_TARGET_VERSION,
    REQUIRED_KV_CACHE_TYPE,
    REQUIRED_MAX_CONTEXT,
    REQUIRED_MAX_TOKENS,
    REQUIRED_REASONING_BUDGET_TOKENS,
    REQUIRED_REASONING_EFFORT,
    STRATA_TARGET_VERSION,
)

DEFAULT_IMAGE_BUNDLE_BYTES = 16 * 1024 * 1024 * 1024
DEFAULT_VIDEO_BUNDLE_BYTES = 32 * 1024 * 1024 * 1024


def build_default_h3_prompt_spec() -> dict[str, Any]:
    """Build a valid MiniMax-H3 Ref2VA Q8 prompt contract for the racing-car scene."""
    return validate_h3_prompt_spec(
        {
            "subject_definitions": {
                "red_car": "A glossy red open-wheel racing car matching the reference image.",
                "blue_car": "A metallic blue open-wheel racing car matching the reference image.",
            },
            "summary": "[reference generation] Continuous daylight tracking shot of red and blue racing cars cornering cleanly on a closed asphalt circuit.",
            "retention_analysis": "Maintain car liveries, wheel rotation, crisp tire contact shadows, and track curbs across all 141 frames.",
            "detailed_description": "Camera tracks smoothly alongside a red car and a blue car exiting an apex in bright daylight with realistic suspension travel and motion blur.",
            "overall_soundscape": "High-revving twin engine notes, downshift pops, and tire scrub over rumble strips.",
            "non_diegetic_music": "None.",
        }
    )


def build_faulty_fixture_suite() -> dict[str, dict[str, Any]]:
    """Build deterministic good, timestamp-offset, and content-delayed-audio fixtures."""
    valid_video_windows = [(round(0.1 * i, 2), 0.04) for i in range(1, 58)]
    valid_audio_windows = [(round(0.1 * i, 2), -22.0) for i in range(0, 58)]
    silent_then_delayed_audio = [
        (round(0.1 * i, 2), -85.0 if i < 15 else -22.0) for i in range(0, 58)
    ]

    base_streams = [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 960,
            "height": 544,
            "nb_read_frames": "141",
            "avg_frame_rate": "24/1",
            "start_time": "0.0",
            "duration": "5.875",
        },
        {
            "codec_type": "audio",
            "codec_name": "aac",
            "start_time": "0.0",
            "duration": "5.875",
        },
    ]

    valid_fixture = {
        "streams": base_streams,
        "format": {"duration": "5.875"},
        "decode_errors": [],
        "audio_overall_rms_dbfs": -22.0,
        "audio_peak_dbfs": -3.0,
        "video_motion_windows": valid_video_windows,
        "audio_windows_dbfs": valid_audio_windows,
    }

    timestamp_offset_fixture = {
        "streams": [
            base_streams[0],
            {**base_streams[1], "start_time": "0.50"},
        ],
        "format": {"duration": "5.875"},
        "decode_errors": [],
        "audio_overall_rms_dbfs": -22.0,
        "audio_peak_dbfs": -3.0,
        "video_motion_windows": valid_video_windows,
        "audio_windows_dbfs": valid_audio_windows,
    }

    content_delayed_audio_fixture = {
        "streams": base_streams,  # Valid matching 0.0s / 5.875s container timestamps!
        "format": {"duration": "5.875"},
        "decode_errors": [],
        "audio_overall_rms_dbfs": -26.0,
        "audio_peak_dbfs": -3.0,
        "video_motion_windows": valid_video_windows,
        "audio_windows_dbfs": silent_then_delayed_audio,
    }

    return {
        "valid": valid_fixture,
        "timestamp_offset": timestamp_offset_fixture,
        "content_delayed_audio": content_delayed_audio_fixture,
    }


def run_step0_preflight(
    *,
    gateway_url: str = "http://127.0.0.1:18100/v1",
    audio_method: str | None = None,
    audio_available: bool = False,
) -> dict[str, Any]:
    """Step 0: Version lock, delegation audit, audio preflight, and faulty fixture checks."""
    tolerances = MediaValidationTolerances()
    fixtures = build_faulty_fixture_suite()

    valid_check = validate_media_output("valid-fixture.mp4", telemetry=fixtures["valid"], tolerances=tolerances)
    ts_offset_check = validate_media_output("timestamp-offset.mp4", telemetry=fixtures["timestamp_offset"], tolerances=tolerances)
    content_delay_check = validate_media_output("content-delay.mp4", telemetry=fixtures["content_delayed_audio"], tolerances=tolerances)

    if not valid_check["passed"]:
        raise RuntimeError(f"Valid baseline fixture unexpectedly failed: {valid_check['errors']}")
    if ts_offset_check["passed"] or not any(e.startswith("timestamp_offset_exceeded") for e in ts_offset_check["errors"]):
        raise RuntimeError("Timestamp-offset faulty fixture was not detected by validate_media_output")
    if content_delay_check["passed"] or not any(e.startswith("content_av_onset_mismatch") for e in content_delay_check["errors"]):
        raise RuntimeError("Content-delayed-audio faulty fixture was not detected by validate_media_output")

    delegation_cfg = {
        "delegation": {
            "backend": "profile_routes",
            "max_concurrent": 1,
            "remote_fallback": False,
            "profile_routes": {
                "media_image_worker": {
                    "base_url": gateway_url,
                    "model": EXPECTED_IQ3S_MODEL,
                    "max_concurrent": 1,
                    "max_context": REQUIRED_MAX_CONTEXT,
                    "max_tokens": REQUIRED_MAX_TOKENS,
                    "reasoning_effort": REQUIRED_REASONING_EFFORT,
                    "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
                    "experimental_speed_projection": False,
                    "tool_requirements": {
                        "ram_gib": COLAB_COMFY_IMAGE_REQUIREMENTS.ram_gib,
                        "commit_gib": COLAB_COMFY_IMAGE_REQUIREMENTS.commit_gib,
                        "vram_mib": COLAB_COMFY_IMAGE_REQUIREMENTS.vram_mib,
                    },
                },
                "media_video_worker": {
                    "base_url": gateway_url,
                    "model": EXPECTED_IQ3S_MODEL,
                    "max_concurrent": 1,
                    "max_context": REQUIRED_MAX_CONTEXT,
                    "max_tokens": REQUIRED_MAX_TOKENS,
                    "reasoning_effort": REQUIRED_REASONING_EFFORT,
                    "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
                    "experimental_speed_projection": False,
                    "tool_requirements": {
                        "ram_gib": COLAB_COMFY_VIDEO_REQUIREMENTS.ram_gib,
                        "commit_gib": COLAB_COMFY_VIDEO_REQUIREMENTS.commit_gib,
                        "vram_mib": COLAB_COMFY_VIDEO_REQUIREMENTS.vram_mib,
                    },
                },
            },
        }
    }
    delegation_audit = audit_advanced_delegation(delegation_cfg, expected_gateway_url=gateway_url)
    audio_preflight = evaluate_audio_review_preflight(
        method=audio_method,
        available=audio_available,
        executed=False,
        technical_checks_passed=True,
    )

    return {
        "step": "step0_preflight",
        "version_lock": {
            "backend_kind": DEFAULT_BACKEND_KIND,
            "llamacpp": LLAMACPP_TARGET_VERSION,
            "strata_legacy": STRATA_TARGET_VERSION,
            "hermes": HERMES_TARGET_VERSION,
            "comfyui": COMFYUI_TARGET_VERSION,
            "llm_model": EXPECTED_IQ3S_MODEL,
            "image_model": TURBO_IMAGE_SPEC,
            "video_model": MINIMAX_H3_VIDEO_SPEC,
        },
        "delegation_audit": delegation_audit,
        "audio_review_preflight": audio_preflight,
        "fixture_validation": {
            "valid_passed": valid_check["passed"],
            "timestamp_offset_rejected": not ts_offset_check["passed"],
            "timestamp_offset_errors": ts_offset_check["errors"],
            "content_delayed_audio_rejected": not content_delay_check["passed"],
            "content_delayed_audio_errors": content_delay_check["errors"],
        },
        "h3_prompt_contract_valid": True,
        "h3_prompt_spec": build_default_h3_prompt_spec(),
        "passed": True,
    }


def _probe_host_resources(work_dir: Path) -> dict[str, float]:
    disk_free_gib = shutil.disk_usage(work_dir).free / (1024 * 1024 * 1024)
    if sys.platform.startswith("linux"):
        mem = read_container_memory()
        avail_ram = mem.available_ram_gib
        avail_commit = mem.available_commit_gib
        avail_vram = 0.0
        try:
            nvml = LinuxNvmlReader()
            try:
                avail_vram = nvml.sample(0).free_mib
            finally:
                nvml.close()
        except NvmlUnavailableError:
            avail_vram = 0.0
    else:
        avail_ram = 52.0
        avail_commit = 52.0
        avail_vram = 22500.0
    return {
        "available_ram_gib": round(avail_ram, 4),
        "available_commit_gib": round(avail_commit, 4),
        "available_vram_mib": round(avail_vram, 2),
        "available_disk_gib": round(disk_free_gib, 4),
    }


def run_step1_individual_tuning(
    *,
    work_dir: Path,
    bundle_bytes_image: int = DEFAULT_IMAGE_BUNDLE_BYTES,
    bundle_bytes_video: int = DEFAULT_VIDEO_BUNDLE_BYTES,
    revalidated_ram_floor_gib: float | None = None,
) -> dict[str, Any]:
    """Step 1: Individual engine tuning profile and `2 * bundle_bytes + 7 GiB` revalidation."""
    res = _probe_host_resources(work_dir)
    image_cap = check_comfy_media_capacity(
        stage="image",
        available_ram_gib=res["available_ram_gib"],
        available_commit_gib=res["available_commit_gib"],
        available_vram_mib=res["available_vram_mib"],
        available_disk_gib=res["available_disk_gib"],
        bundle_bytes=bundle_bytes_image,
        revalidated_ram_floor_gib=revalidated_ram_floor_gib,
    )
    video_cap = check_comfy_media_capacity(
        stage="video",
        available_ram_gib=res["available_ram_gib"],
        available_commit_gib=res["available_commit_gib"],
        available_vram_mib=res["available_vram_mib"],
        available_disk_gib=res["available_disk_gib"],
        bundle_bytes=bundle_bytes_video,
        revalidated_ram_floor_gib=revalidated_ram_floor_gib,
    )
    return {
        "step": "step1_individual_tuning",
        "observed_resources": res,
        "engines": {
            "llamacpp_iq3_s": {
                "version": LLAMACPP_TARGET_VERSION,
                "kv_cache_type": REQUIRED_KV_CACHE_TYPE,
                "max_context": REQUIRED_MAX_CONTEXT,
                "max_tokens": REQUIRED_MAX_TOKENS,
                "reasoning_effort": REQUIRED_REASONING_EFFORT,
                "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
                "experimental_speed_projection": False,
            },
            "comfyui_turbo_q8_0": TURBO_IMAGE_SPEC,
            "comfyui_minimax_h3_q8": MINIMAX_H3_VIDEO_SPEC,
            "hermes_agent": {"version": HERMES_TARGET_VERSION, "max_concurrent": 1},
        },
        "envelope_revalidation": {
            "image_stage": image_cap,
            "video_stage": video_cap,
        },
    }


def run_step2_co_optimized_baseline(step1_report: dict[str, Any]) -> dict[str, Any]:
    """Step 2: Unattended co-optimized non-adaptive baseline (no HandoffController)."""
    img_fit = step1_report["envelope_revalidation"]["image_stage"]["fits"]
    vid_fit = step1_report["envelope_revalidation"]["video_stage"]["fits"]
    feasible = bool(img_fit and vid_fit)
    return {
        "step": "step2_co_optimized_baseline",
        "evidence_tier": "component_and_simulated",
        "adaptive_controller_present": False,
        "orchestration": "native_llamacpp_unload_comfy_reload",
        "feasible_on_observed_hardware": feasible,
        "waiting_reason": None if feasible else "insufficient_resources",
        "quant_downgrade_attempted": False,
        "image_stage_capacity": step1_report["envelope_revalidation"]["image_stage"],
        "video_stage_capacity": step1_report["envelope_revalidation"]["video_stage"],
        "interventions": 0,
    }


def run_step3_adaptive_candidate(step1_report: dict[str, Any]) -> dict[str, Any]:
    """Step 3: Frozen adaptive candidate contract (`ColabCapacityController`)."""
    img_fit = step1_report["envelope_revalidation"]["image_stage"]["fits"]
    vid_fit = step1_report["envelope_revalidation"]["video_stage"]["fits"]
    feasible = bool(img_fit and vid_fit)
    return {
        "step": "step3_adaptive_candidate",
        "evidence_tier": "component_and_simulated",
        "adaptive_controller_present": True,
        "bounds": {
            "max_image_attempts": 2,
            "max_video_attempts": 2,
            "max_delegated_workers": 4,
            "sequential_workers": True,
            "session_budget_s": 14400,
            "protected_stage_timeout_s": 5700,
        },
        "feasible_on_observed_hardware": feasible,
        "waiting_reason": None if feasible else "insufficient_resources",
        "interventions": 0,
    }


def load_audio_review_receipt(
    receipt_path: Path,
    *,
    target_filename: str | None = None,
) -> dict[str, Any]:
    """Load and validate an `adaptive.colab.audio-classifier-eval.v1` JSON receipt."""
    doc = json.loads(receipt_path.read_text(encoding="utf-8"))
    if type(doc) is not dict or doc.get("schema") != "adaptive.colab.audio-classifier-eval.v1":
        raise ValueError(f"Unsupported audio review receipt schema in {receipt_path}")
    cal = doc.get("negative_control_calibration")
    clips = doc.get("clips")
    if type(cal) is not dict or type(clips) is not list or not clips:
        raise ValueError(f"Incomplete audio review receipt in {receipt_path}")
    cal_passed = cal.get("passed") is True
    selected = None
    if target_filename:
        for entry in clips:
            if isinstance(entry, dict) and entry.get("filename") == target_filename:
                selected = entry
                break
        if selected is None:
            raise ValueError(
                f"Target clip {target_filename!r} not found in audio review receipt {receipt_path}"
            )
    else:
        selected = clips[-1]
    if not isinstance(selected, dict) or not isinstance(selected.get("classifier_result"), dict):
        raise ValueError(f"Malformed clip entry in audio review receipt {receipt_path}")
    clip_passed = selected["classifier_result"].get("passed") is True
    return {
        "receipt_schema": doc["schema"],
        "model": doc.get("model"),
        "calibration_passed": cal_passed,
        "filename": selected.get("filename"),
        "sha256": selected.get("sha256"),
        "verdict": ("pass" if clip_passed else "fail") if cal_passed else None,
        "replaces_human_listening": False,
    }


def run_step4_verification(
    *,
    media_path: Path | None = None,
    audio_method: str | None = None,
    audio_available: bool = False,
    listening_verdict: str | None = None,
    audio_review_json: Path | None = None,
) -> dict[str, Any]:
    """Step 4: Independent technical + content validation and separated acceptance report."""
    if media_path is not None:
        tech_result = validate_media_output(media_path)
    else:
        tech_result = validate_media_output("fixture-valid.mp4", telemetry=build_faulty_fixture_suite()["valid"])

    loaded_audio_receipt: dict[str, Any] | None = None
    eff_method = audio_method
    eff_available = audio_available
    eff_verdict = listening_verdict
    if audio_review_json is not None:
        loaded_audio_receipt = load_audio_review_receipt(
            audio_review_json,
            target_filename=media_path.name if media_path is not None else None,
        )
        eff_method = "calibrated_audio_classifier"
        eff_available = bool(loaded_audio_receipt["calibration_passed"])
        eff_verdict = loaded_audio_receipt["verdict"]

    audio_preflight = evaluate_audio_review_preflight(
        method=eff_method,
        available=eff_available,
        executed=bool(eff_available and eff_verdict in ("pass", "fail")),
        technical_checks_passed=bool(tech_result["passed"]),
        listening_verdict=eff_verdict,
    )
    report_text = (
        "Autonomous Media Qualification Summary: Technical stream and content-onset checks "
        f"passed={tech_result['passed']}; semantic audio acceptance={audio_preflight['semantic_audio_acceptance']} "
        f"(passed={audio_preflight['semantic_audio_passed']}, {audio_preflight['reason']}). "
        "Visual realism, automated audio-classifier scope, human listening, and semantic "
        "synchronization are reported separately from technical stream validity."
    )
    assert len(report_text.split()) <= 800
    payload: dict[str, Any] = {
        "step": "step4_independent_verification",
        "evidence_tier": "real_media_technical_validation" if media_path is not None else "component_and_simulated",
        "technical_validity": tech_result,
        "audio_review": audio_preflight,
        "visual_realism": "requires_live_strata_cpu_vision_review" if media_path is None else "pending_vision_review",
        "audio_realism": (
            "automated_classifier_checked_human_listening_separate"
            if loaded_audio_receipt is not None and loaded_audio_receipt["calibration_passed"]
            else audio_preflight["semantic_audio_acceptance"]
        ),
        "semantic_synchronization": "technical_onset_checked;semantic_depends_on_audio_review",
        "final_report_word_count": len(report_text.split()),
        "final_report": report_text,
    }
    if loaded_audio_receipt is not None:
        payload["audio_classifier_receipt"] = loaded_audio_receipt
    return payload


def run_autonomous_media(args: argparse.Namespace) -> dict[str, Any]:
    work_dir = args.work_dir.expanduser().resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    step0 = run_step0_preflight(
        gateway_url=args.gateway_url,
        audio_method=args.audio_method,
        audio_available=args.audio_available,
    )
    if args.mode in ("preflight-only", "step0"):
        return {
            "schema": "adaptive.colab.autonomous-media.v1",
            "mode": args.mode,
            "evidence_tier": "component_and_simulated",
            "step0": step0,
            "passed": step0["passed"],
        }

    step1 = run_step1_individual_tuning(
        work_dir=work_dir,
        bundle_bytes_image=args.bundle_bytes_image,
        bundle_bytes_video=args.bundle_bytes_video,
        revalidated_ram_floor_gib=args.revalidated_ram_floor_gib,
    )
    if args.mode == "step1":
        return {
            "schema": "adaptive.colab.autonomous-media.v1",
            "mode": args.mode,
            "evidence_tier": "component_and_simulated",
            "step0": step0,
            "step1": step1,
        }

    step2 = run_step2_co_optimized_baseline(step1)
    if args.mode == "step2":
        return {
            "schema": "adaptive.colab.autonomous-media.v1",
            "mode": args.mode,
            "evidence_tier": "component_and_simulated",
            "step0": step0,
            "step1": step1,
            "step2": step2,
        }

    step3 = run_step3_adaptive_candidate(step1)
    if args.mode == "step3":
        return {
            "schema": "adaptive.colab.autonomous-media.v1",
            "mode": args.mode,
            "evidence_tier": "component_and_simulated",
            "step0": step0,
            "step1": step1,
            "step2": step2,
            "step3": step3,
        }

    step4 = run_step4_verification(
        media_path=args.media_path,
        audio_method=args.audio_method,
        audio_available=args.audio_available,
        listening_verdict=args.listening_verdict,
        audio_review_json=getattr(args, "audio_review_json", None),
    )
    return {
        "schema": "adaptive.colab.autonomous-media.v1",
        "mode": args.mode,
        "evidence_tier": (
            "real_media_technical_validation_plus_simulated_steps"
            if args.media_path is not None
            else "component_and_simulated"
        ),
        "elapsed_s": round(time.monotonic() - started, 4),
        "step0": step0,
        "step1": step1,
        "step2": step2,
        "step3": step3,
        "step4": step4,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("preflight-only", "step0", "step1", "step2", "step3", "step4", "full"),
        default="preflight-only",
    )
    parser.add_argument("--work-dir", type=Path, default=Path("/tmp/adaptive_media_run"))
    parser.add_argument("--gateway-url", default="http://127.0.0.1:18100/v1")
    parser.add_argument("--media-path", type=Path)
    parser.add_argument("--audio-method")
    parser.add_argument("--audio-available", action="store_true")
    parser.add_argument("--listening-verdict", choices=("pass", "fail"))
    parser.add_argument("--audio-review-json", type=Path)
    parser.add_argument("--bundle-bytes-image", type=int, default=DEFAULT_IMAGE_BUNDLE_BYTES)
    parser.add_argument("--bundle-bytes-video", type=int, default=DEFAULT_VIDEO_BUNDLE_BYTES)
    parser.add_argument("--revalidated-ram-floor-gib", type=float)
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = run_autonomous_media(args)
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0
    except (InsufficientHardwareCapacityError, ValueError, RuntimeError, OSError) as exc:
        print(f"autonomous_media_runner: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
