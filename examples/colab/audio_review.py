# SPDX-License-Identifier: Apache-2.0
"""Calibrated open-source audio-semantic evaluator for the Autonomous Media Test.

Uses an optional AudioSet multi-label classifier (default pinned model:
`MIT/ast-finetuned-audioset-10-10-0.4593`, BSD-3-Clause, revision
`f826b80d28226b62986cc218e5cec390b1096902`; Gong et al., Interspeech 2021,
https://arxiv.org/abs/2104.01778) to support `calibrated_audio_classifier`
preflight checks in `docs/adaptive-hermes-media-autonomous-test.md`.

Scope boundary:
- Core `adaptive-inference` stays dependency-free; `torch`, `transformers`,
  `safetensors`, and `numpy` are imported lazily only when running real model
  inference (never during unit tests using an injected scorer).
- Before scoring a target MP4/WAV, the evaluator validates itself against five
  deterministic negative controls (digital silence, 1 kHz sine wave, broadband
  white noise, harmonic chord music, and siren sweep) at realistic `-14 dBFS`
  levels. Any false positive fails calibration closed.
- An automated AudioSet classifier evaluates acoustic class probabilities
  within its taxonomy only; it does NOT replace human listening for subtle
  realism or event-level audiovisual synchronization.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Sequence
import wave

from adaptive_inference.colab.linux_recipes import evaluate_audio_review_preflight

DEFAULT_AST_MODEL_ID = "MIT/ast-finetuned-audioset-10-10-0.4593"
DEFAULT_AST_REVISION = "f826b80d28226b62986cc218e5cec390b1096902"
DEFAULT_AST_LICENSE = "BSD-3-Clause"
DEFAULT_SAMPLE_RATE = 16000

RACING_SPECIFIC_LABELS: tuple[str, ...] = (
    "Race car, auto racing",
    "Accelerating, revving, vroom",
    "Engine",
    "Light engine (high frequency)",
    "Medium engine (mid frequency)",
    "Heavy engine (low frequency)",
    "Car passing by",
)

POSITIVE_VEHICLE_LABELS: tuple[str, ...] = (
    *RACING_SPECIFIC_LABELS,
    "Motor vehicle (road)",
    "Car",
    "Vehicle",
)

TIRE_DIAGNOSTIC_LABELS: tuple[str, ...] = (
    "Tire squeal",
    "Skidding",
)

MUSIC_DISTRACTOR_LABELS: tuple[str, ...] = (
    "Music",
    "Background music",
    "Soundtrack music",
    "Musical instrument",
)

SPEECH_DISTRACTOR_LABELS: tuple[str, ...] = (
    "Speech",
    "Male speech, man speaking",
    "Female speech, woman speaking",
    "Child speech, kid speaking",
    "Narration, monologue",
)

SIREN_DISTRACTOR_LABELS: tuple[str, ...] = (
    "Police car (siren)",
    "Fire engine, fire truck (siren)",
    "Ambulance (siren)",
    "Siren",
    "Car alarm",
    "Civil defense siren",
)

SYNTHETIC_SIGNAL_LABELS: tuple[str, ...] = (
    "Silence",
    "Sine wave",
    "White noise",
    "Pink noise",
)


@dataclass(frozen=True)
class RacingAudioThresholds:
    """Predeclared multi-label sigmoid probability thresholds for racing audio."""

    min_positive_peak_prob: float = 0.20
    min_racing_specific_prob: float = 0.10
    max_music_prob: float = 0.25
    max_speech_prob: float = 0.25
    max_siren_prob: float = 0.25
    max_synthetic_prob: float = 0.30
    window_s: float = 2.0
    window_hop_s: float = 1.0
    min_window_positive_prob: float = 0.15
    min_sustained_window_fraction: float = 0.60

    def __post_init__(self) -> None:
        for field_name, value in asdict(self).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"Threshold {field_name} must be finite numeric, got {value!r}")
        for prob_name in (
            "min_positive_peak_prob",
            "min_racing_specific_prob",
            "max_music_prob",
            "max_speech_prob",
            "max_siren_prob",
            "max_synthetic_prob",
            "min_window_positive_prob",
            "min_sustained_window_fraction",
        ):
            v = getattr(self, prob_name)
            if not 0.0 <= v <= 1.0:
                raise ValueError(f"Probability threshold {prob_name} must be in [0, 1], got {v!r}")
        if self.window_s <= 0.0 or self.window_hop_s <= 0.0:
            raise ValueError("window_s and window_hop_s must be positive")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _scale_to_dbfs(samples: list[float], target_dbfs: float = -14.0) -> list[float]:
    if not samples:
        return []
    rms = math.sqrt(sum(x * x for x in samples) / len(samples))
    if rms <= 1e-12:
        return [0.0] * len(samples)
    target_rms = 10.0 ** (target_dbfs / 20.0)
    gain = target_rms / rms
    peak = max(abs(x * gain) for x in samples)
    if peak > 0.98:
        gain *= 0.98 / peak
    return [max(-1.0, min(1.0, x * gain)) for x in samples]


def build_negative_audio_controls(
    *,
    duration_s: float = 5.875,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    target_dbfs: float = -14.0,
) -> dict[str, list[float]]:
    """Generate 5 deterministic faulty negative-control mono float32 waveforms in [-1, 1]."""
    n = max(1, int(round(duration_s * sample_rate)))
    rng = random.Random(20261208)

    silence = [0.0] * n
    sine_1khz = _scale_to_dbfs(
        [math.sin(2.0 * math.pi * 1000.0 * i / sample_rate) for i in range(n)],
        target_dbfs=target_dbfs,
    )
    white_noise = _scale_to_dbfs(
        [rng.uniform(-1.0, 1.0) for _ in range(n)],
        target_dbfs=target_dbfs,
    )

    # C-major -> F-major -> G-major organ chord progression (tests unwanted music rejection)
    chords = (
        (261.63, 329.63, 392.00, 523.25),
        (349.23, 440.00, 523.25, 698.46),
        (392.00, 493.88, 587.33, 783.99),
    )
    chord_raw: list[float] = []
    for i in range(n):
        t = i / sample_rate
        freqs = chords[int((t / max(duration_s, 1e-6)) * len(chords)) % len(chords)]
        env = 0.85 + 0.15 * math.sin(2.0 * math.pi * 2.0 * t)
        val = sum(math.sin(2.0 * math.pi * f * t) + 0.3 * math.sin(4.0 * math.pi * f * t) for f in freqs)
        chord_raw.append(env * val)
    harmonic_chord_music = _scale_to_dbfs(chord_raw, target_dbfs=target_dbfs)

    # Alternating emergency-siren frequency sweep (650 Hz <-> 960 Hz)
    siren_raw: list[float] = []
    phase = 0.0
    for i in range(n):
        t = i / sample_rate
        freq = 805.0 + 155.0 * math.sin(2.0 * math.pi * 1.6 * t)
        phase += 2.0 * math.pi * freq / sample_rate
        siren_raw.append(math.sin(phase) + 0.25 * math.sin(3.0 * phase))
    siren_sweep = _scale_to_dbfs(siren_raw, target_dbfs=target_dbfs)

    return {
        "silence": silence,
        "sine_1khz": sine_1khz,
        "white_noise": white_noise,
        "harmonic_chord_music": harmonic_chord_music,
        "siren_sweep": siren_sweep,
    }


def extract_mono_float_audio(
    media_path: Path | str,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    ffmpeg_path: Path | str = "ffmpeg",
    subprocess_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
) -> list[float]:
    """Read mono float waveform in [-1, 1] from a WAV file directly or via ffmpeg for MP4."""
    path = Path(media_path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio/media file does not exist: {path}")

    if path.suffix.lower() == ".wav" and subprocess_runner is None:
        with wave.open(str(path), "rb") as wf:
            if wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == sample_rate:
                raw = wf.readframes(wf.getnframes())
                count = len(raw) // 2
                ints = struct.unpack(f"<{count}h", raw[: count * 2])
                return [s / 32768.0 for s in ints]

    runner = subprocess_runner or subprocess.run
    proc = runner(
        [
            str(ffmpeg_path),
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg audio extraction failed (rc={proc.returncode}): {err}")
    count = len(proc.stdout) // 2
    if count == 0:
        raise RuntimeError(f"ffmpeg extracted empty audio stream from {path}")
    ints = struct.unpack(f"<{count}h", proc.stdout[: count * 2])
    return [s / 32768.0 for s in ints]


def _group_max(probs: Mapping[str, float], labels: Sequence[str]) -> tuple[str | None, float]:
    best_label: str | None = None
    best_val = 0.0
    for lbl in labels:
        raw = probs.get(lbl, 0.0)
        val = float(raw) if math.isfinite(float(raw)) else 0.0
        if best_label is None or val > best_val:
            best_label = lbl
            best_val = val
    return best_label, round(best_val, 6)


def _top_k_labels(probs: Mapping[str, float], k: int = 8) -> list[dict[str, Any]]:
    ordered = sorted(
        ((str(lbl), float(val)) for lbl, val in probs.items() if math.isfinite(float(val))),
        key=lambda kv: (-kv[1], kv[0]),
    )
    return [{"label": lbl, "prob": round(val, 6)} for lbl, val in ordered[:k]]


def slice_audio_windows(
    samples: Sequence[float],
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    window_s: float = 2.0,
    hop_s: float = 1.0,
) -> list[tuple[float, float, list[float]]]:
    """Slice waveform into overlapping windows `(start_s, end_s, samples)`."""
    total = len(samples)
    if total == 0:
        return []
    win = max(1, int(round(window_s * sample_rate)))
    hop = max(1, int(round(hop_s * sample_rate)))
    if total <= win:
        return [(0.0, round(total / sample_rate, 4), list(samples))]
    slices: list[tuple[float, float, list[float]]] = []
    pos = 0
    while pos + win <= total:
        slices.append((round(pos / sample_rate, 4), round((pos + win) / sample_rate, 4), list(samples[pos : pos + win])))
        pos += hop
    if slices and slices[-1][1] < round((total - hop * 0.25) / sample_rate, 4):
        start = max(0, total - win)
        slices.append((round(start / sample_rate, 4), round(total / sample_rate, 4), list(samples[start:total])))
    return slices


def score_racing_audio_labels(
    full_probs: Mapping[str, float],
    *,
    window_probs: Sequence[tuple[float, float, Mapping[str, float]]] = (),
    thresholds: RacingAudioThresholds | None = None,
) -> dict[str, Any]:
    """Apply predeclared multi-label AudioSet probability gate to racing-car audio."""
    tol = thresholds or RacingAudioThresholds()
    pos_lbl, pos_val = _group_max(full_probs, POSITIVE_VEHICLE_LABELS)
    race_lbl, race_val = _group_max(full_probs, RACING_SPECIFIC_LABELS)
    tire_lbl, tire_val = _group_max(full_probs, TIRE_DIAGNOSTIC_LABELS)
    music_lbl, music_val = _group_max(full_probs, MUSIC_DISTRACTOR_LABELS)
    speech_lbl, speech_val = _group_max(full_probs, SPEECH_DISTRACTOR_LABELS)
    siren_lbl, siren_val = _group_max(full_probs, SIREN_DISTRACTOR_LABELS)
    synth_lbl, synth_val = _group_max(full_probs, SYNTHETIC_SIGNAL_LABELS)

    reasons: list[str] = []
    if pos_val < tol.min_positive_peak_prob:
        reasons.append(f"positive_vehicle_prob_below_floor:{pos_val:.4f}<{tol.min_positive_peak_prob:.4f}")
    if race_val < tol.min_racing_specific_prob:
        reasons.append(f"racing_specific_prob_below_floor:{race_val:.4f}<{tol.min_racing_specific_prob:.4f}")
    if music_val > tol.max_music_prob:
        reasons.append(f"music_distractor_exceeded:{music_lbl}={music_val:.4f}>{tol.max_music_prob:.4f}")
    if speech_val > tol.max_speech_prob:
        reasons.append(f"speech_distractor_exceeded:{speech_lbl}={speech_val:.4f}>{tol.max_speech_prob:.4f}")
    if siren_val > tol.max_siren_prob:
        reasons.append(f"siren_distractor_exceeded:{siren_lbl}={siren_val:.4f}>{tol.max_siren_prob:.4f}")
    if synth_val > tol.max_synthetic_prob:
        reasons.append(f"synthetic_signal_exceeded:{synth_lbl}={synth_val:.4f}>{tol.max_synthetic_prob:.4f}")

    window_summary: list[dict[str, Any]] = []
    sustained_fraction: float | None = None
    if window_probs:
        passing_windows = 0
        for start_s, end_s, wprobs in window_probs:
            w_lbl, w_val = _group_max(wprobs, POSITIVE_VEHICLE_LABELS)
            w_race_lbl, w_race_val = _group_max(wprobs, RACING_SPECIFIC_LABELS)
            w_ok = w_val >= tol.min_window_positive_prob
            if w_ok:
                passing_windows += 1
            window_summary.append(
                {
                    "start_s": start_s,
                    "end_s": end_s,
                    "positive_label": w_lbl,
                    "positive_prob": w_val,
                    "racing_label": w_race_lbl,
                    "racing_prob": w_race_val,
                    "active": w_ok,
                }
            )
        sustained_fraction = round(passing_windows / len(window_probs), 6)
        if sustained_fraction < tol.min_sustained_window_fraction:
            reasons.append(
                f"sustained_window_fraction_below_floor:{sustained_fraction:.4f}<{tol.min_sustained_window_fraction:.4f}"
            )

    return {
        "passed": len(reasons) == 0,
        "reasons": reasons,
        "groups": {
            "positive_vehicle": {"label": pos_lbl, "prob": pos_val},
            "racing_specific": {"label": race_lbl, "prob": race_val},
            "tire_diagnostic": {"label": tire_lbl, "prob": tire_val},
            "music_distractor": {"label": music_lbl, "prob": music_val},
            "speech_distractor": {"label": speech_lbl, "prob": speech_val},
            "siren_distractor": {"label": siren_lbl, "prob": siren_val},
            "synthetic_signal": {"label": synth_lbl, "prob": synth_val},
        },
        "sustained_window_fraction": sustained_fraction,
        "windows": window_summary,
        "top_labels": _top_k_labels(full_probs, k=8),
    }


def make_ast_audioset_scorer(
    *,
    model_id: str = DEFAULT_AST_MODEL_ID,
    revision: str = DEFAULT_AST_REVISION,
) -> tuple[Callable[[Sequence[float], int], dict[str, float]], dict[str, Any]]:
    """Load pinned Hugging Face Audio Spectrogram Transformer (AST) on CPU lazily."""
    try:
        import numpy as np
        import torch
        from transformers import ASTForAudioClassification, AutoFeatureExtractor
    except ImportError as exc:
        raise RuntimeError(
            "Optional AST audio-classifier dependencies missing (install torch, transformers, "
            "safetensors, numpy in an isolated virtual environment)"
        ) from exc

    t0 = time.monotonic()
    extractor = AutoFeatureExtractor.from_pretrained(model_id, revision=revision)
    model = ASTForAudioClassification.from_pretrained(model_id, revision=revision)
    model.eval()
    id2label = {int(k): str(v) for k, v in model.config.id2label.items()}
    load_s = round(time.monotonic() - t0, 3)

    def _score(samples: Sequence[float], sample_rate: int) -> dict[str, float]:
        arr = np.asarray(samples, dtype=np.float32)
        inputs = extractor(arr, sampling_rate=sample_rate, return_tensors="pt")
        with torch.no_grad():
            logits = model(**inputs).logits[0]
            probs = torch.sigmoid(logits).cpu().tolist()
        return {id2label[idx]: float(prob) for idx, prob in enumerate(probs)}

    meta = {
        "model_id": model_id,
        "revision": revision,
        "license": DEFAULT_AST_LICENSE,
        "activation": "sigmoid_multilabel",
        "num_labels": len(id2label),
        "device": "cpu",
        "load_s": load_s,
        "torch_version": torch.__version__,
        "transformers_version": __import__("transformers").__version__,
        "numpy_version": np.__version__,
    }
    return _score, meta


def run_negative_control_calibration(
    scorer: Callable[[Sequence[float], int], Mapping[str, float]],
    *,
    thresholds: RacingAudioThresholds | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    duration_s: float = 5.875,
) -> dict[str, Any]:
    """Verify every synthetic negative control is rejected by the classifier."""
    tol = thresholds or RacingAudioThresholds()
    controls = build_negative_audio_controls(duration_s=duration_s, sample_rate=sample_rate)
    results: dict[str, Any] = {}
    false_positives: list[str] = []
    for name, wav in controls.items():
        probs = scorer(wav, sample_rate)
        scored = score_racing_audio_labels(probs, thresholds=tol)
        rejected = not scored["passed"]
        if not rejected:
            false_positives.append(name)
        results[name] = {
            "expected_rejected": True,
            "rejected": rejected,
            "reasons": scored["reasons"],
            "groups": scored["groups"],
            "top_labels": scored["top_labels"][:5],
        }
    return {
        "passed": len(false_positives) == 0,
        "controls_tested": len(controls),
        "false_positives": false_positives,
        "results": results,
    }


def evaluate_media_audio_files(
    media_paths: Sequence[Path | str],
    *,
    scorer: Callable[[Sequence[float], int], Mapping[str, float]] | None = None,
    model_meta: dict[str, Any] | None = None,
    thresholds: RacingAudioThresholds | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    ffmpeg_path: Path | str = "ffmpeg",
    subprocess_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    technical_checks_passed: bool = True,
    model_id: str = DEFAULT_AST_MODEL_ID,
    revision: str = DEFAULT_AST_REVISION,
) -> dict[str, Any]:
    """Run negative-control calibration and evaluate one or more MP4/WAV files."""
    tol = thresholds or RacingAudioThresholds()
    started = time.monotonic()
    if scorer is None:
        scorer, resolved_meta = make_ast_audioset_scorer(model_id=model_id, revision=revision)
    else:
        resolved_meta = dict(model_meta or {"model_id": "injected_test_scorer", "activation": "sigmoid_multilabel"})

    calibration = run_negative_control_calibration(scorer, thresholds=tol, sample_rate=sample_rate)
    clips: list[dict[str, Any]] = []
    for raw_path in media_paths:
        path = Path(raw_path)
        samples = extract_mono_float_audio(
            path,
            sample_rate=sample_rate,
            ffmpeg_path=ffmpeg_path,
            subprocess_runner=subprocess_runner,
        )
        t_clip = time.monotonic()
        full_probs = scorer(samples, sample_rate)
        win_slices = slice_audio_windows(
            samples,
            sample_rate=sample_rate,
            window_s=tol.window_s,
            hop_s=tol.window_hop_s,
        )
        win_probs = [(s, e, scorer(w, sample_rate)) for s, e, w in win_slices]
        scored = score_racing_audio_labels(full_probs, window_probs=win_probs, thresholds=tol)
        verdict = ("pass" if scored["passed"] else "fail") if calibration["passed"] else None
        preflight = evaluate_audio_review_preflight(
            method="calibrated_audio_classifier",
            available=calibration["passed"],
            executed=calibration["passed"],
            technical_checks_passed=technical_checks_passed,
            listening_verdict=verdict,
        )
        clips.append(
            {
                "filename": path.name,
                "size_bytes": path.stat().st_size,
                "sha256": _sha256_file(path),
                "duration_s": round(len(samples) / sample_rate, 4),
                "sample_rate": sample_rate,
                "inference_elapsed_s": round(time.monotonic() - t_clip, 3),
                "classifier_result": scored,
                "audio_review_preflight": preflight,
            }
        )

    return {
        "schema": "adaptive.colab.audio-classifier-eval.v1",
        "evidence_tier": "calibrated_automated_audio_classifier",
        "replaces_human_listening": False,
        "vision_cannot_substitute_for_audio": True,
        "scope": (
            "Calibrated multi-label AudioSet acoustic classifier validated on 5 synthetic "
            "negative controls; verifies presence of racing/engine acoustics and absence of "
            "music/speech/siren/test-tone distractors. Does not replace human listening for "
            "fine-grained realism or event-level audiovisual sync."
        ),
        "model": resolved_meta,
        "thresholds": asdict(tol),
        "negative_control_calibration": calibration,
        "clips": clips,
        "all_clips_passed": bool(calibration["passed"] and clips and all(c["classifier_result"]["passed"] for c in clips)),
        "elapsed_s": round(time.monotonic() - started, 3),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", nargs="+", type=Path, help="One or more MP4/WAV files to evaluate")
    parser.add_argument("--model-id", default=DEFAULT_AST_MODEL_ID)
    parser.add_argument("--revision", default=DEFAULT_AST_REVISION)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = evaluate_media_audio_files(
            args.media,
            model_id=args.model_id,
            revision=args.revision,
            ffmpeg_path=args.ffmpeg,
        )
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(rendered.encode("utf-8"))
        print(rendered, end="")
        return 0 if report["negative_control_calibration"]["passed"] else 1
    except Exception as exc:
        print(f"audio_review: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
