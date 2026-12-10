# Adaptive Inference — Google Colab T4 & L4 Standalone Reference Runners

Standalone, credential-free Linux/Colab CLI and runner scripts for deploying and verifying `adaptive-inference` on Google Colab **Tesla T4** (15 GiB VRAM, ~12.7 GiB RAM) and **NVIDIA L4** (23 GiB VRAM, ~52.2 GiB RAM).

## Architecture Overview

- **Host & Gateway (`adaptive-inference colab start`)**: Headless persistent `ColabHost` serving `/v1` (interactive) and `/background/v1` (agent) over `127.0.0.1:18100`, with an authenticated `0600` bearer-token loopback Control API and `control-state.json`.
- **Strata `v0.2.29` (`IQ3_S`)**: `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`65536` context, `max_tokens=10923`, `reasoning_effort="high"`, `reasoning_budget_tokens=8192`, `experimental_speed_projection=False`, `--ple-io direct` on T4, `--vram-elastic` + `--owner-fd` + HMAC launch attestation; supersedes retained `v0.2.28` provenance).
- **Hermes `v0.23.6` & Tools**: `SessionDB` + `ctx.register_tool` + sequential `advanced-delegation` (`max_concurrent=1`, zero remote fallback), Linux `CMake`+`g++`+`CTest` (`cpp17-stdout.v1`), `FFmpeg` `h264_nvenc`+`ffprobe` (`nvenc-testclip.v1`), and `ComfyUI v0.47.4` (`Turbo Q8_0` + `MiniMax-H3 Ref2VA Q8` on L4; honest capacity refusal without quant downgrade on T4; supersedes retained `v0.47.0` provenance).
- **Durability**: Live SQLite `DELETE`-journal `TaskStore` and Hermes `SessionDB` always run on local POSIX storage (`/tmp/adaptive_state`), with atomic SQLite `backup()` + SHA-256 manifest sync to `--persist-dir` (e.g., Google Drive).

## Setup (Isolated Regular Wheel)

Install the built regular wheel into an isolated `uv` virtualenv (never an editable checkout):

```bash
uv venv /content/ai_venv --python 3.12
uv pip install --python /content/ai_venv/bin/python aiohttp==3.14.5 psutil==7.2.2
uv pip install --python /content/ai_venv/bin/python --no-deps dist/adaptive_inference-0.4.0a1-py3-none-any.whl
python examples/colab/setup_colab.py \
  --tier t4 \
  --profile-out /tmp/adaptive_state/colab-profile.json \
  --local-state-dir /tmp/adaptive_state
```
*(Python `3.11+` is supported; hosted CI verifies `3.11` and `3.12`, and live Colab checks covered `3.12.3`, `3.13.16`, and `3.14.8`. Pass `--python 3.12` when running `test_colab_linux_lineage.py`, whose AST pins target Python `3.11`/`3.12`. Pass `--resident-experts` to `setup_colab.py` on high-RAM hosts, and optional `--startup-timeout` to `adaptive-inference colab start` for cold unparked loads. `_resolve_strata_executable` prefers bundled `strata/control/python/bin/python3` when present so `ai_venv` keeps exact pinned deps.)*

## CLI Control Commands

```bash
adaptive-inference colab verify-profile --profile /tmp/adaptive_state/colab-profile.json
adaptive-inference colab start --profile /tmp/adaptive_state/colab-profile.json --local-dir /tmp/adaptive_state --parked --ready-file /tmp/adaptive_state/ready.json
adaptive-inference colab status --local-dir /tmp/adaptive_state
adaptive-inference colab new-task --local-dir /tmp/adaptive_state --task-id t1 --objective "Build and verify cpp17-stdout" --demand waiting
adaptive-inference colab pause --local-dir /tmp/adaptive_state --task-id t1
adaptive-inference colab resume --local-dir /tmp/adaptive_state --task-id t1
adaptive-inference colab continue --local-dir /tmp/adaptive_state --task-id t1
adaptive-inference colab cancel --local-dir /tmp/adaptive_state --task-id t1
adaptive-inference colab sync-state --local-dir /tmp/adaptive_state --persist-dir /content/drive/MyDrive/adaptive_state
adaptive-inference colab stop --local-dir /tmp/adaptive_state
```

## Standalone Qualification Runners

- `setup_colab.py`: Generates `ColabProfile` + `strata.json` and verifies wheel `RECORD` SHA-256s, Hermes `v0.23.6`, `IQ3_S` pack, `CLOCK_BOOTTIME`, local POSIX vs `--persist-dir`, and NVML hardware envelope.
- `setup_colab.py`: Generates and validates `ColabProfile` plus a complete `Strata v0.2.29` `serve.server` `strata.json` (including `exe`, `tokenizer`, `cwd`, `lib_dirs`, `log`, `--ple-gguf`, `--expert-profile`, `--spec 4`, `--spec-min-p 0.5`, `--kv int8`, `--ple-io direct`, `--mmap-experts` or `--resident-experts`, `--vram-elastic`, and `--vision` when `mmproj` is present).
- `contention_workloads.py`: Runs CPU, RAM, NVENC, and `/v1` vs `/background/v1` contention latency measurements (`start_new_session=True` on POSIX and `LD_LIBRARY_PATH=/usr/lib64-nvidia` on Linux).
- `run_t4_suite.py`: Executes the Gate 2 Colab T4 suite (preflight, contention, `IQ3_S` tools, T4 media refusal without quant downgrade, restart/snapshot recovery, bounded soak).
- `run_l4_suite.py`: Executes the Gate 3 Colab L4 suite plus the Autonomous Media Test.
- `autonomous_media_runner.py`: Implements Steps 0–4 of `docs/adaptive-hermes-media-autonomous-test.md`, including preflight validation against both timestamp-offset and content-delayed-audio faulty fixtures, `evaluate_audio_review_preflight` (and `--audio-review-json` ingestion of verified `audio_review.py` receipts), individual tuning, co-optimized baseline, and adaptive candidate comparison.
- `audio_review.py`: Optional calibrated open-source audio-semantic evaluator pinned to `MIT/ast-finetuned-audioset-10-10-0.4593` (`BSD-3-Clause`, `f826b80d28226b62986cc218e5cec390b1096902`). Runs 5 deterministic synthetic negative controls (`silence`, `sine_1khz`, `white_noise`, `harmonic_chord_music`, `siren_sweep`) before scoring MP4/WAV tracks across full-clip and sliding 2 s windows; explicitly stays separate from human listening realism.
- `live_colab_e2e.py`: Reproducible hardware-partitioned live Colab E2E orchestration (`--tier t4` for low-RAM `--mmap-experts` lifecycle/contention/C++/NVENC/recovery; `--tier l4` for ComfyUI `v0.47.4` `Turbo Q8_0` + 20-step `MiniMax-H3 Ref2VA` 141-frame adaptive handoff, 6-frame contact sheet extraction, and full-budget `max_tokens=10923` `strata-vision` critique; supports `--dry-run-plan` off-host without a GPU).
- `soak_runner.py`: Runs mixed-activity, snapshot sync/restore, and fault-injection soak cycles verifying bounded SQLite/process state.
