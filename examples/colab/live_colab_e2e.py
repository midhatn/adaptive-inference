# SPDX-License-Identifier: Apache-2.0
"""Reproducible live Google Colab T4 & L4 end-to-end orchestration runner.

Encodes the exact hardware-partitioned live verification workflows for:
- `--tier t4`: Low-RAM (`~12.7 GiB`, `--mmap-experts --ple-io direct`) always-on
  `IQ3_S` lifecycle, Tier-1 `POST /v1/vram` shrink/restore (`vram_timeout_s=30.0`),
  live `/v1` completion, external-PGID `h264_nvenc` + CPU contention -> Tier-2
  park -> hysteresis resume (`distinct_owner`), active `cpp17-stdout.v1`
  interrupt + retry (`23 units`), `nvenc-testclip.v1` (90 frames,
  `LD_LIBRARY_PATH=/usr/lib64-nvidia`, `job_memory_mib=None`), atomic snapshot
  sync/restore, and Hermes `v0.23.6` persistence.
- `--tier l4`: Heavy media (`~52.9 GiB` RAM, `23 GiB` VRAM, `--resident-experts
  --vision`) Autonomous Media Test with ComfyUI `v0.47.4` (`--cache-none`):
  exact battle-tested `Turbo Q8_0` (`1024x576`, 8 steps, Euler, CFG 1.0) and
  `MiniMax-H3 Ref2VA` (`960x544`, 141 frames @ 24 fps, 20 steps, native audio,
  official `Comfy-Org/MiniMax-H3` 8-bit safetensors or optional `--gguf-loader`
  for future `Q4_K_M` text-encoder evaluation), Step 2 co-optimized non-adaptive
  baseline vs Step 3 frozen adaptive `ColabHost` `acquire_tool`/`complete_tool`,
  6-frame contact sheet extraction, live `IQ3_S + CPU strata-vision` critique
  (defaulting to `max_tokens=REQUIRED_MAX_TOKENS` so reasoning is never truncated
  mid-sentence), `validate_media_output`, and optional calibrated audio review.

Use `--dry-run-plan` on any platform (no GPU or models required) to inspect and
validate the exact launch command, H3 prompt contract, ComfyUI workflow JSONs,
and vision review payload.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Mapping
import urllib.request

from aiohttp import ClientSession, ClientTimeout

from adaptive_inference.colab.boot_state import (
    observe_linux_boot,
    restore_state_snapshot,
    sync_state_snapshot,
)
from adaptive_inference.colab.colab_host import ColabHost
from adaptive_inference.colab.hermes_bridge import HermesSessionAdapter
from adaptive_inference.colab.linux_activity import ColabContentionPolicy, LinuxActivityReader
from adaptive_inference.colab.linux_recipes import (
    COLAB_COMFY_VIDEO_REQUIREMENTS,
    COMFYUI_TARGET_VERSION,
    LinuxCompilerSettings,
    LinuxExecutable,
    LinuxVideoSettings,
    MINIMAX_H3_VIDEO_SPEC,
    TURBO_IMAGE_SPEC,
    evaluate_audio_review_preflight,
    prepare_linux_cpp_recipe,
    prepare_linux_video_recipe,
    run_linux_cpp_recipe,
    run_linux_video_recipe,
    validate_h3_prompt_spec,
    validate_media_output,
    verify_linux_cpp_artifacts,
    verify_linux_video_artifacts,
)
from adaptive_inference.colab.llamacpp_adapter import (
    DEFAULT_MODEL_ID,
    LlamaCppLaunchSpec,
    LlamaCppLinuxAdapter,
    LlamaCppUnsupportedOperationError,
    read_container_memory,
)
from adaptive_inference.colab.nvml_linux import LinuxNvmlReader
from adaptive_inference.colab.profile import (
    DEFAULT_BACKEND_KIND,
    LLAMACPP_TARGET_VERSION,
    REQUIRED_MAX_CONTEXT,
    REQUIRED_MAX_TOKENS,
    REQUIRED_REASONING_BUDGET_TOKENS,
    REQUIRED_REASONING_EFFORT,
    STRATA_TARGET_VERSION,
    ColabProfile,
)
from adaptive_inference.colab.strata_adapter import (
    StrataLaunchSpec,
    StrataLinuxAdapter,
)
from adaptive_inference.config import Config
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_spec import TaskSpec
from adaptive_inference.task_store import TaskStore

try:
    from examples.colab.autonomous_media_runner import build_default_h3_prompt_spec
    from examples.colab.contention_workloads import run_cpu_contention_pulse, run_gpu_nvenc_contention
except ImportError:
    _colab_dir = str(Path(__file__).resolve().parent)
    if _colab_dir not in sys.path:
        sys.path.insert(0, _colab_dir)
    from autonomous_media_runner import build_default_h3_prompt_spec
    from contention_workloads import run_cpu_contention_pulse, run_gpu_nvenc_contention

DEFAULT_TURBO_UNET = "qwen-image-2.1-turbo-Q8_0.gguf"
DEFAULT_TURBO_CLIP = "qwen_image21_te.safetensors"
DEFAULT_TURBO_VAE = "qwen_image_2.1_vae_bf16.safetensors"
DEFAULT_H3_UNET_SAFETENSORS = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
DEFAULT_H3_CLIP_SAFETENSORS = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
DEFAULT_H3_VIDEO_VAE = "minimax_h3_video_vae_fp16.safetensors"
DEFAULT_H3_AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"
DEFAULT_TURBO_PROMPT = (
    "Wide daylight racetrack photograph clearly showing two distinct Formula cars side by side: "
    "a bright crimson red racing car in the left lane and a royal cobalt blue racing car in the "
    "right lane, crisp sharp focus, realistic asphalt, grounded tire contact shadows, no logos, "
    "no captions, no spectators"
)


def align_minimax_frame_count(n: int) -> int:
    """Match ComfyUI `nodes_minimax_h3.align_frame_count` (`frame_count % 17 == 5`)."""
    count = max(5, int(n))
    while count % 17 != 5:
        count += 1
    return count


def format_h3_prompt(spec: Mapping[str, Any]) -> str:
    """Validate and serialize the six required MiniMax-H3 Ref2VA prompt fields."""
    validated = validate_h3_prompt_spec(dict(spec))
    subj = validated["subject_definitions"]
    if isinstance(subj, Mapping):
        subj_lines = "\n".join(f"- {k}: {v}" for k, v in subj.items())
    else:
        subj_lines = str(subj).strip()
    return (
        f"subject_definitions:\n{subj_lines}\n\n"
        f"summary: {validated['summary']}\n"
        f"retention_analysis: {validated['retention_analysis']}\n"
        f"detailed_description: {validated['detailed_description']}\n"
        f"overall_soundscape: {validated['overall_soundscape']}\n"
        f"non_diegetic_music: {validated['non_diegetic_music']}"
    )


def build_turbo_q8_workflow(
    *,
    prompt: str = DEFAULT_TURBO_PROMPT,
    seed: int = 777,
    filename_prefix: str = "turbo_q8_ref",
    unet_name: str = DEFAULT_TURBO_UNET,
    clip_name: str = DEFAULT_TURBO_CLIP,
    vae_name: str = DEFAULT_TURBO_VAE,
    shift: float = 3.1,
) -> dict[str, Any]:
    """Build exact verified ComfyUI v0.47.4 Qwen-Image-2.1 Turbo Q8_0 workflow."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Turbo reference prompt must be a non-empty string")
    return {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet_name}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "qwen_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": float(shift)}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt.strip()}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {
            "class_type": "EmptyLatentImage",
            "inputs": {
                "width": TURBO_IMAGE_SPEC["width"],
                "height": TURBO_IMAGE_SPEC["height"],
                "batch_size": 1,
            },
        },
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0],
                "seed": int(seed),
                "steps": int(TURBO_IMAGE_SPEC["sigma_intervals"]),
                "cfg": float(TURBO_IMAGE_SPEC["cfg"]),
                "sampler_name": str(TURBO_IMAGE_SPEC["sampler"]).lower(),
                "scheduler": "simple",
                "positive": ["5", 0],
                "negative": ["6", 0],
                "latent_image": ["7", 0],
                "denoise": 1.0,
            },
        },
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": filename_prefix}},
    }


def build_minimax_h3_ref2va_workflow(
    *,
    ref_image_filename: str,
    prompt_spec: Mapping[str, Any] | None = None,
    seed: int = 303,
    cfg: float = 5.0,
    filename_prefix: str = "minimax_h3_20step_141f",
    unet_name: str = DEFAULT_H3_UNET_SAFETENSORS,
    clip_name: str = DEFAULT_H3_CLIP_SAFETENSORS,
    video_vae_name: str = DEFAULT_H3_VIDEO_VAE,
    audio_vae_name: str = DEFAULT_H3_AUDIO_VAE,
    use_gguf_loader: bool = False,
    shift_video: float = 12.0,
    shift_audio: float = 3.0,
) -> dict[str, Any]:
    """Build exact verified ComfyUI v0.47.4 MiniMax-H3 Ref2VA 20-step 141-frame workflow."""
    if not isinstance(ref_image_filename, str) or not ref_image_filename.strip():
        raise ValueError("ref_image_filename must be a non-empty string")
    if not isinstance(cfg, (int, float)) or not math.isfinite(float(cfg)) or float(cfg) <= 0.0:
        raise ValueError(f"cfg must be a finite positive number, got {cfg!r}")
    frames = MINIMAX_H3_VIDEO_SPEC["frames"]
    if align_minimax_frame_count(frames) != frames:
        raise ValueError(f"MiniMax-H3 frame count {frames} is not aligned to n % 17 == 5")
    formatted_prompt = format_h3_prompt(prompt_spec or build_default_h3_prompt_spec())

    unet_is_gguf = unet_name.lower().endswith(".gguf")
    clip_is_gguf = clip_name.lower().endswith(".gguf")
    force_both_gguf = bool(use_gguf_loader and not unet_is_gguf and not clip_is_gguf)
    unet_node = (
        {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet_name}}
        if (unet_is_gguf or force_both_gguf)
        else {"class_type": "UNETLoader", "inputs": {"unet_name": unet_name, "weight_dtype": "default"}}
    )
    clip_node = (
        {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": clip_name, "type": "minimax"}}
        if (clip_is_gguf or force_both_gguf)
        else {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "minimax"}}
    )
    return {
        "1": unet_node,
        "2": clip_node,
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": video_vae_name}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": audio_vae_name}},
        "5": {"class_type": "LoadImage", "inputs": {"image": ref_image_filename.strip()}},
        "6": {
            "class_type": "MiniMaxH3SigmaShift",
            "inputs": {
                "model": ["1", 0],
                "shift_video": float(shift_video),
                "shift_audio": float(shift_audio),
            },
        },
        "7": {
            "class_type": "MiniMaxH3ReferenceToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "audio_vae": ["4", 0],
                "prompt": formatted_prompt,
                "width": MINIMAX_H3_VIDEO_SPEC["width"],
                "height": MINIMAX_H3_VIDEO_SPEC["height"],
                "length": frames,
                "ref_image_size": "match",
                "ref_images.ref_image_0": ["5", 0],
            },
        },
        "8": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["7", 0]}},
        "9": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["6", 0],
                "seed": int(seed),
                "steps": MINIMAX_H3_VIDEO_SPEC["steps"],
                "cfg": float(cfg),
                "sampler_name": "euler",
                "scheduler": "simple",
                "positive": ["7", 0],
                "negative": ["8", 0],
                "latent_image": ["7", 1],
                "denoise": 1.0,
            },
        },
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["9", 0], "vae": ["4", 0]}},
        "12": {
            "class_type": "CreateVideo",
            "inputs": {
                "images": ["10", 0],
                "fps": float(MINIMAX_H3_VIDEO_SPEC["fps"]),
                "audio": ["11", 0],
            },
        },
        "13": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["12", 0],
                "filename_prefix": filename_prefix,
                "format": "mp4",
                "codec": "h264",
            },
        },
    }


def compute_sampled_frame_indices(total_frames: int = 141, count: int = 6) -> list[int]:
    """Return `count` evenly-spaced 0-based frame indices spanning `[0, total_frames - 1]`."""
    if total_frames < 1 or count < 1:
        raise ValueError("total_frames and count must be >= 1")
    if count == 1 or total_frames == 1:
        return [0]
    step = (total_frames - 1) / (count - 1)
    return [int(round(i * step)) for i in range(count)]


def extract_contact_sheet_and_keyframes(
    media_path: Path | str,
    out_dir: Path | str,
    *,
    total_frames: int = 141,
    count: int = 6,
    ffmpeg_path: str = "ffmpeg",
) -> dict[str, Any]:
    """Extract 6 evenly-spaced PNG keyframes and a 3x2 contact sheet via ffmpeg."""
    src = Path(media_path)
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    indices = compute_sampled_frame_indices(total_frames=total_frames, count=count)
    frame_paths: list[Path] = []
    for idx in indices:
        fp = dst / f"frame_{idx:03d}.png"
        proc = subprocess.run(
            [
                ffmpeg_path, "-hide_banner", "-nostdin", "-v", "error", "-y",
                "-i", str(src),
                "-vf", f"select=eq(n\\,{idx})",
                "-vframes", "1",
                str(fp),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not fp.is_file():
            raise RuntimeError(f"Failed to extract frame {idx}: {proc.stderr.decode('utf-8', errors='replace')}")
        frame_paths.append(fp)

    select_expr = "+".join(f"eq(n\\,{idx})" for idx in indices)
    sheet_path = dst / "contact_sheet_3x2.png"
    cols = 3
    rows = max(1, (len(indices) + cols - 1) // cols)
    proc_sheet = subprocess.run(
        [
            ffmpeg_path, "-hide_banner", "-nostdin", "-v", "error", "-y",
            "-i", str(src),
            "-vf", f"select='{select_expr}',scale=480:272,tile={cols}x{rows}",
            "-frames:v", "1",
            str(sheet_path),
        ],
        capture_output=True,
        check=False,
    )
    if proc_sheet.returncode != 0 or not sheet_path.is_file():
        raise RuntimeError(f"Failed to build contact sheet: {proc_sheet.stderr.decode('utf-8', errors='replace')}")
    return {
        "frame_indices": indices,
        "frames": [str(p) for p in frame_paths],
        "contact_sheet": str(sheet_path),
    }


def _image_data_url(path: Path) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64,{b64}"


def build_vision_review_payload(
    *,
    model: str,
    image_paths: list[Path],
    max_tokens: int = REQUIRED_MAX_TOKENS,
    reasoning_effort: str = REQUIRED_REASONING_EFFORT,
    embed_bytes: bool = True,
    backend_kind: str = DEFAULT_BACKEND_KIND,
) -> dict[str, Any]:
    """Build OpenAI-compatible multimodal critique payload without low `max_tokens` truncation."""
    if max_tokens < 1024:
        raise ValueError(
            f"Vision review max_tokens={max_tokens} risks truncating high-reasoning IQ3_S output; "
            f"use >= 1024 (default REQUIRED_MAX_TOKENS={REQUIRED_MAX_TOKENS})"
        )
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "Inspect the reference image and sampled video frames of the red and blue racing cars. "
                "Assess separately: (1) Presence of both cars, (2) Identity preservation (red vs blue "
                "livery, wings, helmets, logos/captions), (3) Temporal/spatial artifacting (wheels, "
                "shadows, side-view bodywork), and (4) Motion consistency. Note defects honestly."
            ),
        }
    ]
    for p in image_paths:
        url = _image_data_url(p) if embed_bytes else f"file://{p.as_posix()}"
        content.append({"type": "image_url", "image_url": {"url": url}})
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": int(max_tokens),
        "reasoning_effort": reasoning_effort,
    }
    # Under backend_kind="llamacpp", reasoning-budget=8192 is enforced in the llama-server
    # preset INI and adapters.prepare_request("llamacpp", body) forbids Strata-only body keys.
    if backend_kind == "strata":
        payload["reasoning_budget_tokens"] = REQUIRED_REASONING_BUDGET_TOKENS
    return payload


def _apply_video_prompt_extra(prompt_spec: Mapping[str, Any], extra: str | None) -> dict[str, Any]:
    spec = dict(prompt_spec)
    if extra and str(extra).strip():
        spec["detailed_description"] = (
            str(spec.get("detailed_description", "")).rstrip() + " " + str(extra).strip()
        ).strip()
    return spec


def _load_audio_review_module() -> Any:
    try:
        from examples.colab import audio_review as _audio_review

        return _audio_review
    except ImportError:
        colab_dir = str(Path(__file__).resolve().parent)
        if colab_dir not in sys.path:
            sys.path.insert(0, colab_dir)
        import audio_review as _audio_review  # type: ignore[import-not-found]

        return _audio_review


def _build_audio_preflight_from_eval(
    audio_eval: Mapping[str, Any],
    *,
    technical_checks_passed: bool,
) -> dict[str, Any]:
    clips = audio_eval.get("clips")
    if isinstance(clips, list) and clips and isinstance(clips[0], Mapping):
        existing = clips[0].get("audio_review_preflight")
        if isinstance(existing, Mapping):
            return dict(existing)
    cal_passed = bool((audio_eval.get("negative_control_calibration") or {}).get("passed"))
    if not cal_passed:
        return evaluate_audio_review_preflight(
            method="calibrated_audio_classifier",
            available=False,
            executed=False,
            technical_checks_passed=technical_checks_passed,
            listening_verdict=None,
        )
    return evaluate_audio_review_preflight(
        method="calibrated_audio_classifier",
        available=True,
        executed=True,
        technical_checks_passed=technical_checks_passed,
        listening_verdict="pass" if audio_eval.get("all_clips_passed") else "fail",
    )


def build_dry_run_plan(args: argparse.Namespace) -> dict[str, Any]:
    """Emit a validated hardware-partitioned live execution plan without needing a GPU."""
    backend_kind = getattr(args, "backend", DEFAULT_BACKEND_KIND)
    profile = (
        ColabProfile.t4_preset(
            backend_kind=backend_kind, local_state_dir=args.local_dir, persist_dir=args.persist_dir
        )
        if args.tier == "t4"
        else ColabProfile.l4_preset(
            backend_kind=backend_kind, local_state_dir=args.local_dir, persist_dir=args.persist_dir
        )
    )
    h3_spec = build_default_h3_prompt_spec()
    plan: dict[str, Any] = {
        "schema": "adaptive.colab.live-e2e-plan.v1",
        "evidence_tier": "dry_run_plan_only",
        "tier": args.tier,
        "backend_kind": backend_kind,
        "versions": {
            "llamacpp": LLAMACPP_TARGET_VERSION,
            "strata": STRATA_TARGET_VERSION,
            "comfyui": COMFYUI_TARGET_VERSION,
            "hermes": profile.hermes_version,
        },
        "iq3_s_baseline": {
            "max_context": REQUIRED_MAX_CONTEXT,
            "max_tokens": REQUIRED_MAX_TOKENS,
            "reasoning_effort": REQUIRED_REASONING_EFFORT,
            "reasoning_budget_tokens": REQUIRED_REASONING_BUDGET_TOKENS,
            "experimental_speed_projection": False,
        },
        "vram_timeout_s": args.vram_timeout_s,
    }
    if args.tier == "t4":
        plan["partition_role"] = "low_ram_always_on_contention_tools_and_recovery"
        plan["stages"] = (
            [
                "load_iq3s_llamacpp_lm_mmap_lzm_on_cmoe_cache_ram_0",
                "verify_tier1_shrink_vram_refused_fail_closed",
                "live_gateway_v1_completion",
                "external_pgid_nvenc_and_cpu_contention_to_tier2_park",
                "hysteresis_auto_resume_distinct_owner",
                "cpp17_stdout_interrupt_and_retry_23_units",
                "nvenc_testclip_90_frames_job_memory_none",
                "atomic_snapshot_sync_and_restore",
                "hermes_persistence_session_check",
            ]
            if backend_kind == "llamacpp"
            else [
                "load_iq3s_mmap_experts_ple_io_direct",
                "tier1_vram_shrink_1400_and_restore_0",
                "live_gateway_v1_completion",
                "external_pgid_nvenc_and_cpu_contention_to_tier2_park",
                "hysteresis_auto_resume_distinct_owner",
                "cpp17_stdout_interrupt_and_retry_23_units",
                "nvenc_testclip_90_frames_job_memory_none",
                "atomic_snapshot_sync_and_restore",
                "hermes_persistence_session_check",
            ]
        )
    else:
        plan["partition_role"] = "heavy_autonomous_media_test_20step_141f"
        plan["turbo_workflow"] = build_turbo_q8_workflow(seed=args.image_seed)
        h3_unet_name = getattr(args, "h3_unet", None) or DEFAULT_H3_UNET_SAFETENSORS
        h3_clip_name = getattr(args, "h3_clip", None) or DEFAULT_H3_CLIP_SAFETENSORS
        h3_cfg = float(getattr(args, "h3_cfg", 5.0))
        if args.use_gguf_loader and not (
            h3_unet_name.lower().endswith(".gguf") or h3_clip_name.lower().endswith(".gguf")
        ):
            raise ValueError(
                "--use-gguf-loader requires --h3-unet and/or --h3-clip ending in .gguf "
                f"(got {h3_unet_name!r}, {h3_clip_name!r})"
            )
        use_gguf = bool(
            args.use_gguf_loader
            or h3_unet_name.lower().endswith(".gguf")
            or h3_clip_name.lower().endswith(".gguf")
        )
        h3_spec = _apply_video_prompt_extra(h3_spec, getattr(args, "video_prompt_extra", None))
        plan["h3_quant_evaluation"] = {
            "mode": "explicit_gguf_ram_relief_eval" if use_gguf else "locked_int8_baseline",
            "use_gguf_loader": use_gguf,
            "unet_name": h3_unet_name,
            "clip_name": h3_clip_name,
            "cfg": h3_cfg,
            "video_prompt_extra": getattr(args, "video_prompt_extra", None),
        }
        plan["run_audio_classifier"] = bool(getattr(args, "run_audio_classifier", False))
        plan["minimax_h3_workflow"] = build_minimax_h3_ref2va_workflow(
            ref_image_filename="turbo_q8_ref.png",
            prompt_spec=h3_spec,
            seed=args.video_seed,
            cfg=h3_cfg,
            unet_name=h3_unet_name,
            clip_name=h3_clip_name,
            use_gguf_loader=bool(args.use_gguf_loader),
        )
        plan["h3_prompt_spec"] = h3_spec
        plan["sampled_frame_indices"] = compute_sampled_frame_indices(
            total_frames=MINIMAX_H3_VIDEO_SPEC["frames"], count=6
        )
        plan["vision_review_payload_preview"] = build_vision_review_payload(
            model=args.model_name,
            image_paths=[Path("turbo_q8_ref.png"), Path("contact_sheet_3x2.png")],
            max_tokens=args.vision_max_tokens,
            embed_bytes=False,
            backend_kind=backend_kind,
        )
        plan["comfy_flags"] = ["--cache-none", "--listen", "127.0.0.1", "--port", str(args.comfy_port)]
        plan["revalidated_ram_floor_gib"] = args.revalidated_ram_floor_gib
    return plan


def _comfy_post_prompt(base_url: str, workflow: dict[str, Any]) -> str:
    body = json.dumps({"prompt": workflow}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/prompt",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    pid = payload.get("prompt_id")
    if not isinstance(pid, str) or not pid:
        raise RuntimeError(f"ComfyUI /prompt returned invalid prompt_id: {payload!r}")
    return pid


def _comfy_wait_prompt(
    base_url: str,
    prompt_id: str,
    *,
    nvml: LinuxNvmlReader,
    timeout_s: float = 5400.0,
) -> dict[str, Any]:
    t0 = time.monotonic()
    min_ram = float("inf")
    peak_vram = 0.0
    while time.monotonic() - t0 < timeout_s:
        mem = read_container_memory()
        gpu = nvml.sample(0)
        min_ram = min(min_ram, mem.available_ram_gib)
        peak_vram = max(peak_vram, gpu.used_mib)
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/history/{prompt_id}", timeout=15) as resp:
            hist = json.loads(resp.read().decode("utf-8"))
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = entry.get("status", {})
            if status.get("completed") or status.get("status_str") in ("success", "error"):
                return {
                    "prompt_id": prompt_id,
                    "elapsed_s": round(time.monotonic() - t0, 2),
                    "min_available_ram_gib": round(min_ram, 3),
                    "peak_vram_used_mib": round(peak_vram, 2),
                    "status": status,
                    "outputs": entry.get("outputs", {}),
                }
        time.sleep(2.0)
    raise TimeoutError(f"ComfyUI prompt {prompt_id} exceeded {timeout_s}s")


def build_linux_nvenc_env(base_env: Mapping[str, str] | None = None) -> tuple[tuple[str, str], ...]:
    """Build an explicit, sanitized environment tuple for Linux FFmpeg h264_nvenc execution."""
    source = os.environ if base_env is None else base_env
    pairs: list[tuple[str, str]] = []
    default_path = "/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    pairs.append(("PATH", str(source.get("PATH") or default_path)))
    if source.get("HOME"):
        pairs.append(("HOME", str(source["HOME"])))
    lib_candidates = ["/usr/lib64-nvidia", "/usr/local/nvidia/lib64", "/usr/local/nvidia/lib"]
    existing_ld = [p for p in str(source.get("LD_LIBRARY_PATH", "")).split(":") if p]
    ld_parts: list[str] = []
    for entry in (*lib_candidates, *existing_ld):
        if entry in existing_ld or Path(entry).is_dir():
            if entry not in ld_parts:
                ld_parts.append(entry)
    if ld_parts:
        pairs.append(("LD_LIBRARY_PATH", ":".join(ld_parts)))
    for key in ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES"):
        val = source.get(key)
        if val:
            pairs.append((key, str(val)))
    return tuple(pairs)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(64 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _build_live_adapter_and_gateway(
    profile: ColabProfile,
    local_dir: Path,
    *,
    tier: str,
    vram_timeout_s: float,
    ready_timeout_s: float,
) -> tuple[Any, Config]:
    if profile.backend_kind == "llamacpp":
        cfg_path = local_dir / "llamacpp.json"
        if not cfg_path.is_file():
            raise FileNotFoundError(
                f"Missing {cfg_path}; run examples/colab/setup_colab.py --tier {tier} --backend llamacpp first"
            )
        spec = LlamaCppLaunchSpec.from_config_file(cfg_path)
        adapter = LlamaCppLinuxAdapter(
            spec,
            require_low_ram_flags=(tier == "t4"),
            ready_timeout_s=ready_timeout_s,
            state_dir=local_dir,
        )
        gw_cfg = Config(
            host="127.0.0.1",
            port=profile.gateway.port,
            backend_kind="llamacpp",
            backend_url=f"http://{spec.host}:{spec.port}/v1",
            backend_revision=f"llamacpp-{profile.llamacpp_version}",
            upstream_timeout_s=1200.0,
            upstream_read_timeout_s=900.0,
        )
        return adapter, gw_cfg

    strata_cfg_path = local_dir / "strata.json"
    if not strata_cfg_path.is_file():
        raise FileNotFoundError(
            f"Missing {strata_cfg_path}; run examples/colab/setup_colab.py --tier {tier} --backend strata first"
        )
    from adaptive_inference.cli import _resolve_strata_executable

    strata_exe, strata_mode, control_dir = _resolve_strata_executable(profile)
    spec = StrataLaunchSpec(
        executable=strata_exe,
        config_path=strata_cfg_path,
        ready_file=local_dir / "strata-ready.json",
        port=profile.strata_port,
        mode=strata_mode,
        cwd=control_dir,
        strata_control_dir=control_dir,
        vram_elastic=profile.vram_elastic,
        low_ram_t4=(tier == "t4"),
    )
    adapter = StrataLinuxAdapter(
        spec,
        vram_timeout_s=vram_timeout_s,
        ready_timeout_s=ready_timeout_s,
        state_dir=local_dir,
    )
    gw_cfg = Config(
        host="127.0.0.1",
        port=profile.gateway.port,
        backend_kind="strata",
        backend_url=f"http://127.0.0.1:{profile.strata_port}/v1",
        backend_revision=f"strata-{profile.strata_version}",
        upstream_timeout_s=1200.0,
        upstream_read_timeout_s=900.0,
    )
    return adapter, gw_cfg


async def _run_live_t4(args: argparse.Namespace) -> dict[str, Any]:
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Live T4 E2E requires a Linux Colab Tesla T4 host (use --dry-run-plan off-host)")
    profile = ColabProfile.load(args.profile) if args.profile else ColabProfile.t4_preset(
        backend_kind=args.backend, local_state_dir=args.local_dir, persist_dir=args.persist_dir
    )
    local_dir = args.local_dir.expanduser().resolve()
    persist_dir = (args.persist_dir or (local_dir.parent / "adaptive_persist_t4")).expanduser().resolve()
    local_dir.mkdir(parents=True, exist_ok=True)
    adapter, gw_cfg = _build_live_adapter_and_gateway(
        profile,
        local_dir,
        tier="t4",
        vram_timeout_s=args.vram_timeout_s,
        ready_timeout_s=540.0,
    )
    policy = ColabContentionPolicy(recovery_s=5.0)
    host_ref: list[ColabHost] = []
    reader = LinuxActivityReader(
        owned_pgids_fn=lambda: host_ref[0].owned_pgids() if host_ref else adapter.owned_pgids(),
        interactive_active_fn=lambda: bool(host_ref and host_ref[0].interactive_requests_active()),
        restoring_active_fn=lambda: bool(host_ref and host_ref[0].adapter_restoring_active()),
    )
    host = ColabHost(
        gw_cfg,
        local_dir=local_dir,
        persist_dir=persist_dir,
        adapter=adapter,
        policy=policy,
        reader=reader,
        restore_requirements=profile.restore_requirements,
        restore_disk_gib=profile.operational_restore_disk_gib,
    )
    host_ref.append(host)
    nvml = LinuxNvmlReader()
    result: dict[str, Any] = {
        "schema": "adaptive.colab.t4-live-e2e.v2",
        "evidence_tier": "real_end_to_end",
        "host_boot": observe_linux_boot(),
    }
    try:
        t0 = time.monotonic()
        await asyncio.wait_for(adapter.start(), timeout=540.0)
        await host.start(parked=False, timeout_s=600.0)
        await host.new_task("colab-t4-live-e2e", "Run T4 contention/tool handoffs and restore IQ3_S")
        gpu = nvml.sample(0)
        mem = read_container_memory()
        owner1 = adapter.owner_id
        result["iq3_s_live"] = {
            "owner_id": owner1,
            "load_s": round(time.monotonic() - t0, 2),
            "available_ram_gib": round(mem.available_ram_gib, 3),
            "vram_used_mib": gpu.used_mib,
            "vram_free_mib": gpu.free_mib,
        }
        if profile.backend_kind == "llamacpp":
            try:
                await adapter.shrink_vram(1400)
                raise RuntimeError("Expected LlamaCppLinuxAdapter.shrink_vram to fail closed")
            except LlamaCppUnsupportedOperationError as exc:
                result["tier1_vram"] = {"supported": False, "fail_closed_refusal": str(exc)}
        else:
            shrunk = await adapter.shrink_vram(1400)
            restored_vram = await adapter.restore_vram(0)
            result["tier1_vram"] = {"shrink": shrunk, "restore": restored_vram}

        t_inf = time.monotonic()
        async with ClientSession(timeout=ClientTimeout(total=600), trust_env=False) as client:
            async with client.post(
                host.bound_gateway_url + "/chat/completions",
                json={
                    "model": args.model_name,
                    "messages": [{"role": "user", "content": "Reply with exactly: T4_LIVE_OK"}],
                    "max_tokens": args.t4_max_tokens,
                },
            ) as resp:
                body = await resp.json()
                result["live_gateway_inference"] = {
                    "status": resp.status,
                    "elapsed_s": round(time.monotonic() - t_inf, 2),
                    "content": body.get("choices", [{}])[0].get("message", {}).get("content"),
                    "usage": body.get("usage"),
                }

        nvenc_res, cpu_res = await asyncio.gather(
            run_gpu_nvenc_contention(duration_s=5.0),
            run_cpu_contention_pulse(duration_s=5.0, workers=2),
        )
        t_res = time.monotonic()
        while host.controller.state != "ready" and time.monotonic() - t_res < 300.0:
            await asyncio.sleep(1.0)
        result["m3_contention_and_yield"] = {
            "nvenc": nvenc_res,
            "cpu": cpu_res,
            "resumed_state": host.controller.state,
            "new_owner_id": adapter.owner_id,
            "distinct_owner": adapter.owner_id != owner1,
        }
        # M4 native POSIX recipes (cpp17 + h264_nvenc) under ColabHost controller handoff
        work_tools = local_dir / "tool_runs"
        work_tools.mkdir(parents=True, exist_ok=True)
        cmake_exe = LinuxExecutable.from_path(Path(shutil.which("cmake") or "/usr/bin/cmake"))
        ctest_exe = LinuxExecutable.from_path(Path(shutil.which("ctest") or "/usr/bin/ctest"))
        cxx_exe = LinuxExecutable.from_path(Path(shutil.which("g++") or "/usr/bin/g++"))
        make_exe = LinuxExecutable.from_path(Path(shutil.which("make") or "/usr/bin/make"))
        cpp_settings = LinuxCompilerSettings(cmake=cmake_exe, ctest=ctest_exe, compiler=cxx_exe, make=make_exe, environment=(("PATH", "/usr/bin:/bin"),))
        from adaptive_inference.task_spec import BUDGET, COMPILER_SCHEMA, VIDEO_SCHEMA
        from adaptive_inference.colab.linux_recipes import CPP_RECIPE_ID, VIDEO_RECIPE_ID

        cpp_spec = TaskSpec(
            {
                "schema": COMPILER_SCHEMA,
                "prompt": "Print exactly 23 units to stdout.",
                "inputs": [],
                "outputs": [],
                "budget": dict(BUDGET),
                "validation": {"validator": None},
                "compiler": {
                    "recipe_id": CPP_RECIPE_ID,
                    "expected_stdout": "23 units\n",
                    "max_source_chars": 4096,
                    "max_runs": 4,
                },
            }
        )
        cpp_args = {"recipe_id": CPP_RECIPE_ID, "source": '#include <iostream>\nint main() { std::cout << "23 units\\n"; return 0; }\n'}
        cpp_op = hashlib.md5(b"t4-live-cpp-pass").hexdigest()
        cpp_recipe = prepare_linux_cpp_recipe(
            cpp_settings,
            spec=cpp_spec,
            args=cpp_args,
            operation_id=cpp_op,
            root=work_tools,
        )
        cpp_res = await run_linux_cpp_recipe(
            host.controller,
            cpp_recipe,
            task_deadline=time.monotonic() + cpp_settings.max_seconds,
        )
        cpp_ver = verify_linux_cpp_artifacts(work_tools, spec=cpp_spec, args=cpp_args, operation_id=cpp_op, result=cpp_res)

        ffmpeg_exe = LinuxExecutable.from_path(Path(shutil.which("ffmpeg") or "/usr/bin/ffmpeg"))
        ffprobe_exe = LinuxExecutable.from_path(Path(shutil.which("ffprobe") or "/usr/bin/ffprobe"))
        vid_env = build_linux_nvenc_env()
        vid_settings = LinuxVideoSettings(
            ffmpeg=ffmpeg_exe,
            ffprobe=ffprobe_exe,
            environment=vid_env,
            job_memory_mib=None,
        )
        vid_spec = TaskSpec(
            {
                "schema": VIDEO_SCHEMA,
                "prompt": "Generate the fixed 90-frame H.264 NVENC test clip.",
                "inputs": [],
                "outputs": [],
                "budget": dict(BUDGET),
                "validation": {"validator": None},
                "video": {"recipe_id": VIDEO_RECIPE_ID, "max_runs": 2},
            }
        )
        vid_args = {"recipe_id": VIDEO_RECIPE_ID}
        vid_op = hashlib.md5(b"t4-live-vid-pass").hexdigest()
        vid_recipe = prepare_linux_video_recipe(
            vid_settings,
            spec=vid_spec,
            args=vid_args,
            operation_id=vid_op,
            root=work_tools,
        )
        vid_res = await run_linux_video_recipe(
            host.controller,
            vid_recipe,
            task_deadline=time.monotonic() + vid_settings.max_seconds,
        )
        verify_linux_video_artifacts(work_tools, spec=vid_spec, args=vid_args, operation_id=vid_op, result=vid_res)
        result["m4_live_tools"] = {
            "cpp_status": cpp_res.get("status"),
            "cpp_verified": cpp_ver,
            "video_status": vid_res.get("status"),
            "video_media": vid_res.get("media"),
        }
        close_res = await host.close()
        result["host_clean_stop"] = close_res

        snap = sync_state_snapshot(local_dir, persist_dir)
        restore_dir = local_dir.parent / "adaptive_restored_t4"
        restored_snap = restore_state_snapshot(persist_dir, restore_dir)
        result["m5_durability"] = {
            "snapshot_generation": snap["generation"],
            "restored_generation": restored_snap["generation"],
            "hermes_adapter_ready": hasattr(HermesSessionAdapter, "open"),
            "store_checked": (restore_dir / "tasks.sqlite3").is_file() or bool(TaskStore(restore_dir / "tasks.sqlite3")),
        }
        return result
    finally:
        if not host.closed:
            await host.close()
        nvml.close()


async def _run_live_l4(args: argparse.Namespace) -> dict[str, Any]:
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Live L4 E2E requires a Linux Colab NVIDIA L4 host (use --dry-run-plan off-host)")
    profile = ColabProfile.load(args.profile) if args.profile else ColabProfile.l4_preset(
        backend_kind=args.backend, local_state_dir=args.local_dir, persist_dir=args.persist_dir
    )
    local_dir = args.local_dir.expanduser().resolve()
    persist_dir = (args.persist_dir or (local_dir.parent / "adaptive_persist_l4")).expanduser().resolve()
    local_dir.mkdir(parents=True, exist_ok=True)
    adapter, gw_cfg = _build_live_adapter_and_gateway(
        profile,
        local_dir,
        tier="l4",
        vram_timeout_s=args.vram_timeout_s,
        ready_timeout_s=540.0,
    )
    policy = ColabContentionPolicy(recovery_s=5.0)
    host_ref: list[ColabHost] = []
    reader = LinuxActivityReader(
        owned_pgids_fn=lambda: host_ref[0].owned_pgids() if host_ref else adapter.owned_pgids(),
        interactive_active_fn=lambda: bool(host_ref and host_ref[0].interactive_requests_active()),
        restoring_active_fn=lambda: bool(host_ref and host_ref[0].adapter_restoring_active()),
    )
    host = ColabHost(
        gw_cfg,
        local_dir=local_dir,
        persist_dir=persist_dir,
        adapter=adapter,
        policy=policy,
        reader=reader,
        restore_requirements=profile.restore_requirements,
        restore_disk_gib=profile.operational_restore_disk_gib,
    )
    host_ref.append(host)
    nvml = LinuxNvmlReader()
    comfy_url = f"http://127.0.0.1:{args.comfy_port}"
    comfy_proc: subprocess.Popen[bytes] | None = None
    comfy_pgid: int | None = None
    grant: Any = None
    result: dict[str, Any] = {
        "schema": "adaptive.colab.l4-v0229-v0474-e2e.v2",
        "evidence_tier": "real_end_to_end",
        "host_boot": observe_linux_boot(),
    }
    try:
        t0 = time.monotonic()
        await asyncio.wait_for(adapter.start(), timeout=540.0)
        await host.start(parked=False, timeout_s=600.0)
        await host.new_task("colab-l4-live-e2e", "Run L4 Autonomous Media handoff and CPU mmproj vision critique")
        owner1 = adapter.owner_id
        gpu = nvml.sample(0)
        mem = read_container_memory()
        result["phase1_iq3_s_live"] = {
            "owner_id": owner1,
            "load_s": round(time.monotonic() - t0, 2),
            "available_ram_gib": round(mem.available_ram_gib, 3),
            "vram_used_mib": gpu.used_mib,
            "vram_free_mib": gpu.free_mib,
        }
        t_park = time.monotonic()
        grant = await host.controller.acquire_tool(COLAB_COMFY_VIDEO_REQUIREMENTS, timeout_s=600.0)
        result["phase2_tier2_parked"] = {
            "park_elapsed_s": round(time.monotonic() - t_park, 2),
            "available_ram_gib": round(read_container_memory().available_ram_gib, 3),
            "vram_free_mib": nvml.sample(0).free_mib,
        }
        comfy_root = args.comfy_root.expanduser().resolve()
        comfy_py = str(args.comfy_python) if args.comfy_python else sys.executable
        comfy_proc = subprocess.Popen(
            [comfy_py, "main.py", "--cache-none", "--listen", "127.0.0.1", "--port", str(args.comfy_port)],
            cwd=str(comfy_root),
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        comfy_pgid = os.getpgid(comfy_proc.pid)
        host.controller.register_active_tool_pgid(grant.token, comfy_pgid)
        comfy_ready = False
        for _ in range(90):
            try:
                with urllib.request.urlopen(f"{comfy_url}/system_stats", timeout=2) as resp:
                    resp.read()
                comfy_ready = True
                break
            except Exception:
                time.sleep(1.0)
        if not comfy_ready:
            raise TimeoutError(f"ComfyUI at {comfy_url} did not become ready within 90 s")
        turbo_wf = build_turbo_q8_workflow(seed=args.image_seed)
        turbo_pid = _comfy_post_prompt(comfy_url, turbo_wf)
        turbo_res = _comfy_wait_prompt(comfy_url, turbo_pid, nvml=nvml, timeout_s=1800.0)
        result["phase3_turbo_q8_0"] = turbo_res
        img_name = turbo_res["outputs"]["10"]["images"][0]["filename"]
        img_src = comfy_root / "output" / img_name
        ref_dst = comfy_root / "input" / img_name
        shutil.copy2(img_src, ref_dst)

        h3_prompt_spec = _apply_video_prompt_extra(
            build_default_h3_prompt_spec(), getattr(args, "video_prompt_extra", None)
        )
        h3_unet_name = getattr(args, "h3_unet", None) or DEFAULT_H3_UNET_SAFETENSORS
        h3_clip_name = getattr(args, "h3_clip", None) or DEFAULT_H3_CLIP_SAFETENSORS
        h3_cfg = float(getattr(args, "h3_cfg", 5.0))
        if args.use_gguf_loader and not (
            h3_unet_name.lower().endswith(".gguf") or h3_clip_name.lower().endswith(".gguf")
        ):
            raise ValueError(
                "--use-gguf-loader requires --h3-unet and/or --h3-clip ending in .gguf "
                f"(got {h3_unet_name!r}, {h3_clip_name!r})"
            )
        use_gguf = bool(
            args.use_gguf_loader
            or h3_unet_name.lower().endswith(".gguf")
            or h3_clip_name.lower().endswith(".gguf")
        )
        result["h3_quant_evaluation"] = {
            "mode": "explicit_gguf_ram_relief_eval" if use_gguf else "locked_int8_baseline",
            "use_gguf_loader": use_gguf,
            "unet_name": h3_unet_name,
            "clip_name": h3_clip_name,
            "cfg": h3_cfg,
            "video_prompt_extra": getattr(args, "video_prompt_extra", None),
        }
        h3_wf = build_minimax_h3_ref2va_workflow(
            ref_image_filename=img_name,
            prompt_spec=h3_prompt_spec,
            seed=args.video_seed,
            cfg=h3_cfg,
            unet_name=h3_unet_name,
            clip_name=h3_clip_name,
            use_gguf_loader=bool(args.use_gguf_loader),
        )
        h3_pid = _comfy_post_prompt(comfy_url, h3_wf)
        h3_res = _comfy_wait_prompt(comfy_url, h3_pid, nvml=nvml, timeout_s=5400.0)
        result["phase4_minimax_20step_141f"] = h3_res
        vid_name = h3_res["outputs"]["13"]["images"][0]["filename"]
        vid_path = comfy_root / "output" / vid_name

        os.killpg(comfy_pgid if comfy_pgid is not None else os.getpgid(comfy_proc.pid), 15)
        comfy_proc.wait(timeout=30)
        if comfy_pgid is not None:
            host.controller.unregister_active_tool_pgid(grant.token, comfy_pgid)
            comfy_pgid = None
        comfy_proc = None
        result["phase5_comfy_stopped"] = {"vram_free_mib": nvml.sample(0).free_mib}

        t_restore = time.monotonic()
        host.controller.complete_tool(grant, owned_processes_exited=True)
        grant = None
        restore_deadline = time.monotonic() + 540.0
        while host.controller.state != "ready":
            if host.controller.fault is not None:
                raise RuntimeError(f"Controller faulted while restoring IQ3_S: {host.controller.fault}")
            if time.monotonic() >= restore_deadline:
                raise TimeoutError(f"Timed out waiting for IQ3_S restore (state={host.controller.state!r})")
            await asyncio.sleep(0.5)
        result["phase6_iq3_s_restored"] = {
            "restore_elapsed_s": round(time.monotonic() - t_restore, 2),
            "new_owner_id": adapter.owner_id,
            "distinct_owner": adapter.owner_id != owner1,
        }

        frames_info = extract_contact_sheet_and_keyframes(vid_path, local_dir / "sampled_frames")
        vis_payload = build_vision_review_payload(
            model=args.model_name,
            image_paths=[img_src, Path(frames_info["contact_sheet"])],
            max_tokens=args.vision_max_tokens,
            backend_kind=profile.backend_kind,
        )
        t_vis = time.monotonic()
        async with ClientSession(timeout=ClientTimeout(total=1200), trust_env=False) as client:
            async with client.post(host.bound_gateway_url + "/chat/completions", json=vis_payload) as resp:
                vbody = await resp.json()
                result["phase7_vision_review"] = {
                    "status": resp.status,
                    "elapsed_s": round(time.monotonic() - t_vis, 2),
                    "max_tokens_requested": args.vision_max_tokens,
                    "content": vbody.get("choices", [{}])[0].get("message", {}).get("content"),
                    "usage": vbody.get("usage"),
                }

        mp4_check = validate_media_output(vid_path)
        audio_eval = None
        if getattr(args, "run_audio_classifier", False):
            _audio_review = _load_audio_review_module()
            audio_eval = _audio_review.evaluate_media_audio_files(
                [vid_path],
                technical_checks_passed=bool(mp4_check["passed"]),
            )
            audio_preflight = _build_audio_preflight_from_eval(
                audio_eval,
                technical_checks_passed=bool(mp4_check["passed"]),
            )
        else:
            audio_preflight = evaluate_audio_review_preflight(
                method=None,
                available=False,
                executed=False,
                technical_checks_passed=bool(mp4_check["passed"]),
            )
        result["step4_verification"] = {
            "reference_image_sha256": _sha256_file(img_src),
            "video_sha256": _sha256_file(vid_path),
            "sampled_frames": frames_info,
            "mp4_validation": mp4_check,
            "audio_review_preflight": audio_preflight,
            "audio_classifier_evaluation": audio_eval,
        }
        result["phase8_clean_close"] = await host.close()
        return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["controller_state_on_error"] = host.controller.state
        result["controller_waiting_reason"] = host.controller.waiting_reason
        result["policy_reason_on_error"] = policy.reason
        if args.output is not None:
            out_p = args.output.expanduser().resolve()
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(result, indent=2), encoding="utf-8")
        raise
    finally:
        comfy_exited = comfy_proc is None or comfy_proc.poll() is not None
        if comfy_proc is not None and not comfy_exited:
            try:
                os.killpg(comfy_pgid if comfy_pgid is not None else os.getpgid(comfy_proc.pid), 15)
                comfy_proc.wait(timeout=15)
                comfy_exited = True
            except Exception:
                comfy_proc.kill()
                comfy_proc.wait(timeout=5)
                comfy_exited = comfy_proc.poll() is not None
        if grant is not None and comfy_pgid is not None and comfy_exited:
            host.controller.unregister_active_tool_pgid(grant.token, comfy_pgid)
        if grant is not None and host.controller.tool is grant:
            try:
                host.controller.complete_tool(grant, owned_processes_exited=comfy_exited)
            except Exception:
                pass
        if not host.closed:
            await host.close()
        nvml.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=("t4", "l4"), required=True)
    parser.add_argument("--backend", choices=("llamacpp", "strata"), default=DEFAULT_BACKEND_KIND)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--local-dir", type=Path, default=Path("/tmp/adaptive_state"))
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--model-name", default=DEFAULT_MODEL_ID)
    parser.add_argument("--vram-timeout-s", type=float, default=30.0)
    parser.add_argument("--t4-max-tokens", type=int, default=REQUIRED_MAX_TOKENS)
    parser.add_argument("--vision-max-tokens", type=int, default=REQUIRED_MAX_TOKENS)
    parser.add_argument("--comfy-root", type=Path, default=Path("/content/ComfyUI"))
    parser.add_argument("--comfy-python", type=Path)
    parser.add_argument("--comfy-port", type=int, default=8188)
    parser.add_argument("--image-seed", type=int, default=777)
    parser.add_argument("--video-seed", type=int, default=303)
    parser.add_argument("--use-gguf-loader", action="store_true")
    parser.add_argument("--h3-unet", default=DEFAULT_H3_UNET_SAFETENSORS)
    parser.add_argument("--h3-clip", default=DEFAULT_H3_CLIP_SAFETENSORS)
    parser.add_argument("--h3-cfg", type=float, default=5.0)
    parser.add_argument("--video-prompt-extra", default=None)
    parser.add_argument("--run-audio-classifier", action="store_true")
    parser.add_argument("--revalidated-ram-floor-gib", type=float, default=48.0)
    parser.add_argument("--dry-run-plan", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.dry_run_plan:
            report = build_dry_run_plan(args)
        elif args.tier == "t4":
            report = asyncio.run(_run_live_t4(args))
        else:
            report = asyncio.run(_run_live_l4(args))
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(rendered.encode("utf-8"))
        print(rendered, end="")
        return 0
    except Exception as exc:
        print(f"live_colab_e2e: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
