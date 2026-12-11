# SPDX-License-Identifier: Apache-2.0
"""Portable offline unit tests for examples/colab standalone runners (zero skips)."""
from __future__ import annotations

import argparse
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples.colab import (
    audio_review,
    autonomous_media_runner,
    contention_workloads,
    live_colab_e2e,
    run_l4_suite,
    run_t4_suite,
    setup_colab,
)
from adaptive_inference.colab.profile import (
    REQUIRED_MAX_CONTEXT,
    REQUIRED_MAX_TOKENS,
    REQUIRED_REASONING_BUDGET_TOKENS,
    REQUIRED_REASONING_EFFORT,
)


def _write_mono_wav(path: Path, samples: list[float], sample_rate: int = 16000) -> None:
    clamped = [max(-32767, min(32767, int(round(s * 32767.0)))) for s in samples]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))


class AudioReviewRunnerTests(unittest.TestCase):
    def test_thresholds_reject_nonfinite_and_out_of_range_values(self) -> None:
        for bad in (float("nan"), float("inf"), -0.1, 1.1, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audio_review.RacingAudioThresholds(min_positive_peak_prob=bad)
        with self.assertRaises(ValueError):
            audio_review.RacingAudioThresholds(window_s=0.0)
        with self.assertRaises(ValueError):
            audio_review.RacingAudioThresholds(window_hop_s=-1.0)

    def test_negative_controls_generator_is_deterministic_and_bounded(self) -> None:
        c1 = audio_review.build_negative_audio_controls(duration_s=0.5, sample_rate=8000)
        c2 = audio_review.build_negative_audio_controls(duration_s=0.5, sample_rate=8000)
        self.assertEqual(
            set(c1),
            {"silence", "sine_1khz", "white_noise", "harmonic_chord_music", "siren_sweep"},
        )
        self.assertEqual(c1["white_noise"], c2["white_noise"])
        self.assertTrue(all(x == 0.0 for x in c1["silence"]))
        for name, wav in c1.items():
            self.assertEqual(len(wav), 4000, msg=name)
            self.assertTrue(all(-1.0 <= x <= 1.0 for x in wav), msg=name)

    def test_score_racing_audio_labels_separates_engine_from_distractors(self) -> None:
        good_probs = {
            "Vehicle": 0.45,
            "Car": 0.42,
            "Car passing by": 0.14,
            "Accelerating, revving, vroom": 0.11,
            "Tire squeal": 0.08,
            "Music": 0.02,
            "Speech": 0.01,
            "Silence": 0.003,
        }
        good_windows = [(0.0, 2.0, good_probs), (1.0, 3.0, good_probs), (2.0, 4.0, good_probs)]
        res = audio_review.score_racing_audio_labels(good_probs, window_probs=good_windows)
        self.assertTrue(res["passed"])
        self.assertEqual(res["reasons"], [])
        self.assertEqual(res["sustained_window_fraction"], 1.0)
        self.assertAlmostEqual(res["groups"]["tire_diagnostic"]["prob"], 0.08)

        # Unwanted music fails even when engine is loud
        with_music = {**good_probs, "Music": 0.55}
        res_music = audio_review.score_racing_audio_labels(with_music, window_probs=good_windows)
        self.assertFalse(res_music["passed"])
        self.assertTrue(any(r.startswith("music_distractor_exceeded") for r in res_music["reasons"]))

        # Unwanted speech fails
        with_speech = {**good_probs, "Speech": 0.40}
        res_speech = audio_review.score_racing_audio_labels(with_speech)
        self.assertFalse(res_speech["passed"])
        self.assertTrue(any(r.startswith("speech_distractor_exceeded") for r in res_speech["reasons"]))

        # Siren fails
        with_siren = {**good_probs, "Police car (siren)": 0.45}
        res_siren = audio_review.score_racing_audio_labels(with_siren)
        self.assertFalse(res_siren["passed"])
        self.assertTrue(any(r.startswith("siren_distractor_exceeded") for r in res_siren["reasons"]))

        # Generic Car without specific racing/engine label fails
        generic_only = {"Vehicle": 0.35, "Car": 0.35, "Engine": 0.02}
        res_gen = audio_review.score_racing_audio_labels(generic_only)
        self.assertFalse(res_gen["passed"])
        self.assertTrue(any(r.startswith("racing_specific_prob_below_floor") for r in res_gen["reasons"]))

        # Unsustained burst fails window fraction check
        quiet = {"Vehicle": 0.01, "Engine": 0.005}
        burst_windows = [(0.0, 2.0, good_probs), (1.0, 3.0, quiet), (2.0, 4.0, quiet), (3.0, 5.0, quiet)]
        res_burst = audio_review.score_racing_audio_labels(good_probs, window_probs=burst_windows)
        self.assertFalse(res_burst["passed"])
        self.assertTrue(any(r.startswith("sustained_window_fraction_below_floor") for r in res_burst["reasons"]))

    def test_evaluate_media_audio_files_and_fail_closed_calibration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "race_clip.wav"
            samples = [0.2 * math.sin(2.0 * math.pi * 185.0 * i / 16000) for i in range(16000 * 3)]
            _write_mono_wav(wav_path, samples, sample_rate=16000)

            def calibrated_scorer(seq, _sr):
                # Distinguish our 3s 185 Hz fixture by length <= 48000 from 5.875s negative controls
                if len(seq) <= 48000:
                    return {
                        "Vehicle": 0.44,
                        "Race car, auto racing": 0.22,
                        "Accelerating, revving, vroom": 0.18,
                        "Music": 0.01,
                        "Speech": 0.01,
                    }
                return {"Silence": 0.60, "Vehicle": 0.01, "Engine": 0.002}

            report = audio_review.evaluate_media_audio_files([wav_path], scorer=calibrated_scorer)
            self.assertEqual(report["schema"], "adaptive.colab.audio-classifier-eval.v1")
            self.assertFalse(report["replaces_human_listening"])
            self.assertTrue(report["vision_cannot_substitute_for_audio"])
            self.assertTrue(report["negative_control_calibration"]["passed"])
            self.assertTrue(report["all_clips_passed"])
            pf = report["clips"][0]["audio_review_preflight"]
            self.assertEqual(pf["semantic_audio_acceptance"], "complete")
            self.assertTrue(pf["semantic_audio_passed"])

            # Wire receipt into autonomous_media_runner Step 4
            receipt_path = Path(tmp) / "audio_eval.json"
            receipt_path.write_text(json.dumps(report), encoding="utf-8")
            step4 = autonomous_media_runner.run_step4_verification(audio_review_json=receipt_path)
            self.assertEqual(step4["audio_review"]["method"], "calibrated_audio_classifier")
            self.assertEqual(step4["audio_review"]["semantic_audio_acceptance"], "complete")
            self.assertTrue(step4["audio_review"]["semantic_audio_passed"])
            self.assertEqual(step4["audio_realism"], "automated_classifier_checked_human_listening_separate")

            # Broken scorer that falsely passes a negative control MUST fail calibration closed!
            broken_scorer = lambda _seq, _sr: {
                "Vehicle": 0.90,
                "Race car, auto racing": 0.80,
                "Music": 0.0,
                "Speech": 0.0,
            }
            broken_report = audio_review.evaluate_media_audio_files([wav_path], scorer=broken_scorer)
            self.assertFalse(broken_report["negative_control_calibration"]["passed"])
            self.assertEqual(len(broken_report["negative_control_calibration"]["false_positives"]), 5)
            self.assertFalse(broken_report["all_clips_passed"])
            bpf = broken_report["clips"][0]["audio_review_preflight"]
            self.assertEqual(bpf["semantic_audio_acceptance"], "incomplete")
            self.assertIsNone(bpf["semantic_audio_passed"])

            # autonomous_media_runner must also keep semantic_audio_acceptance incomplete on uncalibrated receipt
            bad_receipt = Path(tmp) / "bad_audio_eval.json"
            bad_receipt.write_text(json.dumps(broken_report), encoding="utf-8")
            bad_step4 = autonomous_media_runner.run_step4_verification(audio_review_json=bad_receipt)
            self.assertEqual(bad_step4["audio_review"]["semantic_audio_acceptance"], "incomplete")
            self.assertIsNone(bad_step4["audio_review"]["semantic_audio_passed"])

    def test_extract_mono_float_audio_via_injected_ffmpeg_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "fake.mp4"
            mp4.write_bytes(b"mp4")
            pcm = struct.pack("<4h", 0, 16384, -16384, 32767)
            ok_runner = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=pcm, stderr=b"")
            vals = audio_review.extract_mono_float_audio(mp4, subprocess_runner=ok_runner)
            self.assertEqual(len(vals), 4)
            self.assertAlmostEqual(vals[1], 0.5, places=4)

            err_runner = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"decode err")
            with self.assertRaisesRegex(RuntimeError, "ffmpeg audio extraction failed"):
                audio_review.extract_mono_float_audio(mp4, subprocess_runner=err_runner)


class LiveColabE2eAndHelperTests(unittest.TestCase):
    def test_minimax_frame_alignment_and_sampled_frame_indices(self) -> None:
        self.assertEqual(live_colab_e2e.align_minimax_frame_count(141), 141)
        self.assertEqual(live_colab_e2e.align_minimax_frame_count(124), 124)
        self.assertEqual(live_colab_e2e.align_minimax_frame_count(125), 141)
        self.assertEqual(live_colab_e2e.compute_sampled_frame_indices(141, 6), [0, 28, 56, 84, 112, 140])

    def test_turbo_and_minimax_workflows_preserve_baseline_specs(self) -> None:
        turbo = live_colab_e2e.build_turbo_q8_workflow(seed=777)
        self.assertEqual(turbo["1"]["class_type"], "UnetLoaderGGUF")
        self.assertEqual(turbo["7"]["inputs"]["width"], 1024)
        self.assertEqual(turbo["7"]["inputs"]["height"], 576)
        self.assertEqual(turbo["8"]["inputs"]["steps"], 8)
        self.assertEqual(turbo["8"]["inputs"]["cfg"], 1.0)
        self.assertEqual(turbo["8"]["inputs"]["sampler_name"], "euler")

        h3_st = live_colab_e2e.build_minimax_h3_ref2va_workflow(ref_image_filename="ref.png", seed=303)
        self.assertEqual(h3_st["1"]["class_type"], "UNETLoader")
        self.assertEqual(h3_st["2"]["class_type"], "CLIPLoader")
        self.assertEqual(h3_st["6"]["class_type"], "MiniMaxH3SigmaShift")
        self.assertEqual(h3_st["7"]["class_type"], "MiniMaxH3ReferenceToVideo")
        self.assertEqual(h3_st["7"]["inputs"]["width"], 960)
        self.assertEqual(h3_st["7"]["inputs"]["height"], 544)
        self.assertEqual(h3_st["7"]["inputs"]["length"], 141)
        self.assertEqual(h3_st["9"]["inputs"]["steps"], 20)
        self.assertEqual(h3_st["12"]["inputs"]["fps"], 24.0)
        prompt_text = h3_st["7"]["inputs"]["prompt"]
        for field in (
            "subject_definitions:",
            "[reference generation]",
            "retention_analysis:",
            "detailed_description:",
            "overall_soundscape:",
            "non_diegetic_music:",
        ):
            self.assertIn(field, prompt_text)

        h3_gguf = live_colab_e2e.build_minimax_h3_ref2va_workflow(
            ref_image_filename="ref.png", use_gguf_loader=True
        )
        self.assertEqual(h3_gguf["1"]["class_type"], "UnetLoaderGGUF")
        self.assertEqual(h3_gguf["2"]["class_type"], "CLIPLoaderGGUF")

    def test_vision_review_payload_defaults_to_full_budget_and_refuses_tiny_cap(self) -> None:
        from adaptive_inference.adapters import prepare_request

        payload = live_colab_e2e.build_vision_review_payload(
            model="qwen3.8-flash-next-iq3_s",
            image_paths=[Path("ref.png"), Path("sheet.png")],
            embed_bytes=False,
        )
        self.assertEqual(payload["max_tokens"], REQUIRED_MAX_TOKENS)
        self.assertEqual(payload["reasoning_effort"], REQUIRED_REASONING_EFFORT)
        self.assertNotIn("reasoning_budget_tokens", payload)
        self.assertEqual(len(payload["messages"][0]["content"]), 3)
        # Must pass untouched gateway adapters.prepare_request("llamacpp", ...) cleanly
        prepared = prepare_request("llamacpp", payload)
        self.assertEqual(prepared["max_tokens"], REQUIRED_MAX_TOKENS)

        legacy_payload = live_colab_e2e.build_vision_review_payload(
            model="iq3_s",
            image_paths=[Path("ref.png"), Path("sheet.png")],
            embed_bytes=False,
            backend_kind="strata",
        )
        self.assertEqual(legacy_payload["reasoning_budget_tokens"], REQUIRED_REASONING_BUDGET_TOKENS)

        with self.assertRaisesRegex(ValueError, "truncating"):
            live_colab_e2e.build_vision_review_payload(
                model="iq3_s",
                image_paths=[Path("ref.png")],
                max_tokens=640,
                embed_bytes=False,
            )

    def test_dry_run_plan_cli_for_t4_and_l4(self) -> None:
        for tier, expected_role in (
            ("t4", "low_ram_always_on_contention_tools_and_recovery"),
            ("l4", "heavy_autonomous_media_test_20step_141f"),
        ):
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = live_colab_e2e.main(["--tier", tier, "--dry-run-plan"])
            self.assertEqual(rc, 0)
            plan = json.loads(buf.getvalue())
            self.assertEqual(plan["evidence_tier"], "dry_run_plan_only")
            self.assertEqual(plan["backend_kind"], "llamacpp")
            self.assertEqual(plan["partition_role"], expected_role)
            self.assertEqual(plan["iq3_s_baseline"]["max_context"], REQUIRED_MAX_CONTEXT)
            self.assertEqual(plan["iq3_s_baseline"]["max_tokens"], REQUIRED_MAX_TOKENS)
            self.assertFalse(plan["iq3_s_baseline"]["experimental_speed_projection"])

    def test_setup_colab_includes_vision_flag_when_mmproj_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "model"
            pack_dir = root / "pack"
            model_dir.mkdir()
            pack_dir.mkdir()
            (model_dir / "qwen-IQ3_S-00001-of-00002.gguf").write_bytes(b"gguf")
            (model_dir / "mmproj-Qwen3.8-Flash-Next-BF16.gguf").write_bytes(b"mmproj")

            cfg = setup_colab.build_strata_iq3s_config(model_dir=model_dir, pack_dir=pack_dir)
            self.assertIn("--vision", cfg["args"])
            self.assertIn("vision", cfg)
            self.assertIn("--mmap-experts", cfg["args"])
            self.assertIn("--spec", cfg["args"])
            self.assertIn("--kv", cfg["args"])
            self.assertEqual(cfg["tokenizer"], str(pack_dir / "tokenizer"))
            self.assertIn("exe", cfg)
            self.assertIn("lib_dirs", cfg)
            self.assertIn("cwd", cfg)
            self.assertIn("log", cfg)

            # With shard 2, expert-profile.bin, and resident_experts=True
            (model_dir / "qwen-IQ3_S-00002-of-00002.gguf").write_bytes(b"ple")
            strata_dir = root / "strata"
            prof_bin = strata_dir / "control" / "data" / "expert-profile.bin"
            prof_bin.parent.mkdir(parents=True, exist_ok=True)
            prof_bin.write_bytes(b"prof")
            cfg_res = setup_colab.build_strata_iq3s_config(
                model_dir=model_dir,
                pack_dir=pack_dir,
                strata_dir=strata_dir,
                tier="t4",
                resident_experts=True,
                include_vision=False,
            )
            self.assertIn("--ple-gguf", cfg_res["args"])
            self.assertIn("--expert-profile", cfg_res["args"])
            self.assertIn("--resident-experts", cfg_res["args"])
            self.assertNotIn("--mmap-experts", cfg_res["args"])
            self.assertNotIn("--vision", cfg_res["args"])
            self.assertNotIn("vision", cfg_res)

    def test_setup_colab_builds_llamacpp_config_and_preset_for_t4_and_l4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "model"
            llama_dir = root / "llama"
            (llama_dir / "bin").mkdir(parents=True)
            (llama_dir / "bin" / "llama-server").write_bytes(b"bin")
            model_dir.mkdir()
            (model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf").write_bytes(b"s1")
            (model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00002-of-00002.gguf").write_bytes(b"s2")
            (model_dir / "mmproj-Qwen3.8-Flash-Next-BF16.gguf").write_bytes(b"mm")

            t4_spec = setup_colab.build_llamacpp_iq3s_config(
                model_dir=model_dir,
                llamacpp_dir=llama_dir,
                preset_path=root / "t4.ini",
                tier="t4",
            )
            self.assertEqual(t4_spec.load_mode, "mmap")
            self.assertEqual(t4_spec.lazy_mode, "on")
            self.assertEqual(t4_spec.cache_ram_mib, 0)
            self.assertTrue(t4_spec.no_mmproj_offload)
            self.assertIn("mmproj-offload = false", t4_spec.render_preset_ini())

            l4_spec = setup_colab.build_llamacpp_iq3s_config(
                model_dir=model_dir,
                llamacpp_dir=llama_dir,
                preset_path=root / "l4.ini",
                tier="l4",
                tensor_split="1,1",
            )
            self.assertEqual(l4_spec.load_mode, "auto")
            self.assertEqual(l4_spec.lazy_mode, "auto")
            self.assertEqual(l4_spec.tensor_split, "1,1")

    def test_contention_workloads_background_url_and_nvenc_env(self) -> None:
        self.assertEqual(
            contention_workloads._background_gateway_url("http://127.0.0.1:18100/v1"),
            "http://127.0.0.1:18100/background/v1",
        )
        self.assertEqual(
            contention_workloads._background_gateway_url("http://127.0.0.1:18100/v1/proxy/v1/"),
            "http://127.0.0.1:18100/v1/proxy/background/v1",
        )
        with (
            mock.patch.object(contention_workloads.sys, "platform", "linux"),
            mock.patch.object(Path, "is_dir", return_value=True),
        ):
            env = contention_workloads._nvenc_subprocess_env({"LD_LIBRARY_PATH": "/opt/lib"})
            self.assertEqual(env["LD_LIBRARY_PATH"], "/usr/lib64-nvidia:/opt/lib")
            env_dup = contention_workloads._nvenc_subprocess_env({"LD_LIBRARY_PATH": "/opt/lib"})
            self.assertEqual(env_dup["LD_LIBRARY_PATH"], "/usr/lib64-nvidia:/opt/lib")
            env_has = contention_workloads._nvenc_subprocess_env({"LD_LIBRARY_PATH": "/usr/lib64-nvidia"})
            self.assertEqual(env_has["LD_LIBRARY_PATH"], "/usr/lib64-nvidia")

    def test_load_audio_review_receipt_rejects_unmatched_target_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rp = Path(tmp) / "audio_eval.json"
            rp.write_text(
                json.dumps(
                    {
                        "schema": "adaptive.colab.audio-classifier-eval.v1",
                        "model": "MIT/ast-finetuned-audioset-10-10-0.4593",
                        "negative_control_calibration": {"passed": True},
                        "clips": [{"filename": "clip_a.mp4", "sha256": "abc", "classifier_result": {"passed": True}}],
                    }
                ),
                encoding="utf-8",
            )
            ok = autonomous_media_runner.load_audio_review_receipt(rp, target_filename="clip_a.mp4")
            self.assertEqual(ok["verdict"], "pass")
            with self.assertRaisesRegex(ValueError, "missing.mp4"):
                autonomous_media_runner.load_audio_review_receipt(rp, target_filename="missing.mp4")

    def test_run_l4_suite_pass_gate_fails_closed_on_envelope_and_stage_failures(self) -> None:
        healthy = {
            "dry_run": False,
            "stages": {
                "preflight": {"hardware_envelope": {"fits": True}},
                "autonomous_media": {
                    "mode": "full",
                    "step0": {"passed": True},
                    "step2": {"feasible_on_observed_hardware": True},
                    "step3": {"feasible_on_observed_hardware": True},
                    "step4": {
                        "technical_validity": {"passed": True},
                        "audio_review": {"semantic_audio_passed": None},
                    },
                },
                "soak": {"passed": True},
            },
        }
        ok, failures = run_l4_suite.evaluate_l4_suite_report(healthy, platform="linux")
        self.assertTrue(ok)
        self.assertEqual(failures, [])

        # Historical regression: hardware_envelope.fits=False MUST fail closed.
        bad_env = json.loads(json.dumps(healthy))
        bad_env["stages"]["preflight"]["hardware_envelope"]["fits"] = False
        ok2, failures2 = run_l4_suite.evaluate_l4_suite_report(bad_env, platform="linux")
        self.assertFalse(ok2)
        self.assertIn("preflight_hardware_envelope_failed", failures2)

        bad_nvml = json.loads(json.dumps(healthy))
        del bad_nvml["stages"]["preflight"]["hardware_envelope"]
        bad_nvml["stages"]["preflight"]["nvml_error"] = "no GPU"
        ok3, failures3 = run_l4_suite.evaluate_l4_suite_report(bad_nvml, platform="linux")
        self.assertFalse(ok3)
        self.assertTrue(any(f.startswith("preflight_nvml_error:") for f in failures3))

        bad_media = json.loads(json.dumps(healthy))
        bad_media["stages"]["autonomous_media"]["step3"]["feasible_on_observed_hardware"] = False
        bad_media["stages"]["autonomous_media"]["step4"]["audio_review"]["semantic_audio_passed"] = False
        ok4, failures4 = run_l4_suite.evaluate_l4_suite_report(bad_media, platform="linux")
        self.assertFalse(ok4)
        self.assertIn("autonomous_media_step3_infeasible", failures4)
        self.assertIn("autonomous_media_step4_audio_failed", failures4)

        # CLI returns exit code 1 while still persisting the failed JSON report.
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "l4_fail.json"
            failed_report = {**bad_env, "passed": False, "failures": failures2}
            buf = io.StringIO()
            with (
                mock.patch.object(run_l4_suite, "run_l4_suite", return_value=failed_report),
                mock.patch("sys.stdout", buf),
            ):
                rc = run_l4_suite.main(["--dry-run", "--output", str(out_path)])
            self.assertEqual(rc, 1)
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertFalse(written["passed"])
            self.assertIn("preflight_hardware_envelope_failed", written["failures"])

    def test_run_t4_suite_pass_gate_fails_closed_and_exits_nonzero(self) -> None:
        healthy = {
            "dry_run": False,
            "stages": {
                "preflight": {"hardware_envelope": {"fits": True}},
                "media_preflight_step0": {"passed": True},
                "t4_media_refusal": {
                    "fits": False,
                    "waiting_reason": "insufficient_resources",
                    "quant_downgrade_permitted": False,
                },
                "durability_restart": {
                    "snapshot_generation": 1,
                    "restored_generation": 1,
                    "task_prompt_preserved": True,
                    "budget_tightened": True,
                },
                "soak": {"passed": True},
            },
        }
        ok, failures = run_t4_suite.evaluate_t4_suite_report(healthy, platform="linux")
        self.assertTrue(ok)
        self.assertEqual(failures, [])

        bad = json.loads(json.dumps(healthy))
        bad["stages"]["preflight"]["hardware_envelope"]["fits"] = False
        bad["stages"]["t4_media_refusal"]["quant_downgrade_permitted"] = True
        bad["stages"]["soak"]["passed"] = False
        ok2, failures2 = run_t4_suite.evaluate_t4_suite_report(bad, platform="linux")
        self.assertFalse(ok2)
        self.assertIn("preflight_hardware_envelope_failed", failures2)
        self.assertIn("t4_media_refusal_failed", failures2)
        self.assertIn("soak_failed", failures2)

        buf = io.StringIO()
        with (
            mock.patch.object(
                run_t4_suite,
                "run_t4_suite",
                return_value={**bad, "passed": False, "failures": failures2},
            ),
            mock.patch("sys.stdout", buf),
        ):
            rc = run_t4_suite.main(["--dry-run"])
        self.assertEqual(rc, 1)

    def test_live_colab_e2e_dry_run_and_handoff_call_contracts(self) -> None:
        src = (ROOT / "examples/colab/live_colab_e2e.py").read_text(encoding="utf-8")
        self.assertNotIn('reason="autonomous_media_l4"', src)
        self.assertNotIn("await host.controller.complete_tool(", src)
        self.assertIn("host.controller.complete_tool(grant, owned_processes_exited=True)", src)
        self.assertIn("host.controller.register_active_tool_pgid(grant.token, comfy_pgid)", src)
        self.assertIn("prepare_linux_cpp_recipe(", src)
        self.assertIn("prepare_linux_video_recipe(", src)


    def test_live_colab_e2e_registers_durable_demand_and_long_read_timeout(self) -> None:
        source = (ROOT / "examples/colab/live_colab_e2e.py").read_text(encoding="utf-8")
        self.assertIn('await host.new_task("colab-t4-live-e2e"', source)
        self.assertIn('await host.new_task("colab-l4-live-e2e"', source)
        self.assertIn("upstream_read_timeout_s=900.0", source)
        self.assertNotIn("ToolRequirements(ram_gib=32.0", source)


    def test_setup_colab_enables_direct_io_mmap_on_l4_when_model_exceeds_host_ram(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "model"
            llama_dir = root / "llama"
            (llama_dir / "bin").mkdir(parents=True)
            (llama_dir / "bin" / "llama-server").write_bytes(b"bin")
            model_dir.mkdir()
            s1 = model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
            s1.write_bytes(b"s1")
            # Simulate an 84 GiB GGUF exceeding 80% of 52 GiB L4 RAM by setting host_ram_gib tiny
            l4_large = setup_colab.build_llamacpp_iq3s_config(
                model_dir=model_dir,
                llamacpp_dir=llama_dir,
                preset_path=root / "l4_large.ini",
                tier="l4",
                host_ram_gib=0.0,
            )
            self.assertTrue(l4_large.direct_io_moe_cache)
            self.assertEqual(l4_large.load_mode, "mmap")
            self.assertEqual(l4_large.lazy_mode, "on")
            self.assertEqual(l4_large.build_env({}).get("LLAMA_MOE_CACHE_DIRECT_IO"), "1")

            nv_env = dict(
                live_colab_e2e.build_linux_nvenc_env(
                    {
                        "PATH": "/usr/bin:/bin",
                        "HOME": "/root",
                        "LD_LIBRARY_PATH": "/custom/lib",
                        "NVIDIA_DRIVER_CAPABILITIES": "compute,utility,video",
                        "SECRET_TOKEN": "should-not-leak",
                    }
                )
            )
            self.assertEqual(nv_env["PATH"], "/usr/bin:/bin")
            self.assertEqual(nv_env["HOME"], "/root")
            self.assertIn("/custom/lib", nv_env["LD_LIBRARY_PATH"])
            self.assertEqual(nv_env["NVIDIA_DRIVER_CAPABILITIES"], "compute,utility,video")
            self.assertNotIn("SECRET_TOKEN", nv_env)


    def test_live_colab_e2e_gguf_and_audio_classifier_flags(self) -> None:
        parser = live_colab_e2e.build_parser()
        # 1. Default INT8 baseline unchanged
        default_plan = live_colab_e2e.build_dry_run_plan(parser.parse_args(["--tier", "l4", "--dry-run-plan"]))
        self.assertEqual(default_plan["h3_quant_evaluation"]["mode"], "locked_int8_baseline")
        self.assertEqual(default_plan["minimax_h3_workflow"]["1"]["class_type"], "UNETLoader")
        self.assertEqual(default_plan["minimax_h3_workflow"]["2"]["class_type"], "CLIPLoader")
        self.assertFalse(default_plan["run_audio_classifier"])

        # 2. Full GGUF + prompt extra actually serialized into MiniMaxH3ReferenceToVideo prompt
        extra = "Maintain crisp wheel motion blur and consistent helmet/wing geometry."
        args = parser.parse_args(
            [
                "--tier",
                "l4",
                "--dry-run-plan",
                "--h3-unet",
                "minimax_h3_ref2va_pruned-Q8_0.gguf",
                "--h3-clip",
                "qwen3vl_32b_minimax_h3-Q4_K_M.gguf",
                "--h3-cfg",
                "5.5",
                "--video-prompt-extra",
                extra,
                "--run-audio-classifier",
            ]
        )
        plan = live_colab_e2e.build_dry_run_plan(args)
        wf = plan["minimax_h3_workflow"]
        self.assertEqual(plan["h3_quant_evaluation"]["mode"], "explicit_gguf_ram_relief_eval")
        self.assertEqual(wf["1"]["class_type"], "UnetLoaderGGUF")
        self.assertEqual(wf["1"]["inputs"]["unet_name"], "minimax_h3_ref2va_pruned-Q8_0.gguf")
        self.assertEqual(wf["2"]["class_type"], "CLIPLoaderGGUF")
        self.assertEqual(wf["2"]["inputs"]["clip_name"], "qwen3vl_32b_minimax_h3-Q4_K_M.gguf")
        self.assertEqual(wf["9"]["inputs"]["cfg"], 5.5)
        self.assertIn(extra, wf["7"]["inputs"]["prompt"])
        self.assertTrue(plan["run_audio_classifier"])

        # 3. Mixed safetensors UNet + GGUF CLIP selects loaders independently; --use-gguf-loader with safetensors fails closed
        mixed_plan = live_colab_e2e.build_dry_run_plan(
            parser.parse_args(["--tier", "l4", "--dry-run-plan", "--h3-clip", "qwen3vl_32b_minimax_h3-Q4_K_M.gguf"])
        )
        self.assertEqual(mixed_plan["minimax_h3_workflow"]["1"]["class_type"], "UNETLoader")
        self.assertEqual(mixed_plan["minimax_h3_workflow"]["2"]["class_type"], "CLIPLoaderGGUF")
        with self.assertRaises(ValueError):
            live_colab_e2e.build_dry_run_plan(
                parser.parse_args(["--tier", "l4", "--dry-run-plan", "--use-gguf-loader"])
            )
        with self.assertRaises(ValueError):
            live_colab_e2e.build_dry_run_plan(
                parser.parse_args(["--tier", "l4", "--dry-run-plan", "--h3-cfg", "0"])
            )

        # 4. Package-safe audio_review import + calibration-failure fail-closed preflight
        mod = live_colab_e2e._load_audio_review_module()
        self.assertTrue(callable(mod.evaluate_media_audio_files))
        failed_cal_preflight = live_colab_e2e._build_audio_preflight_from_eval(
            {"negative_control_calibration": {"passed": False}, "all_clips_passed": False, "clips": []},
            technical_checks_passed=True,
        )
        self.assertEqual(failed_cal_preflight["semantic_audio_acceptance"], "incomplete")
        self.assertIsNone(failed_cal_preflight["semantic_audio_passed"])
        self.assertFalse(failed_cal_preflight["available"])

    def test_live_colab_e2e_wires_restoring_active_fn_for_t4_and_l4(self) -> None:
        src = (ROOT / "examples" / "colab" / "live_colab_e2e.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            src.count("restoring_active_fn=lambda: bool(host_ref and host_ref[0].adapter_restoring_active())"),
            2,
            "Both _run_live_t4 and _run_live_l4 must wire restoring_active_fn into LinuxActivityReader",
        )


if __name__ == "__main__":
    unittest.main()
