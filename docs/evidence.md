# Evidence and limits

This ledger separates portable software tests, source reconstruction, actual SDK/host fixtures, real model tasks and historical predecessor results. A pass in one does not establish a pass in another. The older prototype checks below did not execute the new gateway; the new gateway has its own evidence here.

## Linux/Colab `ggml-org/llama.cpp` (`b13171`) verification — 11 December 2026

**Scope & evidence tier:** `evidence_tier="real_end_to_end"`, exercising `LlamaCppLinuxAdapter` (default `backend_kind="llamacpp"`, PRs #45–#47, #49–#53, `main` `10f6a18`) against upstream **`ggml-org/llama.cpp` `b13171` (`88405c1af`, CUDA 12.8 prebuilt)** on the unchanged locked `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`, 2 shards) + CPU `mmproj-Qwen3.8-Flash-Next-BF16.gguf` baseline (`65,536` context, `q8_0` KV, `max_tokens=10923`, `reasoning_effort="high"`, `reasoning-budget=8192` in INI, `experimental_speed_projection=False`). All raw receipts (including retained failed/incomplete runs) are stored locally outside git and all Colab runtimes were deleted immediately upon run completion.

### 1. Dual 16 GB CUDA Linux workstation (121 GiB RAM)
- **Full 6-phase `ColabHost` E2E (`passed: true`, exit 0, PR #46):** Warm start `3.97 s`; Tier-1 elastic VRAM shrink refused fail-closed (`LlamaCppUnsupportedOperationError`); gateway `/v1/chat/completions` text HTTP `200` (`8.18 s`, `~18.3 tok/s`) and 2-image CPU `mmproj` vision HTTP `200` (`5.86 s`, `~20.7 tok/s`, `reasoning_budget_tokens` omitted from HTTP body); `cpp17-stdout.v1` Tier-2 park → CMake/g++/CTest build & SHA-256 verify (`3.36 s`) → auto-restore (`4.00 s`, distinct verified `owner_id`); clean `host.close()` (`0` compute PIDs, `16,144 MiB` free/GPU).
- **M2/M3/M5/M6 priority & 3-cycle real `SIGKILL` fault-injected soak (`passed: true`, exit 0, `fb00583`):**
  - Live `/v1` vs `/background/v1` admission completed in strict priority order (`["interactive", "background"]`, both HTTP `200`, `8.48 s` total).
  - Three consecutive real `SIGKILL` hard crashes of the live `llama-server` router PID auto-recovered across **4 distinct verified `owner_id` lifecycles** (`65.5–65.9 s` per cycle, matching `60 s` `input_hold_s` + `1.5 s` recovery + `~4 s` warm load) with **zero VRAM drift** (`11,283.0 / 10,887.0 MiB` on Cycles 1, 2, and 3), HTTP `200` completions (`6.09 s` each), atomic `TaskStore` snapshot restore preserving `soak-durable-1` + `adaptive_inference.demand.v1`, and clean close (`0` compute PIDs, `16,144.1 MiB` free/GPU).

### 2. Live Google Colab Tesla T4 (`15 GiB` VRAM, `11.53 GiB` free RAM, Ubuntu 24.04 GLIBC 2.39)
- **Low-RAM hybrid lifecycle & contention (`v6`, `2,051.76 s`, `-lm mmap -lzm on -ngl all -cmoe --moe-cache-mib 5120 --cache-ram 0 --fit off` + `LLAMA_MOE_CACHE_DIRECT_IO=1`):**
  - Phase 1 cold load: `348.61 s` using **`2.05 GiB` RAM** (`9.485 GiB` free RAM, `11,812 MiB` VRAM used, zero OOM).
  - Phase 2 fail-closed Tier-1 shrink (`LlamaCppUnsupportedOperationError`).
  - Phase 3 live `/v1/chat/completions` (`max_tokens=10923`, `reasoning_effort="high"`): HTTP `200`, `finish_reason="stop"`, `0.529 tok/s` decode (`425.44 s`).
  - Phase 4 external `h264_nvenc` + CPU contention (`nvenc_contention_ok=true`) → Tier-2 park → hysteresis auto-resume (`321.54 s`, distinct `owner2`, `9.853 GiB` free RAM).
  - Phase 5 tool-handoff Tier-2 park → auto-restore (`257.93 s`, distinct `owner3`).
  - Phase 6 honest T4 Q8 MiniMax-H3 refusal (`video_q8_fits=false`, `waiting_reason="insufficient_resources"`, `quant_downgrade_permitted=false`) + atomic snapshot sync/restore.
  - Phase 7 clean close (`closed=true`, `14,912.69 MiB` free VRAM = 100% baseline, `0` compute PIDs, `11.553 GiB` free RAM).
- **Focused live T4 `ColabHost` tool verification (`fb00583`, `18.41 s`, exit 0):** `nvenc-testclip.v1` using PR #50's sanitized `build_linux_nvenc_env()` (`Lavc60.31.102 h264_nvenc`, `1280×720`, `90` frames, `4.28x`, `verify_linux_video_artifacts()` succeeded) and `cpp17-stdout.v1` (`stdout_sha256: 0ea4bc14bc88256d7b8d916f3b702f0207ae8de6056ed8e4d1d5e4848f531d45`) both `passed: true`.
- **Retained incomplete T4 attempts:** Earlier runs (`v1`–`v5`) exposed and fixed `LinuxActivityReader` interactive `_last_activity_s` poisoning (PR #46), non-streaming read timeout (`900 s`, PR #49), stale `sync_state_snapshot` kwargs, and stripped `LinuxVideoSettings` child environment in `v6` (fixed in PR #50); `v7` dropped mid-HF-download on a transient Colab WebSocket disconnect at `553 s` (runtime deleted).

### 3. Live Google Colab NVIDIA L4 (`22.6 GiB` VRAM, `51.23 GiB` free RAM, Ubuntu 24.04 GLIBC 2.39)
- **Full 8-phase Autonomous Media + Vision Critique (`v4`, `fb00583`, `2,614.93 s`, exit 0, `passed: true`):**
  - Auto-configured `-lm mmap -lzm on` + `direct_io_moe_cache=True` (`LLAMA_MOE_CACHE_DIRECT_IO=1`, `--moe-cache-mib 12288`) via PR #50's `model_bytes >= 80% host_ram_bytes` rule (`84 GiB` GGUF > `41.6 GiB` threshold for `52 GiB` L4 RAM).
  - Phase 1: `IQ3_S` + CPU `mmproj` load `167.56 s` (`49.609 GiB` free RAM, `19,112.9 MiB` VRAM used, `owner_id=llamacpp-657f...`).
  - Phase 2: Tier-2 Router Mode park `5.03 s` (`22,563.1 MiB` free VRAM, `51.228 GiB` free RAM).
  - Phase 3: `ComfyUI v0.47.4` `Qwen-Image-2.1 Turbo Q8_0` `1024×576` (`68.39 s`, min `41.53 GiB` RAM, peak `16,234.9 MiB` VRAM, `sha256: db5633e6...`).
  - Phase 4: `ComfyUI v0.47.4` 20-step `MiniMax-H3 Ref2VA` 141-frame `960×544` `24 fps` `5.875 s` (`1,113.71 s`, min `1.169 GiB` RAM, peak `22,780.9 MiB` VRAM, `sha256: dfd7a6a4...`).
  - Phase 5: Clean ComfyUI stop (`22,563.1 MiB` free VRAM).
  - Phase 6: **One-shot zero-PSI `IQ3_S` auto-restore in `172.26 s`** (`distinct_owner=true`, `owner_id=llamacpp-f8e5...`).
  - Phase 7: Full-budget (`max_tokens=10923`, `reasoning_effort="high"`) 2-image CPU `mmproj` vision critique of the `Turbo Q8_0` still and 6-frame `MiniMax-H3` contact sheet (`[0, 28, 56, 84, 112, 140]`): HTTP `200`, `434.05 s`, `2,261` completion tokens / `1,476` prompt tokens / `3,737` total tokens, delivering an honest defect assessment (livery color preserved; logos, helmet visors, wing geometry, wheel sizing, contact shadows, and bodywork consistency degraded).
  - Step 4 MP4 + technical audio validation: `passed=true`, `errors=[]`, `960×544`, `141` frames, `24.0 fps`, `5.875 s`, audio RMS `-19.19 dBFS` (peak `-4.06 dBFS`), `timestamp_start_delta_s=0.0`, `stream_duration_delta_s=0.0`, `content_av_onset_delta_s=0.0417 s` (`<= 0.35 s`). Semantic audio acceptance remains honestly marked `incomplete` (`vision_cannot_substitute_for_audio=true`, `replaces_human_listening=false`).
  - Phase 8 clean close: `closed=true`, `cleanup_confirmed=true`, `port_free=true`, `model_unloaded=true`, `remaining_pgid_pids=[]`, `remaining_cgroup_pids=[]`, `controller_fault=null`.
- **Retained incomplete L4 attempts (`v1`–`v3`):** `v1` established that `live_colab_e2e.py` needed durable demand registration and `profile.restore_requirements` (fixed in PR #49); `v2` & `v3` both passed Phases 1–5 reproducibly (`157.7 s` load, `5.05 s` park, `64–68 s` Turbo Q8_0, `1,112–1,120 s` MiniMax-H3 141f) and timed out in Phase 6 restore because `-lm auto -lzm auto` without `LLAMA_MOE_CACHE_DIRECT_IO=1` flooded the `52 GiB` cgroup v2 page cache and spiked `memory full avg10 >= 10.0`. Enabling PR #50's auto direct-IO lazy mmap rule resolved Phase 6 restore in one shot (`172.26 s`) in `v4`.

### 4. Dual 16 GB CUDA Linux 4-pillar `docs/always-on-controller.md` acceptance (`installed_agent` + `real_end_to_end`, `main` `3ca3fb7`)
- **Sanitized receipt:** [`provenance/llamacpp-linux/dual16gb_always_on_acceptance_20261211.json`](../provenance/llamacpp-linux/dual16gb_always_on_acceptance_20261211.json) (`passed: true`, exit 0, `ggml-org/llama.cpp b13171`, `NousResearch/hermes-agent v0.23.6` `a6d60eda2aa6d0bf59189a79647ca8e35600a141`).
  - **Pillar 1 (3-way controlled A/B/C foreground responsiveness, `libcuda.so.1` 512 MiB GPU + CPU 30 FPS workload):**
    - *Condition A (clean baseline, no AI):* `work avg=18.84 ms`, `p50=18.79 ms`, `p95=18.88 ms`, `p99=19.49 ms`, `max=21.82 ms`, `0` frame stalls.
    - *Condition B (uncontrolled background `llama-server b13171`):* `work avg=20.51 ms`, `p50=19.81 ms`, `p95=24.48 ms` (**`+29.7%`**), `p99=25.23 ms` (**`+29.5%`**), `max=25.69 ms`.
    - *Condition C (Adaptive Inference `ColabHost` + `LlamaCppLinuxAdapter`):* `parked_during_foreground=true` in **`1.09 s`**; foreground latency returned to clean baseline (`work avg=18.43 ms`, `p50=18.39 ms`, **`p95=18.68 ms`**, **`p99=19.27 ms`**, `max=20.41 ms`, `0` stalls), followed by automatic restoration of a distinct verified `owner2` and HTTP `200` (`COND_C_RESUMED_OK`).
  - **Pillar 2 (Mid-tool foreground interruption):** Launching external CUDA foreground activity mid-`ToolGrant` during `cpp17-stdout.v1` compilation interrupted active `g++` PGID `[574398]` (`receipt_status="interrupted"`, `owned_processes_exited=true`, `has_durable_feedback=true`) and auto-recovered a distinct verified owner once foreground exited.
  - **Pillar 3 (Installed `Hermes v0.23.6` + full `ColabHost` restart + zero-duplicate-effect reconciliation):** `verify_hermes_installation()` (`0.23.6`, `a6d60eda`), `register_colab_tools()` (`3` tools), and `audit_advanced_delegation()` passed; `cpp17-stdout.v1` ran once (`tool_exec_count=1`, `stdout_sha256: 0ea4bc14...`) → atomic snapshot synced → `ColabHost #1` closed and `ColabHost #2` restarted from snapshot → `reconcile_colab_operation()` reconciled directly from `receipt.json` without re-executing the tool (`resolution="completed"`, `retry_permitted=false`, `requires_reconciliation=false`), appended the verified tool message to Hermes SQLite WAL (`hermes_wal_history_len=1`), and post-restart LLM call through `ColabHost #2` returned HTTP `200` (`HERMES_RECONCILED_OK`).
  - **Pillar 4 (Authenticated loopback `/control/*` + stale telemetry fail-closed + teardown):** Unauthenticated `GET /control/status` returned HTTP `401`; Bearer-authenticated `/control/{status,new_task,pause,resume,cancel}` returned `200`/`201`; injected telemetry errors (`injected_telemetry_unavailable`) failed closed (`stale_policy_reason="activity_unavailable"`, admission gate closed) and recovered cleanly on fresh telemetry; final teardown left `0` compute PIDs (`16,144.1 MiB` free/GPU).
- **Upstream `NousResearch/hermes-agent v1.0.2` (`750c82d8`) WAL check (`installed_agent`):** Independently verified `HermesSessionAdapter.open()` (SQLite WAL, `acquire_turn_lease` fencing, `append_tool_message`, read-only history) passes live on both pinned `v0.23.6` and `v1.0.2`.

### 5. Colab L4 MiniMax-H3 mixed-loader RAM-relief experiments (`real_end_to_end`, `PRs #52–#53`, incomplete end-to-end retained honestly)
- **Sanitized summary:** [`provenance/colab-l4/l4_llamacpp_mixed_gguf_clip_ram_relief_20261211.json`](../provenance/colab-l4/l4_llamacpp_mixed_gguf_clip_ram_relief_20261211.json). All Colab runtimes were deleted immediately upon exit (`remaining_assignments: 0`).
- **`v2` (`unsloth/MiniMax-H3-GGUF` incompatibility finding):** Confirmed live that `molbal/ComfyUI-GGUF` (`81f36548bbe8`, `loader.py:178`) rejects `unsloth/MiniMax-H3-GGUF` `qwen3vl_32b_minimax_h3-Q4_K_M.gguf` (`ValueError: This gguf file is incompatible with llama.cpp!`).
- **`v3` (`3ca3fb7`) & `v4` (`e539963`) mixed official INT8 ConvRot UNet (`UNETLoader`) + `nif0/Qwen3-VL-32B-Instruct-MiniMax-H3-GGUF` `L0-49-Q4_K_M.gguf` + `mmproj-BF16.gguf` (`CLIPLoaderGGUF`):**
  - Phases 1–5 passed reproducibly in both runs: Phase 1 cold `IQ3_S` load (`174.82 s` / `169.03 s`, `49.59–49.60 GiB` avail RAM), Phase 2 Tier-2 park (`5.01 s` / `5.08 s`, `22,563.1 MiB` free VRAM), Phase 3 `Turbo Q8_0` (`70.11 s` / `68.10 s`), and **Phase 4 20-step 141-frame `MiniMax-H3` Ref2VA (`1,133.24 s` / `1,116.97 s`)** raising minimum available host RAM from **`1.169 GiB` (full INT8 baseline) to `22.342–22.344 GiB` (`+21.17 GiB` RAM headroom, `19.1×` more free RAM)** with bit-identical official INT8 ConvRot UNet weights.
  - **Retained Phase 6 timeout (incomplete end-to-end):** Both `v3` (`policy_reason="psi_memory_pressure"`, exposing missing `restoring_active_fn` in `live_colab_e2e.py`, fixed in PR #53) and `v4` (`policy_reason="foreground_clear"`, `state="restoring"`) exceeded the `540 s` restore deadline before Phases 7–8 (vision critique + calibrated AudioSet classifier) ran; unlike `l4_llamacpp_live_e2e_v4.json` (`172.26 s` restore using `local_dir` downloads), `v3`/`v4` downloaded into `~/.cache/huggingface/hub` causing `llama-server` router startup to scan 4 cached GGUF repos (logging `tensor name 4 is too long`) alongside heavy overlayfs I/O. Retained as incomplete rather than weakening the `540 s` restore limit; `v1` failed during HF weight pull at `478.8 s` (also retained).

### Multi-Python 3.13+ AST lineage verification (`PR #50`, `fb00583`)
- `tests/colab_linux_lineage.py` normalizes `ast.dump(..., show_empty=True)` on Python `>= 3.13` while leaving pinned `tests/ast_preservation.py` untouched; verified `6/6` `tests/test_colab_linux_lineage.py` passing on both Python `3.12.16` and Python `3.14` plus `14/14` GitHub Actions CI matrix checks across Ubuntu, macOS, and Windows.

## Google Colab T4 and L4 verification — 8 December 2026

The `feat/colab-t4-l4-always-on` Linux/Colab runtime (`src/adaptive_inference/colab/`
and `examples/colab/`) was verified across isolated `component`, `simulated`,
`installed-agent`, and `real-end-to-end` scopes, initially with `Strata v0.2.28`
+ `ComfyUI v0.47.0` and then upgraded (with user approval) and re-verified live
with `Strata v0.2.29` (`3f72fa282604`, `strata-control 0.1.77` commit
`c6957016d3345de2c4e1c8121cbf5f11dc6e0250`, `strata-engine 0.1.73` from `v0.2.29`
`strata-feed.json`) + `ComfyUI v0.47.4` (`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`),
keeping `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`, 65,536 context,
`max_tokens=10923`, `reasoning_effort="high"`, `reasoning_budget_tokens=8192`),
`hermes-agent v0.23.6` (`a6d60eda2aa6d0bf59189a79647ca8e35600a141`),
`ComfyUI-GGUF` (`6ea2651`), and Python `3.14.8`. All 11 prior `v0.2.28` /
`v0.47.0` receipts remain preserved alongside the 5 new `v0.2.29` / `v0.47.4`
receipts.

| Classification | Receipt / module | Scope and observed result |
| --- | --- | --- |
| `component` & `simulated` | [T4 suite (`v0.2.28`)](../provenance/colab-t4/t4_suite_result.json), [T4 suite (`v0.2.29`)](../provenance/colab-t4/t4_v0229_suite_result.json), [T4 soak](../provenance/colab-t4/t4_soak_result.json), [L4 suite (`v0.2.28`)](../provenance/colab-l4/l4_suite_result.json), [L4 suite (`v0.2.29`/`v0.47.4`)](../provenance/colab-l4/l4_v0229_v0474_suite_result.json), [L4 full runner (`v0.2.28`)](../provenance/colab-l4/l4_autonomous_runner_full.json), [L4 full runner (`v0.2.29`/`v0.47.4`)](../provenance/colab-l4/l4_v0229_v0474_autonomous_full.json) | Verified isolated regular wheel (`0.4.0a1`) RECORD hashes, `72/72` Linux non-lineage unit tests (`Ran 72 tests in 9.109s OK`), `CLOCK_BOOTTIME` + `boot_id`, local POSIX `/tmp/adaptive_state` vs FUSE check, T4 media capacity refusal without quant downgrade (`71.0 GiB` historical floor vs `11.5 GiB` available), L4 media preflight (`--revalidated-ram-floor-gib 48.0`, content-delayed-audio rejection fixture), durability restart budget preservation, and 3-cycle fault-injected soak (`0.1726 s`, `20,480 B` bounded SQLite DB on local store with mocked adapter). Note: `l4_suite_result.json` and `l4_v0229_v0474_suite_result.json` record `hardware_envelope.fits=false` (`deficit.disk_gib` ~`10.18–10.25 GiB` post-download vs the `80 GiB` fresh-install floor) while executing the remaining suite stages (`passed: true`). |
| `installed-agent` | [T4 live E2E (`v0.2.28`)](../provenance/colab-t4/t4_live_e2e_result.json), [T4 live E2E (`v0.2.29`)](../provenance/colab-t4/t4_v0229_e2e_result.json), [L4 suite (`v0.2.29`/`v0.47.4`)](../provenance/colab-l4/l4_v0229_v0474_suite_result.json) | Pinned `hermes-agent v0.23.6` (`editable` `/content/hermes-agent` commit `a6d60eda2aa6d0bf59189a79647ca8e35600a141`), `SessionDB` persistence (`t4-hermes-sess-1`, `t4-v0229-sess`, `end_reason="task_completed"`), and sequential `advanced-delegation` (`max_concurrent=1`, `remote_fallback=false`, `http://127.0.0.1:18100/v1`). |
| `real-end-to-end` (Colab T4 `v0.2.28`) | [T4 live E2E](../provenance/colab-t4/t4_live_e2e_result.json) | Live `Strata v0.2.28` (`--mmap-experts --ple-io direct`, `load_s=90.93`, `14,656.19 MiB` VRAM): Tier-1 `POST /v1/vram` shrink (`1,929.81 MiB` free) and restore (`703.81 MiB` free, `vram_timeout_s=30.0`), live `/v1` `IQ3_S` completion (`180.07 s`, `~0.5 tok/s` cold prompt, `T4_OK`, `93` total tokens), M3 `h264_nvenc` (`5.483 s`) + 2-worker CPU contention -> Tier-2 park (`447.31 MiB` used, `14,912.69 MiB` free, PGID/pidfd confirmed exit) -> hysteresis resume (`121.77 s`, distinct owner), M4 `cpp17-stdout.v1` active interruption + retry (`458e1deb...`) + `nvenc-testclip.v1` (`h264`, `1280x720`, `90` frames), and M5 snapshot restore + orphan PID termination (`rc=-15`). |
| `real-end-to-end` (Colab T4 `v0.2.29`) | [T4 `v0.2.29` E2E](../provenance/colab-t4/t4_v0229_e2e_result.json) | Live `Strata v0.2.29` (`strata-control 0.1.77` `c6957016...`, `strata-engine 0.1.73`, `--mmap-experts`, `load_s=90.8`, `7.349 GiB` avail RAM): Tier-1 `shrink_vram(1400)` -> `1,929.8 MiB` & `restore_vram(0)` -> `703.8 MiB`, live `T4_V0229_OK` (`213.87 s`, `0.4 tok/s`, `61.0%` hit), external PGID `h264_nvenc` (`4.139 s`) + CPU (`5.138 s`) Tier-2 park (`14,912.7 MiB` free VRAM, descendant PGID `169381` exited, `port_free=true`), `recovery_s=5.0` hysteresis resume (`118.72 s`, `new_owner_id: strata-b463bb6fa0254add94804a11cac81f49`, `distinct_owner=true`), interrupted+passed `cpp17-stdout` (`23 units`) + live `h264_nvenc` (`90` frames, `LD_LIBRARY_PATH=/usr/lib64-nvidia`, `job_memory_mib=None`), snapshot restore (`snap-01796716820352668462-b0940289b9e0`), and `Hermes v0.23.6 SessionDB` (`t4-v0229-sess`). |
| `real-end-to-end` (Colab L4 `v0.2.28` + `v0.47.0`) | [L4 resident smoke](../provenance/colab-l4/l4_resident_smoke_result.json), [L4 Step 2 baseline](../provenance/colab-l4/l4_media_step2_baseline.json), [L4 Step 3 adaptive](../provenance/colab-l4/l4_media_step3_adaptive.json), [L4 vision review](../provenance/colab-l4/l4_vision_review.json), [L4 124f tuning](../provenance/colab-l4/l4_minimax_124f_result.json), [L4 Turbo 124f](../provenance/colab-l4/l4_turbo_124f_result.json) | Live `Strata v0.2.28` (`--resident-experts --vision`, `load_s=115.06`, `22,392.88 MiB` VRAM, `inf_s=36.58 s`, clean PGID release). Autonomous Media Test compared co-optimized `Turbo Q8_0` (`99.86 s`, `21,848.88 MiB`) + `MiniMax-H3 Ref2VA 8-bit` 141f (`587.69 s`, `1.196 GiB` min free RAM, `22,750.88 MiB` peak VRAM) against adaptive `ColabHost` `acquire_tool` park (`13.58 s` -> `470.88 MiB` VRAM) -> `Turbo Q8_0` (`100.75 s`) -> `MiniMax-H3` 141f 8-step (`602.54 s`, `1.358 GiB` min free RAM, `22,768.88 MiB` peak VRAM) -> `IQ3_S` restore (`232.89 s`, distinct owner). Technical `validate_media_output` passed (`141` frames @ 24fps, `960x544`, `0.0 s` start/duration delta, `0.0417 s` A/V onset delta, `-14.13 / -15.79 dBFS` RMS). |
| `real-end-to-end` (Colab L4 `v0.2.29` + `v0.47.4`) | [L4 `v0.2.29`/`v0.47.4` E2E](../provenance/colab-l4/l4_v0229_v0474_e2e_result.json) | Live `Strata v0.2.29` (`--resident-experts --vision`, `load_s=89.42`, `43.729 GiB` avail RAM, `21,044.875 MiB` VRAM): Tier-1 `2048 MiB` shrink/restore (`2,171.125 / 1,989.125 MiB` free), `acquire_tool(COLAB_COMFY_VIDEO_REQUIREMENTS)` Tier-2 park (`24.24 s`, `51.123 GiB` avail RAM, `22,563.125 MiB` free VRAM), `ComfyUI v0.47.4` `Turbo Q8_0` (`steps=8`, 2-car prompt, `111.31 s`, `34.598 GiB` min RAM) -> **full 20-step `MiniMax-H3 Ref2VA 8-bit` 141-frame MP4** (`1,164.46 s`, `min_available_ram_gib=1.218`, `peak_vram_used_mib=22,750.88`), clean ComfyUI stop -> `complete_tool` auto-restore of `Strata v0.2.29` (`174.8 s`, `distinct_owner=true`), live `IQ3_S + CPU strata-vision` multimodal review (`304.03 s`, `6.4 tok/s`, `90.3%` hit), and `validate_media_output` passed (`960x544`, `141` frames, `24.0` fps, `5.875 s`, `0.0 s` start/duration delta, `0.0417 s` A/V onset delta, `-14.00 dBFS` RMS). |
| `calibrated_automated_audio_classifier` & real-MP4 sync probes | [L4 AST audio eval](../provenance/colab-l4/l4_audio_classifier_eval.json), [L4 real-MP4 sync probe](../provenance/colab-l4/l4_real_mp4_sync_probe.json) | Ran `MIT/ast-finetuned-audioset-10-10-0.4593` (`BSD-3-Clause`, `f826b80d2822`, CPU, `torch 2.15.0+cpu`, `transformers 5.27.0`) with predeclared sigmoid thresholds across 5 deterministic `-14 dBFS` negative controls (**5/5 rejected**, `0` false positives: `positive_vehicle <= 0.0141`) and all 4 saved L4 MP4 bitstreams by SHA-256: `124f` **pass** (`Vehicle 0.3574`, `Accelerating, revving, vroom 0.1752`, sustained `1.0`), `step2_141f` **FAIL retained** (`Car 0.1651 < 0.20`, `Car passing by 0.0982 < 0.10`, sustained `0.60`), `step3_141f` **pass** (`Vehicle 0.4819`, `Accelerating, revving, vroom 0.1004`, sustained `1.0`), and `v0474_20step_141f` **pass** (`Vehicle 0.4523`, `Car 0.4258`, `Car passing by 0.1356`, `Accelerating, revving, vroom 0.1045`, `Race car, auto racing 0.0888`, `Tire squeal 0.0800`, `Music 0.0166`, `Speech 0.0236`, sustained `1.0` across 5/5 2 s windows). Real `ffmpeg`/`ffprobe` `validate_media_output()` on derived H.264/AAC MP4s from `v0474_20step_141f` passed original (`ts_delta=0.0 s`, `onset_delta=0.0417 s`) and rejected both `+0.50 s` timestamp offset (`timestamp_offset_exceeded:0.4680s`) and `+1.50 s` content-delayed audio with matching `0.0 s / 5.875 s` timestamps (`content_av_onset_mismatch:video=0.042s,audio=1.500s,delta=1.458s`). `replaces_human_listening: false`. |
| `real-end-to-end` (Colab T4 Standard `7604e08`) | [T4 Standard `7604e08` daemon E2E](../provenance/colab-t4/t4_std_7604e08_daemon_e2e.json) | `12.67 GiB` RAM, 2 vCPUs, `Tesla T4` (`15,360 MiB`, driver `580.82.07`, CUDA `13.0`), regular wheel `0.4.0a1` RECORD verified. `88/88` `test_colab_*.py` passed on Linux Python `3.12.3` (`68.596 s`); on Python `3.13.16`, `82/82` non-lineage passed and `4/6` `test_colab_linux_lineage.py` failed solely from Python 3.13 `ast.dump()` differences (100% of byte SHA-256 pins matched). Real Linux `/proc/mounts` `..` traversal, symlink-to-FUSE, and missing custom `proc_mounts_path` refused (`NonLocalStorageError`). Parked CLI daemon (`ready_s=0.401`, `0o600` token/state, zero raw token leakage) passed `verify-profile`/`status`/`new-task`/`pause`/`resume`/`cancel`/`sync-state`/`stop`/`sync-state --restore`. Live `Strata v0.2.29` (`IQ3_S --mmap-experts --ple-io direct --vram-elastic --spec 4 --spec-min-p 0.5 --kv int8`, `demand_to_ready_s=101.9`, `owned_pgids=[13285, 13311]`, zero false `external_gpu_contention`) served full-budget `max_tokens=10923` SSE completion (`T4_CLI_7604E08_OK`, HTTP `200`, `stop`, `252.122 s`, `68p / 51c` [`37` reasoning], `0.4 tok/s` decode, `61.8%` GPU hit, `63,032.1 MB` OS reads) and stopped cleanly (`9.947 s`, ports free). Real POSIX `cpp17-stdout.v1` unexpected worker `SIGKILL` (`rc=-9`) pending-effect reconciliation completed with **exact 1 compiler execution** (`16,152 B` binary unchanged, `23 units`, `177.241 s` remaining before `CLOCK_BOOTTIME` deadline). Changed-`boot_id` check refused unclean reopen and tightened clean reopen (`600 s` → `599.75 s` → `479.74 s`, `episode.index=1`). Exposed 6 live CLI/activity/Hermes/snapshot integration bugs fixed in the follow-up commit. |
| `real-end-to-end` (Colab T4 HighMem `7604e08`) | [T4 HighMem `7604e08` Exps A–E](../provenance/colab-t4/t4_highmem_7604e08_e2e.json) | `50.99 GiB` RAM, 8 vCPUs (4 physical cores), `Tesla T4` (`15,360 MiB`), `simulated_mock_adapter=false`, `scripted_llm_replies=false`, `cos_used=false`. **Exp A:** `--resident-experts --vision` fell back inside `strata-engine 0.1.73` to OS page-cache `--mmap-experts` (Colab cgroup path `/../../jupyter-children` rejected by `FileExpertSource`), reaching `1.3 tok/s` cold (`165.196 s`, `55.7%` hit), `2.3 tok/s` warm (`90.921 s`, `62.1%` hit), and **`6.0 tok/s` avg sustained (`15.1×` T4 Std) / `8.9 tok/s` peak (`22.25×` T4 Std)** at `99%` EWMA page-cache hit; active `shrink_vram(3000)` freed `+1,414 MiB` (`3,599 → 2,870` slots, `3,465.81 MiB` free) and restored to `3,599` slots. **Exp B:** Full-budget `max_tokens=10923` untruncated (`finish_reason="stop"`, `1,385p / 3,674c` [`2,257` reasoning + `1,417` final answer], `735.896 s`, `12.4 tok/s` prefill, `6.0 tok/s` decode, `72.2%` GPU hit) critique of `turbo_q8_v0474.png` + 6-frame `contact_sheet_3x2.png` (`1440x544`, frames `[0, 28, 56, 84, 112, 140]`): Presence **PASS**, Identity **PARTIAL/DEGRADED**, Artifacts **FAIL**, Motion **PARTIAL** → **`visual_quality_passed_cleanly=false`**. **Exp C (M3 3-way coexistence, `h264_nvenc` 300f + 2w CPU):** `no_ai_control` `1.2557 s` (`238.93` eff fps) / `9.4299 s` CPU; `uncontrolled_ai` `1.5501 s` (`+23.4%`) / `10.9276 s` (`+15.9%`); `adaptive_controlled` transition `1.1615 s` / `9.2523 s` (parked at `t=3.838 s`, clean `SIGTERM`, `0` `SIGKILL`, `14,912.69 MiB` free VRAM) and steady yielded **`1.2699 s` (`+1.1%`) / `9.5246 s` (`+1.0%`)**; immediate `/background/v1` deferred with HTTP `503` in `1.9 ms` (`dispatched=false`) while `/v1` finished HTTP `200 stop` (`62.696 s`); `5.042 s` recovery dwell (`recovery_s=5.0`) restored a distinct owner (`90.281 s`). **Exp D (live-Strata 2-cycle M6 soak):** zero leaks (`parked_vram_used_delta_mib=0.0`, `resumed_vram_used_delta_mib=0.0`, `resumed_ram_avail_delta_gib=+0.003`, `open_fds` `26 → 24 → 26 → 24 → 26`, `sqlite_bytes=[20480, 20480]`, distinct owners, SHA-256 verified snapshots). **Exp E (unscripted `IQ3_S` compiler handoff):** Call 1 (`194.174 s`, `165p / 158c`) emitted valid JSON `cpp17-stdout.v1` tool call → Tier-2 park (`14,912.69 MiB` free) → CMake/g++/CTest passed (`11.761 s`, `16,152 B` binary, `23 units\n`, `stdout_sha256=0ea4bc14bc88...`) → distinct restore (`84.769 s`) → Call 2 (`246.595 s`, `600p / 321c`) verified stdout and hash prefix accurately. Retained failed Exp C v1/v2 `600 s` timeouts (greedy `temperature=0.0` thinking loops) and Exp E attempt 1 self-interruption (`3eade3d8dd5443b1a82df21e07a5bf0d`). |
| `real_colab_linux_cpu_integration_verification` | [Colab CPU PR #44 fixes verify](../provenance/colab-linux-runtime/colab_cpu_pr44_fixes_live_verify.json) | `VARIANT_CPU / SHAPE_STANDARD` (Python `3.12.3`, SQLite `3.45.1`, kernel `6.6.159+`, built wheel SHA-256 `bb9a33891bce0a70...`, no GPU model load): `103/103` `test_colab_*.py` passed (`56.493 s`); `_resolve_strata_executable` picked bundled `/content/strata/control/python/bin/python3` (`import serve.server, jinja2` `rc=0` with bare `ai_venv`); `setup_colab.build_strata_iq3s_config` emitted all 15 keys and required flags; `is_supervisor_process` matched live `/datalab/web/app.js` and `/datalab/run.sh` while leaving `colab_kernel_launcher` unexcluded; `100` real polls at `0.15 s` (`15.293 s` idle) recorded **`0` false idle resets**, with immediate detection of an external busy CPU subprocess; `adaptive-inference colab sync-state` excluded `control.token`, `control-state.json`, `host.lock`, and `runtime-owner.json` while restoring `tasks.sqlite3`; real `NousResearch/hermes-agent v0.23.6` `persistence_assembly` succeeded in both read-write (`profile_scope` + `open_persistence` + turn lease + `append_tool_message` + `native_history` + release) and read-only (`@contextmanager open_persistence_reader`, write refused) modes with **zero `DeprecationWarning`s**, while deprecated `hermes_state.SessionDB` lacking turn-lease fencing remained refused. |
| `provisioning_unavailable` (Colab L4 GGUF `Q4_K_M`) | [L4 GGUF provisioning attempt](../provenance/colab-l4/l4_gguf_q4km_provisioning_unavailable.json) | `7` attempts to allocate `L4 / SHAPE_STANDARD` under `SUBSCRIPTION_TIER_PRO_PLUS` across `2`, `1`, and `0` active Colab GPUs (`2026-12-08T10:55Z..12:59Z`) returned `FAILED_PRECONDITION: Precondition check failed.` Unexecuted without silently substituting another GPU tier. |

**Preserved negative and incomplete Colab findings (NOT unconditionally passed):**
- *GGUF fallback substitution:* `unsloth/MiniMax-H3-GGUF` could not load in `city96/ComfyUI-GGUF` (`minimax` arch missing), so L4 media used official `Comfy-Org/MiniMax-H3` 8-bit `safetensors` (`minimax_h3_ref2va_pruned_int8_convrot.safetensors` + `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`) and `Comfy-Org/Qwen-Image-2.1` BF16 VAE (`qwen_image_2.1_vae_bf16.safetensors`).
- *L4 RAM headroom below 7 GiB:* Windows' `2 * bundle_bytes + 7 GiB` (`103.3 GiB`) refuses on L4 (`52.96 GiB` RAM, 0 swap); with Strata parked and `--cache-none`, `MiniMax-H3` 141f left `1.196–1.473 GiB` min free RAM (`1.218 GiB` on `v0.47.4` 20-step) and reached `22,750.88–23,006.88 MiB` peak VRAM (`~27–283 MiB` below L4's `23,034 MiB` ceiling).
- *T4 `--mmap-experts` & POSIX recipe limits:* cold prompt throughput was `0.4–0.5 tok/s` (`61.0%` hit on `v0.2.29`); `POST /v1/vram` adjusts in `512 MiB` segments (~200–380 MiB offset cured via 1-shot retry) and `restore_vram(0)` needed `vram_timeout_s=30.0`; `LinuxCompilerRecipe` required `make` pinned + `PATH`, and `h264_nvenc` required `LD_LIBRARY_PATH=/usr/lib64-nvidia` + `job_memory_mib=None`.
- *Step 4 visual realism & semantic audio:* In the earlier `v0.2.28` + `v0.47.0` 8-step run (`l4_media_step3_adaptive.json`), the inline vision call returned HTTP `502` after `195.23 s`, and standalone `IQ3_S + CPU strata-vision` review ([`l4_vision_review.json`](../provenance/colab-l4/l4_vision_review.json), `244.5 s`, status `200`) reported **poor identity preservation** (red car shifted to two blue cars), **high motion-blur/ghosting artifacting**, and **weak motion consistency**. Upgrading to `ComfyUI v0.47.4` with the **full 20-step** `MiniMax-H3` run ([`l4_v0229_v0474_e2e_result.json`](../provenance/colab-l4/l4_v0229_v0474_e2e_result.json), `304.03 s`, `6.4 tok/s`, `90.3%` hit) confirmed both red and blue cars present with generally good front/angled identity and plausible motion, while honestly flagging side-view artifacting and checkered texture drift on frame 140 — so visual realism is NOT marked unconditionally passed. Across all runs, `semantic_audio_acceptance` remains `incomplete` (`vision_cannot_substitute_for_audio=True`).
- *Post-Gate-2 local hardening:* After both Colab runtimes (`r-dff50b4a`, `r-0c2ffa63`) were terminated to save credits, final post-Gate-2 hardening fixes landed locally (`cli.py` Strata control resolution & `adapter.owned_pgids`, `boot_state.py` `..` FUSE normalization, `strata_adapter.py` attestation guard & `asyncio.to_thread` stop, `linux_recipes.py` `NaN` & empty-motion validation, `linux_activity.py` low-CPU warming guard, and `hermes_bridge.py` missing-`RECORD` error wrapping) and are verified by the local Gate 1 CI & Challenger regression test suite.
- *Per-request `max_tokens` caps in raw logs:* While Strata launched with the unchanged server config (`max_context=65536`, `max_tokens=10923`, `reasoning_effort="high"`, `reasoning_budget_tokens=8192`), the initial `v0.2.28`/`v0.2.29` raw smoke logs recorded per-request `max_tokens=256` on the T4 live ping (`thinking capped at 128`) and `max_tokens=640` on the L4 `v0.2.29` vision review (`thinking capped at 320`, truncating mid-sentence). Follow-up runs on `7604e08` removed those caps (`max_tokens=10923` throughout `t4_std_7604e08_daemon_e2e.json` and `t4_highmem_7604e08_e2e.json`); the untruncated `3,674`-token 6-frame review in Exp B (`finish_reason="stop"`) returned `visual_quality_passed_cleanly=false`, highlighting progressive warping/melting and frame-140 wheel/wing detachment (with tiling caveat: `1440x544` = `480x272`/panel via CPU `strata-vision` `max_tokens=512`).
- *PR #43 merge & hosted CI records (`48032469586`, `48041876741`, `48041887553`, `48047069625`):* Original push [CI run 48032469586](https://github.com/midhatn/adaptive-inference/actions/runs/48032469586) (`70f4ae6`) stays preserved and nonpassing in [`hosted-ci-48032469586.json`](../provenance/colab-linux-runtime/hosted-ci-48032469586.json) (`macos-latest` `/proc/mounts` failures + `windows-latest 3.11` 30-minute timeout mid-build). Successor commit `7604e08c60956070f0252871c7180c621d4593af` passed **14/14** hosted CI jobs (`push` [48041876741](https://github.com/midhatn/adaptive-inference/actions/runs/48041876741) and `pull_request` [48041887553](https://github.com/midhatn/adaptive-inference/actions/runs/48041887553)) and merged via [PR #43](https://github.com/midhatn/adaptive-inference/pull/43) into `main` at **`e1ef49786faa5bbae3d4195d8c68be8c8400a8b5`** (tree `3d28ab41d2f25d0550ac57fd48f5a86af12e5555`). Post-merge `main` push [run 48047069625](https://github.com/midhatn/adaptive-inference/actions/runs/48047069625) passed `6/7` on attempt 1 with an intermittent timeout in untouched `portable (windows-latest, 3.12)` job `147410863892` (`tests/test_continuation_host.py:319`, `continuation_timeout_s=30` unchanged, artifact `16162700278`, cleanly stopped with `continuation_cleanup_verified=true`; retained in [`hosted-ci-48047069625-attempt1.json`](../provenance/colab-linux-runtime/hosted-ci-48047069625-attempt1.json)), and passed **`7/7`** on attempt 2 (job `147429081015`, `29m09s`).
- *Caller tool-PGID wiring & post-fix GPU smoke boundary:* In T4 HighMem Exp E attempt 1 (`3eade3d8dd5443b1a82df21e07a5bf0d`), `cmake` (launched with `start_new_session=True`) self-triggered `foreground_activity` interruption until active tool child PGIDs were included in `LinuxActivityReader.owned_pgids_fn` while `controller.tool is not None`. Also, the 6 post-PR #43 runtime integration fixes (`cli.py`, `linux_activity.py`, `hermes_bridge.py`, `boot_state.py`, `setup_colab.py`) were live-verified on a Colab Linux `CPU / SHAPE_STANDARD` runtime (`colab_cpu_pr44_fixes_live_verify.json`) rather than re-running a full 84 GB GPU model load; full GPU execution of the updated CLI startup wrapper remains a separate check alongside the unexecuted L4 GGUF `Q4_K_M` run.
- *Colab upstream engine cgroup fallback & PSI sensitivity:* On Colab T4 HighMem (`50.99 GiB` RAM), `strata-engine 0.1.73`'s `FileExpertSource` rejected `/proc/self/cgroup` (`/../../jupyter-children` leaves the cgroup mount) for pinned `--resident-experts` and fell back to OS page-cache `--mmap-experts`. Heavy cold mmap page-cache reads in swapless containers can also briefly cross default `psi_mem_threshold=10.0`; `ColabHost` drained in-flight requests cleanly (HTTP `200 stop`, zero preemption/loss) before yielding and restoring. Non-streaming gateway calls on slow T4 Standard (`first_chunk_s=130.996` under cold mmap) can exceed default `upstream_read_timeout_s=120 s`; SSE `stream=True` succeeded cleanly.

### Post-PR #44 Runtime Hardening & Engine-Agnostic Gates (`2026-12-11`, `feat/tool-pgid-loopback-and-suite-gates`)

- **Scope (`component_and_unit`, zero transfer of prior live Strata GPU receipts to changed modules):**
  - `src/adaptive_inference/colab/colab_host.py`: Added thread-safe managed tool-PGID registry (`register_active_tool_pgid`, `unregister_active_tool_pgid`, `active_tool_pgids`, `owned_pgids`, auto-clear on confirmed `complete_tool` and `ColabHost.close()`) and fail-closed loopback validation on `ColabHost.control_host` (`127.0.0.1`, `::1`, `localhost`).
  - `src/adaptive_inference/colab/linux_recipes.py`, `src/adaptive_inference/cli.py`, `examples/colab/live_colab_e2e.py`: Wired active tool child PGIDs (`_PosixStageRunner` C++/NVENC stages and ComfyUI `comfy_proc`) into `LinuxActivityReader.owned_pgids_fn` while keeping unregistered external contention (`contention_workloads.py`) unexcluded; separated operational `restore_disk_gib` (`2.0 / 4.0 GiB`) from fresh-install `min_disk_gib` (`40.0 / 80.0 GiB`) in `src/adaptive_inference/colab/profile.py` and `cli.py`; fixed `live_colab_e2e.py` tool-handoff calls (`prepare_linux_cpp_recipe`, `prepare_linux_video_recipe`, synchronous `complete_tool(..., owned_processes_exited=True)`, wait-for-restore, and `finally` host close).
  - `examples/colab/run_l4_suite.py` & `examples/colab/run_t4_suite.py`: Replaced hardcoded `report["passed"] = True` with fail-closed `evaluate_l4_suite_report` / `evaluate_t4_suite_report` gates and non-zero exit code `1` on failure (retaining failed JSON reports verbatim). Historical receipt `provenance/colab-l4/l4_suite_result.json` remains preserved verbatim as originally recorded.
  - Verified locally on Linux Python `3.12.16`: `111/111` `test_colab*.py` OK (including `test_colab_linux_lineage.py` against refreshed LF `provenance/colab-linux-runtime/source-lineage.json` with all 77 predecessor modules untouched), plus `restore_delta.py`, `offline_acceptance.py`, and `check_distribution.py`.

### Software Freshness Audit (`2026-12-08`)

Recorded alongside the tested `v0.2.28`/`v0.47.0` and upgraded `v0.2.29`/`v0.47.4` receipts above without altering tested scope:

| Component / Model | Initial & Upgraded Verified Revisions | Upstream Freshness Observation (`2026-12-08`) |
| --- | --- | --- |
| `Niko1221/Strata` | `v0.2.28` (`engine 0.1.73`), upgraded live to `v0.2.29` (`3f72fa282604`, `strata-control 0.1.77` `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`, `strata-engine 0.1.73` from `v0.2.29` `strata-feed.json`) | `v0.2.29` (`2026-12-08T06:29:11Z`) verified live on T4 & L4. |
| `NousResearch/hermes-agent` | `v0.23.6` (`commit a6d60eda2aa6d0bf59189a79647ca8e35600a141`) | Latest GitHub release (`2026-12-02`); `main HEAD` is `c4d08937bdf2` (`2026-12-08`). |
| `Comfy-Org/ComfyUI` | `v0.47.0`, upgraded live to `v0.47.4` (`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`) | `v0.47.4` (`2026-12-08T06:33:09Z`) verified live on L4. |
| `city96/ComfyUI-GGUF` | `6ea2651e7df6` (`2026-01-12`) | Already at latest upstream revision. |
| `unsloth/Qwen-Image-2.1-Turbo-GGUF` | `bd53e520a644...` (`2026-11-11`) | Already at latest upstream revision. |
| `Comfy-Org/Qwen-Image-2.1` | `aacf31a6d48e...` (`2026-10-29`) | Already at latest upstream revision. |
| `Comfy-Org/MiniMax-H3` | `4b53a3519143...` (`2026-11-15`) | Already at latest upstream revision. |
| `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`) | Verified baseline (`IQ3_S`) | Optional newer candidate `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` (`44ffdcf79f095f919c39039aec829d7591813fe9`, `lastModified 2026-12-07T16:57:45Z`) with `Qwen4-35B-A3B-GSQ-RCO-IQ3_S-00001-of-00002.gguf` (`16.61 GB`) + `mmproj-Qwen4-35B-A3B-BF16.gguf` (`902.8 MB`) was **explicitly rejected by the user** (logged in freshness record only; zero switch/download performed). Verified baseline remains `Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`). |

## Development integration — 9 November 2026

The six reviewed development PRs merged in dependency order. Before each merge,
all fourteen original hosted jobs for its exact head had completed successfully;
the prospective merge tree matched that head. After each merge, the actual
merge tree was checked again and the reviewed head was an ancestor of main.
The following identities preserve the integration record independently of PR
descriptions. Hosted source checks do not extend the installed or physical
qualification recorded in the receipts below.

| PR | Reviewed head | Merge commit |
| --- | --- | --- |
| [#34](https://github.com/midhatn/adaptive-inference/pull/34) | `f94e11b360c15d41b621ee9641301521846774b0` | `3819a8209a66800901654279a01639dd5a305739` |
| [#35](https://github.com/midhatn/adaptive-inference/pull/35) | `1f7f28e1388d4aa39fa6ff7f8ddc2445f88e127d` | `771692fa5abc650679130790a302a03e9c079f24` |
| [#36](https://github.com/midhatn/adaptive-inference/pull/36) | `e62a2915759eb32a42d607b1a0837103bb54e426` | `6753acad46df17b5d35dd9e8a89a176132592fb8` |
| [#37](https://github.com/midhatn/adaptive-inference/pull/37) | `3a07a7776ed41fc811aa92ef2f8ee0b9639d13f9` | `ba6bf2cc665d6851c528791920e591fe4b29d86c` |
| [#38](https://github.com/midhatn/adaptive-inference/pull/38) | `9242434991f2c2c21461061d61d898649299b847` | `4796c680920a4af3ee0ed7cef8b0b153d66852ba` |
| [#39](https://github.com/midhatn/adaptive-inference/pull/39) | `08053a00d92c065b88bda3ce14f80a7cfe078f0f` | `f362ed0ed8c0f9f6552bd71c9c3ba9e8a847aa3a` |

The final merge tree is `7d17387075e4ac11be05384c5c1b109eaa76f149`, identical to
the reviewed #39 head. This is development integration, not a new release or
installation. The existing `0.4.0a1` tag and assets remain unchanged. Successful
physical computer-reboot continuation remains unqualified: the recorded expired
attempt stays failed. The automatic recovery result still requires an exact
completed tool result in the surviving host, and its separate shutdown observer
remains failed pending diagnosis. See the [Unreleased notes](../CHANGELOG.md#unreleased--development-after-040a1)
and [current plan](../PLAN.md) for the applicable capabilities and next work.

### Follow-up Windows CI fixture correction

The original post-merge [PR38 main run](https://github.com/midhatn/adaptive-inference/actions/runs/42554614440)
failed on Windows/Python 3.12 when an ordinary continuation test used an expired
observation. The production one-second freshness check correctly refused it.
The original [documentation push](https://github.com/midhatn/adaptive-inference/actions/runs/42555520520)
then failed on Windows/Python 3.11 because a three-second test-only join guard
expired while retained control work was pending. Both original runs stay failed.

The [correction record](../provenance/ci-fixtures/2026-11-09/record.json) retains
exact predecessor test files, failure identities and local validation. The first
fixture now reuses the existing logical observation-clock pattern. The second
uses the existing project/CPython 30-second whole-fixture guard while preserving
shielded ownership and final-intent assertions. Twelve selected tests passed:
both affected paths, six defining-module callers and five negative expiry checks.
The two callers that borrow the helper from another class were not included.
Three owned inert children joined with their expected exits, without cleanup
kills. Runtime files, production freshness, real execution clocks and task/tool
allowances are unchanged. These source tests do not qualify installed agents,
hardware, physical responsiveness or reboot recovery. Successor hosted CI is a
separate gate; a local pass does not relabel an original failed run.

Both original workflows at `a83844b` then failed an unchanged historical source
assertion: the historical reader still selected the corrected live fixture.
The follow-up reuses the existing source-lineage chain to select only the exact
retained predecessor of either declared fixture. Unknown source bytes continue
to face the original assertions. Three new archive/identity regression tests
and the originally failing compiler assertion passed. A broader local sweep
logged 118 passes out of 145 planned tests before its original 600-second
outer guard expired; the retained child was terminated and joined, leaving
27 tests incomplete. This is **not a passing full-suite result**. Its partial
log and failed supervisor outcome remain recorded; required fresh hosted CI
must pass on the corrected successor before merge.

The next original hosted pair at `411a3e0` exposed that missing alias coverage:
`ExpiryRuntimeTests` borrows the helper without inheriting its defining class,
so the new instance-setting lookup raised `AttributeError`. Move the unchanged
30-second guard to module scope. Twelve targeted successor checks passed:
all six direct and both aliased calling tests, three source-archive regressions,
and the original compiler source assertion. The retained test child joined
normally, with no timeout or source change during the check. Production behavior
and prior failed outcomes are unchanged; the new head still requires full CI.

The corrected successor `142a838de9cd8f41a1f027c13578301f11077bb7`
subsequently passed both original hosted workflows: all 14 jobs, 12 full-core
checks, 12 distribution checks and both offline/source-delta checks passed.
[PR #40](https://github.com/midhatn/adaptive-inference/pull/40) merged through
the protected branch at `d33c979e1047f9c125ab94788fcbb2b3d8ef6c12`, with
exactly the reviewed tree `c18247124cadbf9b3503467a37a569c9370daa6d`.
The correction record retains the successful run/job identities and independent
terminal-audit hashes alongside every earlier failure. This is source/package
validation, with no new installed, model or physical qualification.

## Installed active-tool interruption and observer correction — 9 November 2026

The [installed SDK/compiler record](../provenance/compiler/installed-active-tool-interruption-2026-11-09.json)
captures one worker, three provider requests and two distinct compiler effects.
The first completed configure/build and entered an actual CTest test before
foreground activity was injected. A retained live CTest handle, exact Job
membership and flushed stderr marker establish that the test was running.
The controller interrupted its grant, joined the children and retained an empty
Job plus durable interrupted feedback. No provider request proceeded during the
foreground hold. After it cleared, a distinct compiler operation passed CTest
and produced exactly `23 units`; the original task/session/deadline completed.

Independent inspection of fresh closed database copies, native SDK messages,
admission/wire records and raw compiler artifacts passed **61 checks**. All
114 original case files remained byte-identical. All 25 budget-bearing
checkpoints retained the original allowance; the worker and tool host closed
normally. Provider replies, foreground/resource observations and inference-owner
actions were scripted. This does not qualify actual IQ3_S active-tool recovery,
physical foreground resource handoff, active-tool worker loss, host loss, reboot,
full media quality or a performance improvement.

The separate [observer correction record](../provenance/video-coexistence/observer-shutdown/record.json)
retains its predecessor sources and owned-loopback diagnosis. After observing a
known instance and terminal marker, the GET timeout can reach five seconds,
clamped to the remaining outer allowance; ordinary polling stays at two seconds.
Actual connection refusal remains required, and timeout/reset responses remain
failures. Ten component tests passed, followed by two affected-test checks after
making a test clock deterministic; these are not twelve distinct tests or a new
full-suite run. This is source/component evidence pending fresh physical use.
Earlier physical observer failures remain unchanged.

## Agent-requested GPU video and foreground handoff

The [second physical video task](../provenance/video-tool/physical-foreground-video-2026-11-02.json)
passed **47 primary checks**, **34 independent functional checks** and a separate
**17-check foreground review**. These overlapping checks are not summed. The
actual IQ3_S model made two requests and one NVENC video operation. An Explorer
F5 and immediate refresh fell entirely between observations of the first active
request. Admission closed for foreground draining, then stayed closed through
parking; 87 matching activity samples covered the hold. The first native owner
confirmed 8/8 process exits. After return to the controller, one resource grant
covered encode, probe and decode. Three video children joined normally, and the
owned job was empty. A distinct model owner served request 2, consumed the saved
video result and confirmed 7/7 exits. One ordinary Stop closed the app normally.

The clip is silent H.264, 1280×720, 90 frames and 1,051,294 bytes, with full decode
and artifact/probe hashes checked. The original 900-second task allowance and
90-second recipe limit, including admission wait, stayed fixed. All 77 runtime
modules matched source and both installed interpreters. Original evidence and
copied base databases remained unchanged by review.

The [first physical task](../provenance/video-tool/physical-video-evidence-2026-11-02.json)
completed the real video workflow but had no foreground action. Its primary
audit failed that requirement after 37 passing checks; a separate 35-check
review qualified only the useful workflow. That review's earlier incorrect
reopen-budget assumption and correction remain recorded. The fresh second task
changed observation timing only; it used the same runtime, model, quality,
budgets and strict foreground predicate. Neither consumed task was replayed.

Both independent observers exited 1 after shutdown connection errors. Their
closure acceptance remains failed, separately from verified app/native cleanup.
This bounded foreground episode does not establish sustained responsiveness,
isolate tool demand from foreground release causation, or qualify interruption,
worker recovery, H3/audio quality, reboot continuation or complete M4.

Earlier separate gates also passed: [local validation](../provenance/video-tool/local-validation-2026-11-02.json)
contains 1,541 core tests, 16 workflow commands, package verification, fresh
installation and public setup. The initial core supervisor timeout is retained;
only the test supervisor's limit changed for the complete run, not task limits.
[Installed SDK evidence](../provenance/video-tool/installed-sdk-evidence-2026-11-02.json)
uses two scripted provider replies and actual video execution, with an independent
34-check review. Its resource observations were scripted and its headless harness
does not claim GUI Stop. Final publication packaging and exact-head hosted CI
are recorded separately from these installed and physical results.

## Safe installed-worker restart after video

The [2 November installed restart record](../provenance/video-tool/installed-worker-restart-2026-11-02.json)
passed an independent **58-check review**, with 63 original/copied case files
unchanged. An actual installed Hermes worker requested one NVENC operation,
saved its checked receipt and native feedback, then stopped cooperatively with
the expected exit code 4. After the old worker joined and its binding retired,
a replacement worker acquired a fresh owner, consumed the saved feedback and
completed with exit code 0. It did not execute the video operation again.

The task, native session, original prompt and deadline stayed the same. Two
provider requests were counted cumulatively, one per worker; reopening consumed
remaining time instead of granting another 900 seconds. The one successful
artifact and saved native prefix remained unchanged. All three video children
joined with exit code 0, without forced cleanup. All 77 runtime modules matched
the installed source. Root closure and independent review are separate records.

The installed SDK, worker processes, HTTP dispatch and video encode/probe/decode
were real. Provider replies, resource observations and the native inference
adapter were scripted. This demonstrates a safe same-host worker restart after
completed useful work. It does not establish abrupt-crash recovery, interruption
of an active video operation, actual-model restart, application restart, Windows
reboot continuation, H3/audio quality or a performance improvement.

## Completed-recipe feedback recovery component

The explicit reconciliation command now restores missing native feedback for an
already completed compiler/video operation. It reuses the original completed
operation and artifact proof, acquires the native turn lease, appends only the
exact missing result and then saves a ready checkpoint. Pending effects remain
refused. A repeated repair does not repeat the tool or reset the task allowance.

Ten focused tests cover both recipe families, recovery after native append but
before checkpoint, conflicting results, changed artifacts, live ownership and
preserved file reconciliation. Forty-nine related tests and 18 source-preservation
tests passed. Independent source review accepted the two runtime changes and
confirmed that the existing origin verifier remained unchanged. The complete
local suite then passed **1,557 tests with no failures or skips** in 610.954 seconds.
Its actual child exited zero, only the main thread remained, and all 227 recorded
runtime/test source files stayed unchanged. Full-suite receipt SHA-256:
`407607d50894074ffed57807f6380cc15f85ffa1a8a65efc1016d535fb423377`.

The native-history fixtures are SQLite-backed, but their lease/append methods
are simulated and their compiler/video outputs are inert. This is component
evidence, not an installed SDK, abrupt-process-loss or real-model result. The
[source-preservation record](../provenance/recipe-reconciliation/source-lineage.json)
keeps historical qualification tied to its original sources. The
[local validation record](../provenance/recipe-reconciliation/local-validation-2026-11-02.json)
also retains the 16 remaining workflow commands, complete package verification,
fresh 77-module host/worker installation and ordinary video-profile setup.

### Installed worker loss after completed video

The [fresh installed SDK trial](../provenance/recipe-reconciliation/installed-worker-loss-2026-11-02.json)
passed the explicit repair and continuation gate. A private fault exited the
first actual worker immediately after its video operation was durably completed,
before Hermes saved the tool result to its conversation. The supervisor joined
that worker, retired its old binding and called ordinary reconciliation. The
installed Hermes lease mechanism reclaimed the dead worker's ownership; the
repair appended exactly one verified result without another tool or provider call.
A fresh worker then consumed that result and completed the original task.

The same task, session and original 900-second allowance were preserved; there
was no budget reset or fabricated Pause/Resume. The run made two scripted provider
requests in total and one actual NVENC operation. Encode, probe and decode
children exited normally. Independent closed review passed **99 checks**, with
**74 original case files unchanged**, and verified all 77 runtime modules across
the package, checkout and both installed interpreters. The task moved from
`awaiting_native_flush` to `ready` to `accepted`.

The first attempt remains failed: it stopped after successful reconciliation,
before starting its replacement worker, because a private raw-SQL transcript
projection omitted the tool-call identity that the pinned SDK derives. A separate
read-only diagnostic on copied snapshots confirmed the exact mismatch. The
successor checker reuses the existing SDK reader and retains the raw database
integrity/scope checks and all acceptance comparisons. It changed no runtime
source or task limit. The first attempt was not replayed or relabeled as passing.

Provider replies and resource observations were scripted. Video execution,
installed SDK dispatch, process loss, lease recovery, explicit repair and worker
replacement were real. This gate does not qualify automatic controller recovery,
active-tool interruption, actual-IQ3_S restart, application restart or reboot.

## Pending-operation terminal-receipt recovery

`CompilerHost.terminal_receipt(operation_id)` and explicit reconciliation now
recover an earlier worker-loss boundary: the tool host has finished and joined
its tool processes, but the worker disappeared before recording completion in
the task journal. The reconciler verifies the exported terminal receipt against
the original pending operation, authorized native call, deadline and actual
artifact, repairs both the effect journal (`operation_reconciled` with resolution
`completed`) and missing native feedback once under the existing Hermes turn
lease, and saves a ready checkpoint. The saved-evidence reader accepts only
exact `operation_reconciled` completion alongside ordinary `operation_completed`.

Component validation passed 104 distinct tests (48 focused and 56 related,
including 15 new tests), independent source review (389 programmatic checks
plus 10 manual checks), and 24 source-preservation tests. Two initial test
expectation errors were corrected in tests only and remain preserved. The
complete local suite then passed **1,578 tests with no failures or skips** in
709.750 seconds, with all 230 recorded runtime/test source files unchanged
(child receipt SHA-256:
`a1fac00bc5af011378eb3fe8e3fd2690dcebabbda0020ca69cc36040356fa5b0`). The
[source-preservation record](../provenance/pending-tool-recovery/source-lineage.json)
binds the four changed runtime modules to the published `93eba3c` baseline, and
the [local validation record](../provenance/pending-tool-recovery/local-validation-2026-11-02.json)
retains the 16 remaining workflow commands, 1,403-file/77-module package
verification and fresh 7-step isolated installation.

### Installed worker loss before journal completion

The [fresh installed SDK trial](../provenance/pending-tool-recovery/installed-worker-loss-2026-11-02.json)
passed the pending-effect repair and replacement gate. A private fault exited
the first actual worker with exit code 86 after the host returned its verified
video result, before the worker recorded completion in the task journal or
flushed native feedback. After the original worker joined, the supervisor
exported `CompilerHost.terminal_receipt(operation_id)` before stopping the
mailbox runtime or retiring the old binding, then ran `run_recovery reconcile`.
Reconciliation reclaimed the dead worker's Hermes lease, appended the single
missing native tool result, recorded `operation_reconciled` (`completed`) and
transitioned the task from `tool_running` to `ready`. A replacement worker
then consumed the repaired conversation and completed the original task (`accepted`).

The same task, session and original 900-second deadline were preserved across
two cumulative scripted provider requests and one real NVENC operation; all
three video children joined with exit code 0 and empty final job accounting.
Independent closed review passed **99 checks**, with **74 original case files
unchanged**, and verified all 77 runtime modules across the checkout, package
and both installed interpreters using read-only derived database copies.
Provider replies and resource observations were scripted; this gate does not
establish automatic desktop recovery, active-tool interruption, actual-IQ3_S
recovery or computer reboot continuation.

## Automatic desktop recovery of a pending tool operation

`DesktopComposition` now detects the pending-effect worker-loss boundary itself
and runs the verified export, reconcile and replacement sequence described in the
[video recipe](video-tool-recipe.md#automatic-desktop-recovery). Only three runtime
modules changed from the published pending-effect increment (`composition.py`,
`desktop_controls.py`, `task_handover.py`); the
[source-preservation record](../provenance/automatic-tool-recovery/source-lineage.json)
binds them and three modified test modules to `9242434`.

The first complete local suite run found **2 errors in 1,595 tests**: two existing
launch tests used a bare `object()` as the tool host, and the new binding-reuse
guard calls `compiler_host.lifecycle()`. Production hosts always provide it. The
test doubles were corrected to report a bound host, tests only; that failed run is
retained. The complete suite then passed **1,595 tests with no failures, errors or
skips** in 867.39 seconds, and all 16 remaining workflow commands passed, including
90 provenance tests ([local validation record](../provenance/automatic-tool-recovery/local-validation-2026-11-08.json)).

### Installed SDK automatic recovery

The [installed SDK trial](../provenance/automatic-tool-recovery/installed-worker-loss-2026-11-08.json)
ran the installed composition with the real Hermes SDK and one real NVENC
operation. The first worker exited with code 86 after the host finished the video
and before the task journal recorded it. With no operator action, the composition
ran `reconcile` (exit 0, no provider call) and `worker-2` (exit 0), which resumed
the same task under the same deadline with a fresh owner and completed it after two
cumulative provider requests. Independent closed review passed **21 checks** with
**48 original case files unchanged**. Provider replies and resource observations
were scripted.

### Physical IQ3_S foreground recovery

The [physical trial](../provenance/automatic-tool-recovery/physical-foreground-recovery-2026-11-08.json)
repeated this with real IQ3_S inference on the default desktop and unchanged quality
settings. An Explorer `This PC` refresh (F5) during the first request drained and
parked inference. After return, the host ran the fixed NVENC clip, the first worker
exited with code 86, and the desktop host reconciled and launched `worker-2`
automatically. A second native owner served the second request, which consumed
the reconciled video feedback; the task was accepted and stopped normally. The
independent closed audit passed **49 checks** with all original files unchanged
(166 foreground samples, one action, one video operation, empty job accounting).

Two earlier attempts are retained as failures. In the first, the F5 came 1.9 s into
the request, so the 60 s input-idle window expired 2 s before `parked` and the driver
timed out. In the second, cold parking correctly refused to start because the engine
active pointer still named the owner terminated by that timeout. The independent
observer again failed at shutdown (`three_connection_errors_after_response`); that
diagnosis remains a separate gate. This is one bounded workflow, not repeated
reliability, performance, restart or reboot evidence.

## Original video CI timeout and correction

The [original hosted CI record](../provenance/video-tool/hosted-ci-timeout-2026-11-02.json)
for `66deb339` retains both original attempt-1 runs: 14 terminal jobs, 12 passed
and two cancelled. All 12 core-test steps passed; 10 distribution checks passed
and two were interrupted. GitHub explicitly reported the 15-minute whole-job
timeout for both Ubuntu/Python 3.12 jobs after their 1,541-test core suites and
package builds had succeeded. An independent 38-check diagnosis verified the
cause. The interrupted distribution checks remain unqualified.

The correction sets the portable job limit to 30 minutes; the offline-source
job remains at 15 minutes. Commands, assertions, runtime code and the 900/90-second
task/recipe limits are unchanged. A successor commit requires its own original
hosted CI outcome; this record does not turn the older cancellations into passes.

The [successor at `b9235b6`](../provenance/video-tool/hosted-ci-fixture-2026-11-02.json)
also closed with 12/14 jobs passing. Both Ubuntu/Python 3.12 jobs completed under
the revised allowance. Two Windows/Python 3.11 jobs failed different mailbox
fixture assertions; ten core suites and ten distribution checks passed, while
the two failed core jobs skipped distribution verification. These are retained
assertion failures, not job timeouts.

Controlled local setup delays reproduced both fixture failures. One fixture
allowed its cached observation to age during synchronous setup; it now refreshes
through the ordinary API before testing Resume. The other now waits for the
authority-read setup event before starting its existing held-thread-entry check,
using the adjacent test's established coordination pattern. The same injected
delays then passed, as did all 28 tests in the affected module. Independent
review confirmed the final behavioral assertions and all 77 runtime modules are
unchanged. The application limits and ordinary freshness, I/O and held-read
bounds were preserved. The hosted response body was unavailable, so the causal
explanation combines recorded timings, source inspection and local reproduction;
it is not a recovered hosted response. That correction's own hosted result is
recorded separately below.

### Explicit observation time in mailbox fixtures

The [original `211bbd41` runs](../provenance/video-tool/hosted-observation-clock-2026-11-02.json)
closed with **13 of 14 jobs passing**. The PR workflow passed; the push workflow
failed one Windows/Python 3.11 mailbox test. Eleven core suites and eleven
distribution checks passed; the failed core job skipped distribution verification.
The historical-control fixture spent 6.609 seconds in synchronous setup before
its Resume assertion. This time the log retained the refused response:
`{"ok": false, "error": "runtime_error"}`. All original outcomes remain intact.

The fixture used real elapsed time to age its cached observation while performing setup
that was not intended as a disk-speed measurement. The correction reuses the
logical observation clock already used by the continuation-observation tests.
Exactly two dedicated freshness tests advance that input explicitly: one proves
expired status performs no database I/O, and the other advances time between a
real snapshot thread's entry and release to verify freshness from the original
read start. SQLite operations, threads, UI time, behavior assertions and existing
I/O, entry, release and join bounds remain unchanged. The earlier refresh and
authority-entry coordination fixes are retained.

A controlled 3.2-second setup delay reproduced the original refusal and
assertion failure; the same case and delay then passed. The complete mailbox
module and dependent continuation-observation tests passed **45 tests**, and an
independent **42-check source/evidence review** confirmed the scope. All 77
production modules are unchanged. The injected runtime clock also serves a
legacy deadline fallback, but these 28 mailbox fixtures contain no deadline
state; production deadlines and the 17 separate continuation tests are unchanged.
This corrects test inputs and does not change application freshness policy or
establish performance, installed-agent or physical qualification. The successor
commit still requires its own original hosted results.

## Fixed GPU video-tool component

The [2 November component record](../provenance/video-tool/native-component-2026-11-02.json)
separates nine simulated process-owner checks from one actual Windows/NVENC
run. The real run used the existing retained process owner and pinned external
FFmpeg/FFprobe 8.1.1. Encode, probe and full decode all exited zero. Three
retained gated children joined, and the job accounted for nine processes total
with zero active or limit-terminated processes. No forced job termination was
needed. The observation pump joined and scheduler closed.

The silent 1280×720 H.264 clip contains exactly 90 frames and is 1,051,294 bytes.
Its hash matches the earlier checked video artifact. One resource grant covered
all three stages; its 90-second cap included admission wait within the original
900-second task allowance. The component author checked 19 closed-evidence
conditions with 21 inputs unchanged; root independently reviewed the source
before actual execution. This evidence-consistency check is not presented as a
second independent source review.

Resource observations and the native inference adapter were scripted. This gate
does not establish actual inference release/restoration, installed Hermes
dispatch, foreground coexistence, H3 generation, sound/synchronization quality,
restart survival or a performance improvement. The [agent-facing integration](video-tool-recipe.md)
has its own source and installed/real-model qualification gates.

## Bounded compiler tool and installed Hermes feedback

The [second physical compiler task](../provenance/compiler/physical-foreground-compiler-2026-11-02.json)
at `c72e265` passed **44 primary checks and 34 independent review checks**.
The runtime is identical to the first task's `414b767` runtime. One actual
Explorer F5 and refresh was fully bracketed between observations of the same
first active request; the later observation showed foreground draining with
admission closed. Eighty-two matching independent activity samples covered the
hold through parking. No second inference request or compiler grant occurred
during that hold. The first native owner confirmed 8/8 exits before the grant.
One compile/test operation produced exactly `23 units`, its three children
joined, and its owned job was empty. A distinct native owner served request 2,
which consumed the compiler feedback, and confirmed 9/9 final exits. The task
completed within its original 900-second allowance; one normal Stop closed the
application, worker, GUI and transport.

The fresh trial used a single input with immediate observations and corrected
only the prospective auditor's ordinary-budget assumption. Its strict onset
predicate, model quality, runtime and acceptance requirements stayed unchanged.
The complete 1.4968-second action bracket was retained. Original files and copied
databases were unchanged by the audit; independent review retained 255 input
hashes. The earlier task and its failed audit/onset remain closed and unchanged.

The second independent observer also exited 1 after three connection errors;
its separate closure flag remains false. The 44-check result qualifies the
bounded compiler/foreground workflow, including native cleanup, and does not
turn that observer result into a pass. No sustained desktop-performance,
compiler-interruption, model-error-correction, reboot, media or full M4 result
follows from this one foreground episode.

The [first physical compiler task](../provenance/compiler/physical-compiler-evidence-2026-11-02.json)
at `414b767` used the installed Hermes SDK and unchanged IQ3_S settings. Two
actual model requests produced one C++17 compile/test operation and completed
the original task. The first native owner confirmed seven retained exits before
the tool grant. The three compiler stages joined, CTest passed, and stdout was
exactly `23 units` without a newline. The next native owner became ready before
request 2 and confirmed five retained exits at final release. The app, prepare
process and worker joined normally; one observed Resume and one final Stop were
used. No model/provider answer was scripted or task replayed.

The frozen full audit recorded 31 passing checks, then failed at an incorrect
requirement for reopen-specific budget metadata. A separate copied-state
diagnosis verified the same deadline in all 20 deadline-bearing checkpoints
and the original 900-second allowance. A separate 26-check review verified the
native owners, compiler artifacts, UI controls and unchanged 73-module source,
host and worker maps. Neither supplement converts the original full audit to a
pass. The first diagnosis also rejected a JSON projection that changed UTC
strings; the preserved successor added only the existing clock tags.

The unchanged onset predicate independently returned `Missed first request
overlap`: there were 32 active-first-request observations before the compound
foreground action and none after its completion. Real draining, release and
parking occurred, but the stricter foreground gate remains unmet. The separate
status observer exited 1 after three connection errors following responses;
normal application cleanup does not relabel that observation as a pass.
This qualifies the narrower real-model compiler workflow, not full foreground
coexistence, compiler Stop/Continue, model-driven error correction, physical
restart, media quality, performance improvement or complete M4.

The original [push](https://github.com/midhatn/adaptive-inference/actions/runs/41367165412)
and [PR](https://github.com/midhatn/adaptive-inference/actions/runs/41367175870)
checks on `414b767`, both attempt 1, passed all 14 jobs, including 12 portable
core-test steps and 12 distribution checks. These hosted results and the
physical Windows evidence have different scopes.

The [compiler increment](compiler-tool-recipe.md) lets an explicitly opted-in task
submit bounded C++ source to a fixed CMake/CTest recipe through the existing
controller. Its [local record](../provenance/compiler/local-validation-2026-11-02.json)
binds 1,499 passing core tests, complementary coverage of all 90 provenance tests,
the remaining local workflow gates, a 1,326-file source package, 73 runtime
modules and seven successful fresh-installation child processes. These local
Windows results do not establish the hosted Linux/macOS/Python matrix.

The [fixed-template native run](../provenance/compiler/template-native-validation-2026-11-02.json)
produced exactly `23 units` and passed CTest with all compiler children joined.
The [actual installed SDK workflow](../provenance/compiler/installed-sdk-evidence-2026-11-02.json)
then completed a deliberately failed build followed by corrected source and a
successful test. Three scripted provider answers exercised real Hermes dispatch,
the host HTTP route, durable native feedback, two actual compiler operations and
the original 900-second allowance. An independent 54-check closed audit verified
that workflow and its normal worker/compiler joins without repeating the task.

The full SDK harness remains failed: its final whole-tree comparison reported a
change during a readonly database audit. A disposable-copy experiment reproduced
SQLite creating the exact observed WAL bookkeeping files without changing the
database/history. The original before/after maps were not retained, so that
diagnosis does not reconstruct every original file change. Earlier harness
failures and the interrupted attempt remain preserved. The accepted evidence is
the independently verified SDK/compiler workflow; that earlier trial claims no model reasoning, real
foreground/resource handoff, restart or performance result.

## Inert foreground-switch rehearsal

The [1 November rehearsal](../provenance/video-coexistence/inert-focus-switch-2026-11-01.json)
used a fresh paused controller and unstarted video page at installed source
`7306a530`. Ordinary Alt+Tab switching preserved Chrome's maximized whole-window
bounds of 1536×816 and visible video/Start controls on both returns. These UI
facts are coordinator-attested observations. Independent review of 22 unchanged
closed records verified zero provider calls, no native-engine launch, no output
write and normal controller cleanup. The worker's expected Stop exit 4 and the
page server's intentional Ctrl+C shell exit 1 retain their actual meanings.

The page remained `not_started`. No capture timing, playback quality, physical
video attribution, performance or full M3 claim follows. Window bounds are not
a new browser-viewport measurement. Keep this cold task closed and recheck setup
before a future comparison; the earlier incomplete capture remains failed.

## Durable reboot-budget source integration

### First physical restart attempt: expired before continuation

The [source-bound attempt record](../provenance/installed-reopen/reboot-budget/physical-restart-expired-2026-11-02.json)
retains an actual IQ3_S clean Stop followed by normal Windows Restart. Welcome A
completed; inventory B stopped after one confirmed read, with zero output writes.
The closed Stop audit passed with about 711.912 seconds remaining from the
original 900 seconds. The first postboot eligibility check occurred about
274.452 seconds after the fixed expiration and refused before application launch.
Independent review found all checked A/B canonical entries and the admission
database unchanged. No new session, resumed provider call or output write was
created. The same-computer boot changed; this is actual reboot evidence, but
**successful task continuation across reboot remains unqualified**.

The app parent joined with exit 0 and reported clean Stop. The separate observer
joined with exit 1: three retained `URLError(TimeoutError)` observations followed
shutdown. Its final valid response reported closing; all three timeouts saw the
terminal file and none proved connection refusal. Preserve those failures and
the original deadlines. The fixed installation's 63 runtime modules remain
identical to the reviewed candidate; source archive and wheel-container identities
remain distinct. This result adds no crash, sleep/wake, desktop-performance or
full M5 claim.

The [versioned budget implementation](reboot-budget.md) preserves the original
task expiration across a clean Stop and changed Windows boot. It reuses fixed
expiration from Temporal and the existing owned TaskStore transaction. The
worker still requires the supplied deadline to equal its committed checkpoint;
reopening does not silently reset the allowance.

The [source-bound record](../provenance/installed-reopen/reboot-budget/validation-2026-11-01.json)
retains **123 combined behavior checks**, **104 source-preservation checks** and
the complete **1,394-test suite**, which passed in 517.802 seconds on full Windows
CPython 3.11.9. A controlled changed-boot case preserved the confirmed read in
the first resumed request and completed with one output write and three requests
total. Actual worker-entry checks covered initial persistence and committed-boot
validation through inert SDK edges. Explicit Continue retained the expired policy
only in its sealed predecessor. Nine exact predecessor files and eight prior
manifests preserve the earlier source evidence.

The initial new test-lock cleanup error and the worker fixture's invalid legacy
task ID remain recorded as failed attempts; both corrections were confined to
tests. Independent source/evidence review found no material issue. Package and
hosted checks belong to the exact candidate PR. These source results do not
establish installed SDK behavior, a physical Windows restart, desktop performance
or full M5 completion. The accepted installed results below retain their original
runtime identity.

The first PR #34 hosted candidate failed an older historical-producer assertion
in the explicit-Continue harness, after core discovery. The
[source-bound correction](../provenance/installed-reopen/reboot-budget/harness-reader-correction.json)
preserves the old reader/manifest and exact producer expectation, while reusing
the existing complete SHA/AST predecessor mapping. Comment-only and semantic
changes still fail that expectation. The corrected 52-check harness and all 90
provenance checks passed locally. A separate private test-recorder import error
is retained; removing that optional instrumentation allowed the unchanged
provenance subprocess contracts to run. Runtime and core-test bytes did not
change. Corrected source `260187a` passed package verification of 1,280 source
files/63 runtime modules, all 14 original hosted jobs and all 12 distribution
checks: [push run](https://github.com/midhatn/adaptive-inference/actions/runs/41348798262)
and [PR run](https://github.com/midhatn/adaptive-inference/actions/runs/41348802844).

### Installed SDK and initial budget

The [source-bound installed SDK record](../provenance/installed-reopen/reboot-budget/installed-sdk-validation-2026-11-01.json)
binds a fresh isolated installation and the actual pinned Hermes SDK with
scripted provider responses. All four requests advertised exactly `read_file`
and `write_file`. A 19-unit/4,800-cent proposal was rejected before dispatch;
its feedback was saved before the corrected request, and one write produced
the correct 17-unit/4,350-cent report. The original prompt, quality settings
and 900-second deadline were preserved, with request/attempt/admission counters
of 4/4/4. Both fixture children joined with exit 0, without timeout or forced
termination.

The initial budget was committed at revision 2, before generation at revision 7,
and remained identical across 33 budget-bearing history rows. Its initial cap
was 897,324,039,899 ns: startup had already consumed part of the allowance.
The fixture used installed wheel `5ae3de8f…`; corrected source `260187a` and
wheel `de70af59…` are separately bound by equality of all 74 wheel member
contents and 63 runtime modules. Their container hashes and source archives
remain distinct.

Independent review accepted this scope after a metadata-only amendment: its
original 71/72 aggregate incorrectly expected a Boolean instead of the verified
module count 63. Both records remain preserved; the amendment replayed no
fixture, auditor or database access. This is installed SDK and initial-budget
evidence. Episode zero and `clean_stop=false` remained unchanged; model
inference, clean Stop and physical Windows restart were not exercised.

## Installed later-task application restart

**1 November 2026, installed source `b35b631aca9ec37da9955903b87463201a6b3630`:**
the [independently accepted trial](../provenance/installed-reopen/handover-tasks/installed-restart-2026-11-01.json)
extends application reopening to a task created through **New task** in an
already running controller. The same IQ3_S model and quality were preserved.
This is a separate result from the initial-task trial below and the two failed
later-task attempts; none of those records is replaced or relabeled.

The welcome task A completed, then ordinary New task created inventory B.
After B's first request read its input, actual Chrome foreground activity held
the next request. Normal Stop saved that read with no output write, no unresolved
operation or owner, and about 743 seconds remaining from the original 900-second
allowance. A new application selected the same B, started paused and accepted
one Resume. Its first resumed request contained the exact saved read.

B completed with three requests/attempts/admission attempts total, including
two provider calls after reopening. Its original deadline, task and native
conversation remained intact. Exactly one physical write produced the checked
answer: pens 8, paper 15, clips 0, total 23 units. A third ordinary launch showed
the completed answer and file reference with no worker/provider call. The eight
checked canonical B files, eight A files and admission database remained unchanged.

All three application parents joined normally. The safe-Stop worker exited 4
as intended; the other four preparation/worker children exited 0. Both observers
ended with exit 1 after three post-shutdown connection errors; they had zero
activity-reading errors and unchanged sources. These bounded observer failures
are retained separately from the normal owned cleanup. Independent closed
review accepted the result without replaying a helper or workload.

Before installation, this source passed 1,369 local tests, complete package
verification and all 14 original hosted jobs/12 distribution checks. Both
installed interpreter roles matched all 62 runtime modules. The actual-SDK
scripted test below remains separate from this physical model result.
This qualifies same-boot application reopening for the exercised later task;
it does not qualify computer reboot, M3 desktop/video performance, every task,
or the full M5 milestone. Follow the [reproduction sequence](saved-task-reopening.md#reproduce-the-bounded-application-restart-check).

## Installed application restart

**1 November 2026, installed source `6ac601546daf32d96e38b6689a5818e4cc8dafa8`:**
the ordinary Windows launcher closed and reopened an unfinished IQ3_S inventory
task on the same boot. The [source-bound record](../provenance/installed-reopen/application-restart-2026-11-01.json)
records the normal wheel installation, fixed model/quality, actual joins,
closed audit and retained limitations. The original corrected source passed
1,344 local tests, 14 original hosted jobs and all 12 distribution checks before
installation; those results remain distinct from this physical trial.

The first application read the input once, then waited while ordinary browser
scrolling had foreground priority. One normal Stop left a known-undispatched
request, one confirmed read and no output write. The closed checkpoint retained
about 700 seconds of its original 900-second allowance. A fresh application
opened that same task paused; one new Resume continued it. The first resumed
provider request contained the exact saved read. The original task, native
session, deadline and consumed counters survived; three provider calls total
(one before closure, two after reopening) produced the independently checked
23-unit answer and exactly one physical output write.

A third ordinary launch opened the completed answer and file reference read-only.
It made no provider call, created no worker/gateway, and left all eight checked
canonical database, history, configuration, input/output and receipt files byte
identical. All three retained application parents joined with exit 0. Both
execution sessions recorded normal worker, GUI, control-transport and native
cleanup; a fresh check found no selected owned processes or listeners.

The two bounded observers ended with exit 1 after three post-shutdown connection
errors; their traces and unchanged-source receipts remain retained. They are
not relabelled successful observer exits. The independent cleanup result uses
the actual retained joins and native receipts. A separate initial wrapper-hash
preparation failure occurred before any app/task/model launch and remains failed.

This establishes the bounded **same-boot application-restart path**. It does not
establish computer reboot, crash, sleep/wake, hibernation, Fast Startup, desktop
performance, video/audio quality, general exactly-once tools, or full M3/M5
acceptance. Closed-app time still consumes the original allowance. See the
[ordinary reproduction sequence](saved-task-reopening.md#reproduce-the-bounded-application-restart-check).

### Combining the reviewed source branches

After PR #32 merged, the reopening branch incorporated its test-only Stop
cleanup fix. The [additive reader integration](../provenance/installed-reopen/fixture-stop-integration/README.md)
retains both exact branch views and every older source record. Only the two
pinned combined readers are mapped back to those existing validators; unknown
changes remain rejected. All 62 runtime modules remain byte-identical to the
physically tested `6ac6015` source.

The [source-bound validation](../provenance/installed-reopen/fixture-stop-integration/validation-2026-11-01.json)
passed **83 affected checks in 148.204 seconds** and the complete **1,352-test
suite in 392.122 seconds**, using the full Windows Python 3.11.9 interpreter.
Both retained runs joined exit 0 and their checked source hashes were unchanged.
The required existing `tempfile` import was restored during review before any
focused execution. Package and hosted checks belong to the exact combined
publication; these source tests neither rerun nor broaden the installed trial.

The exact combined head `c6f20623579021d78cecdd6af8229bbdf2d6ef46` subsequently
passed package verification for 1,233 source files/62 runtime modules and all
14 original hosted jobs/12 distribution checks:
[push](https://github.com/midhatn/adaptive-inference/actions/runs/41327021319),
[pull request](https://github.com/midhatn/adaptive-inference/actions/runs/41327026749).
PR #31 merged at `8396676dcc55ffbbf09e0ff640db9238519a07ea`; its tree exactly
matches that reviewed head. The installed source/runtime claim above is unchanged.

### Later tasks created through the controller

The next development increment extends reopening to tasks created with **New
task** while the controller is already open. It forwards the existing original
recovery context, retains the existing task-specific host lock and adds the
known later-task plan location to bounded discovery. It reuses the original
paused reopening, conversation/effect checks and deadline accounting.

The [component record](../provenance/installed-reopen/handover-tasks/component-validation-2026-11-01.json)
retains a meaningful failure on the exact predecessor: worker preparation did
not receive the recovery context. The extension passed **49 affected checks in
9.810 seconds**, including two new tests. Actual task admission, preparation,
storage and Stop/reopen code ran with inert SDK/provider/process/GUI edges. The
scenario preserves a saved read and pending undispatched request, opens a fresh
paused host, completes one output write and views the result read-only. Its
controlled-clock 900-second deadline and consumed counters remain unchanged.
The output check is format-only; this is not an installed IQ3_S inventory trial.

The [additive source record](../provenance/installed-reopen/handover-tasks/README.md)
preserves the exact predecessor of both runtime modules and both changed source
readers. All older manifests and assertions remain intact; **75 affected source
checks passed in 138.030 seconds**. Both bounded validation children joined with
exit 0 and their pinned source inputs remained unchanged. These checks do not
transfer the earlier physical result to the two changed runtime modules. The [complete combined suite](../provenance/installed-reopen/handover-tasks/integration-validation-2026-11-01.json)
subsequently passed **1,359 tests in 413.619 seconds**, with unchanged source
inputs and a normal retained child exit. Distribution checks then passed for
1,244 source files/62 runtime modules, and the two original hosted runs passed
all 14 jobs and 12 distribution checks on `50232cf`.

The [first installed attempt](../provenance/installed-reopen/handover-tasks/first-installed-attempt-2026-11-01.json)
completed welcome A, created inventory B through ordinary New task, and stopped
normally after B's read. Its closed checker failed before completing the Stop
gate: it used recovery's spaced JSON digest for admission records, whose product
contract uses compact JSON. Independent diagnosis matched the actual admission
values to the product encoding. The attempt remains unqualified; no reopen or
completed-result phase ran. A separate closed diagnostic then exposed a lexical
comparison of two valid spellings of the same Windows input directory. The
correction compares resolved paths while keeping the original payload digest
and file hashes. Corrected checker copies need contract and reporting
validation before another physical trial. Five focused checker checks now pass
in 0.495 seconds, including actual SQLite admission records and refusal cases.
A corrected read-only diagnostic also passes the clock-independent closed
read/Stop/cleanup checks with unchanged databases and original failure record.
It does not exercise the original deadline gate or any restart phase. Existing
runtime checks remain valid at their original scope; this failure provides no
new later-task restart, desktop-performance or reboot qualification.

### Advertised file capabilities and primary failure

The [second installed attempt](../provenance/installed-reopen/handover-tasks/second-installed-attempt-2026-11-01.json)
used the corrected separate checker preparation but failed before Stop or any
closed inspection. Welcome A completed; inventory B's first request advertised
`patch`, `read_file`, `search_files` and `write_file`. It selected `search_files`,
which the recovery adapter does not support. Recovery refused before any tool
operation/effect; B made one provider call, read no input and produced no output.
The worker then checked for an output before checking native failure, so its
reported error was the secondary missing-write receipt. Source inspection
identifies the rejection path, but the exact original caught exception and SDK
outcome were not saved and are not reconstructed as observed facts.

The application and observer both exited with code 1. Owned native release
completed and selected processes/listeners were absent, but cooperative product
Stop did not pass: B retained an unmatched canonical tool intent, and the host
admission store retained an unresolved launch requiring reconciliation. There
was no user Stop acknowledgement, reopen, completed view or deadline renewal.
The independent closed-record diagnosis checked unchanged databases and exact
source/installed identities. This is a product capability/reporting failure,
separate from the first attempt's private checker errors.

The correction reuses Hermes' public `create_custom_toolset` and explicit
`enabled_toolsets` selection, checked at the installed revision
[`14e1e43`](https://github.com/NousResearch/hermes-agent/blob/14e1e43a23761b369641208e204365cd6cb9399d/toolsets.py)
and current upstream
[`d1a82ff`](https://github.com/NousResearch/hermes-agent/blob/d1a82ffff37a62de6fbdfabb496d1d2d0bc22822/toolsets.py).
The adapter will offer exactly its supported read/write capabilities and check
native completion before artifact acceptance. This consumes the existing MIT
SDK API without copying an implementation or upgrading the SDK. Two new
regressions first failed on the exact untouched predecessor: it selected the
broad file group and checked a missing output despite a fatal turn. The
correction passed 35 affected checks in 15.852 seconds, with a normal retained
test-process exit and unchanged inputs. A further 80 source-preservation checks
passed in 151.027 seconds, retaining all seven earlier manifests and the six
exact predecessor files. The [focused record](../provenance/installed-reopen/tool-capabilities/focused-validation-2026-11-01.json)
keeps the negative and positive evidence separate. These use real local task/native SQLite
with scripted SDK/provider edges; full-suite, actual-SDK and fresh installed
qualification remain separate. Narrower advertisement does not qualify arbitrary
unadvertised-tool retry recovery; existing native-history and effect fences
remain required.

The first complete suite for this correction stopped after 879 tests in
221.268 seconds with one error in an older mutation fixture. That fixture
replaced a call-name suffix with `pass`; the call's new `controller.` prefix
therefore produced invalid Python (`controller.pass`) before the intended
guard-removal assertion. The test process joined normally with exit 1 and
unchanged inputs. This failed attempt is retained. The test-only correction
targets the complete call and preserves its guard-refusal assertion. Its two
existing checks passed in 6.578 seconds with unchanged inputs and a normal
test-process exit. No historical manifest or runtime code changed. The fresh
[complete combined suite](../provenance/installed-reopen/tool-capabilities/integration-validation-2026-11-01.json)
then passed **1,369 tests in 430.480 seconds**, with unchanged inputs and a normal
retained child exit. Package, hosted, actual-SDK and physical qualification are
separate gates; the first full suite remains failed.

### Installed Hermes SDK: durable correction feedback

The [installed SDK record](../provenance/installed-reopen/tool-capabilities/installed-sdk-validation-2026-11-01.json)
binds source `b35b631`, pinned Hermes `14e1e43` and a scripted provider. All four
serialized requests exposed exactly `read_file` and `write_file`, matching the
durable request definitions. This checks supported function names and dispatch
eligibility, not complete parameter-schema equivalence.

After a confirmed input read, an incorrect 19-unit/4,800-cent write was rejected
before dispatch. Its exact feedback reached native history and the next request
before the corrected generation. One physical write then produced the correct
17-unit/4,350-cent report. The original prompt, quality, eight-request ceiling
and one original deadline were preserved; both retained children joined with
exit 0. Independent closed review found unchanged canonical files.

This is actual-SDK correction-feedback evidence with scripted responses, not a
model-reasoning result. The custom-toolset API and its pinned sources are cited
above and in the record. Arbitrary unsupported-tool retries remain unqualified;
the existing native-history and effect checks were not relaxed. The physical
later-task result has its own record at the top of this ledger.

## Ordinary saved-task reopening

**Admission-wait correction, 1 November 2026:** preparation for the installed
trial exposed a normal path missed by the original ready-state fixtures. Stop
can safely preserve a known-undispatched request, but the selector refused every
pending request. The [correction record](../provenance/installed-reopen/admission-wait-validation-2026-11-01.json)
retains the meaningful old-behavior failure and 68 passing affected checks.
The corrected selector reuses the existing bounded wait and flushed-tool checks;
it neither renews the deadline nor clears the saved request. Unknown dispatched
operations still require reconciliation. The regression traverses actual store,
admission, Stop and native-history rebuilding with inert composition/transport
edges. The corrected complete source suite passed **1,344 tests in 345.251
seconds**, with unchanged source. An earlier attempt used a Windows venv
redirector instead of the established full interpreter and stopped in a nested
startup fixture; its exact hidden assertion was not captured. That failed
attempt remains recorded, and the process-identity checks were preserved.
Distribution/hosted checks and installed-model restart remain separate evidence.
Earlier runner and fixture mistakes are retained as such, not as product
failures. The original source and validation below remain unchanged evidence.

**1 November 2026, development source:** the [saved-task path](saved-task-reopening.md)
adds New/Open saved selection to the ordinary desktop launcher. It reuses the
same task store, native conversation, safe Stop, mailbox and worker claim. A
fresh host starts paused and passes the saved deadline unchanged. Accepted
results open read-only before boot observation, worker SDK verification or any
child launch. No TaskStore schema, model, quality or product budget is changed.
The [source-bound component summary](../provenance/installed-reopen/validation-2026-11-01.json)
retains counts, exact runtime hashes, original failure and qualification limits.

The focused component run passed **51 tests** on Windows Python 3.11.9 in
3.797 seconds, covering saved stores, paused composition, launcher/setup,
prepared-worker context and generic task recovery. A real fresh process read
the original task budget and progress; all three fixture children were terminal
with exit 0. Source hashes matched before and after, and imports came from the
candidate checkout. This includes unchanged request/attempt/read-history checks,
the original deadline, fresh startup Pause and diagnostics, competing ownership
and unresolved-effect refusal, and accepted-result viewing without another call.
It does not execute an installed Hermes/model or a physical application restart.
The private focused receipt SHA-256 is
`06e93244748fd4a600ce6a1cd38a1070be0fe7aeac8d7d806bb2d32d781e6650`.

A separate actual Windows probe completed the single bounded boot observation
in 0.781 seconds and joined its owned child. That verifies the observer on this
host only, not persistence across a restart or a unique boot identity. The
helper source SHA-256 was
`7f5d7da8b1343dd24ea2ae574b165d960e0fac48936c0517eb4fd7c0bc3c13a6`.
Historical source identities remain separate from this new runtime increment.
At that source-only checkpoint, installed IQ3_S application restart and OS reboot
were unqualified. The later installed result above qualifies only the same-boot
application path; OS reboot remains open.

The complete local core/source suite then passed **1,342 tests in 336.175
seconds** (337.453 seconds including process orchestration), with exit 0,
the actual parent/child joined, and every selected source hash unchanged.
An independent source reviewer matched all four runtime/launcher hashes and
found no actionable main-path blocker. These remain Windows Python 3.11.9
source/component results, not installed IQ3_S acceptance.

The [additive source-history record](../provenance/installed-reopen/README.md)
retains the exact preceding runtime and leaves every older manifest unchanged.
Its first 77-check batch had one direct historical AST-reader failure; the
one-read correction retained the original assertions and passed all 77 checks
in 128.856 seconds. The original failed batch remains preserved. The corrected
private source-history receipt SHA-256 is
`07ff4ca203304efcbbe0efc8a67c186cfdc3b44002ded670d0a5613f69bf7be6`.

## Second video sequence

**1 November 2026, observation source `72ac717dbbcb11684e2687a2992a462a0f078f39`:**
the planned before-control, adaptive IQ3_S task and following control are closed.
The [sanitized sequence record](../provenance/video-coexistence/comparison-followup-2026-11-01.json)
retains source identities, measured counters, task acceptance and the failed
capture gate. The helper tree matches merged `c348398089e544bf54add2beaaf73550f8951efc`;
the physical runtime remains 0.3.0/source `7306a53085ddc31d53d2ba50e91975c80cfc0014`.
The saved-task reopening candidate in PR #31 was not installed for this run.

| Condition | Dropped / total frames | Dropped frames | Measured duration |
| --- | ---: | ---: | ---: |
| Before, no AI | 33 / 10,801 | 0.305527% | 180.0078 s |
| Adaptive IQ3_S task | 30 / 10,799 | 0.277804% | 180.0005 s |
| After, no AI | 33 / 10,800 | 0.305556% | 180.0090 s |

All three browser observations meet the original 0.5% absolute drop limit,
with matching actual 1536×730 viewports, 1.25 scaling, full video visible at
Start, normal playback speed and unmuted volume 1. The small differences are
descriptive observations; this sequence establishes no causal speedup or complete
regression acceptance. The original failed control and earlier diagnostics remain
preserved.

The original inventory task passed all **19 terminal checks**, including the
correct 23-unit result, three provider calls, exactly one physical write,
unchanged 900-second execution allowance, one Resume and one normal Stop.
Its parent joined normally after 688.125 seconds. The worker, GUI and owned
native processes closed; selected listeners were absent and sampled GPU use
returned to 0 MiB. The observer's exit 1 after three post-shutdown connection
errors is retained separately. Page servers were deliberately interrupted after
their terminal saves; those shell exits also remain 1.

The **post-handback write requirement was met**. Ordinary handback was recorded
at 14:31:27.091–14:31:27.192 UTC; the persisted native write intent and successful
receipt followed at 14:32:18.643344 and 14:32:20.789477 UTC. The canonical task
history joins these to the one nonreused effect. These are persisted agent
timestamps, not filesystem syscall timing. The second provider request had
already begun before handback, so the handback did not initiate that request.
No provider request overlapped the measured video window. Native restoration
and release activity did overlap it: all 177 measured-window status samples
showed closed admission and no active inference, with 84 restoring, seven
releasing, 85 parked and one awaiting. This distinguishes useful preserved task
progress from proof of concurrent model execution during measured playback.

The operator verified the full video and Start before the model run, but the
later explicit browser activation restored Chrome to a smaller window. A
genuine Maximize action restored the original geometry before Start. This
repair delayed the trusted Start to **65.880451 seconds after capture creation**,
violating the fixed 20-second lead. The 240-second capture closed normally but
missed the end of playback. It was neither restarted nor extended. The failure
is an operator/capture problem, not evidence that the engine policy needs changing.

Both controls started within the capture lead. Their process lifetimes alone
do not prove display-surface coverage. PresentMon's retained Chrome swapchain
has no established mapping to the actual video surface; metadata identities are
zero. In the following control, 292.3586-ms and 257.5028-ms display-residence
candidates remain visible, without being labelled confirmed video stalls.
Physical-stall acceptance remains **unknown**. No audio quality, synchronization,
gaming, reboot or complete M3 qualification follows from these observations.

The [revised plan](../PLAN.md#m3--protect-actual-desktop-activity) requires an inert
window-switch rehearsal before any further timed attempt and continues isolated
installed application-restart qualification. It preserves every threshold and
the unaccepted M3 gate. Private raw records remain local and hash-identified;
the public summary is not a complete replay archive.

## Continuation fixture verification and cleanup

The original [PR #32 Windows/Python 3.12 push job](https://github.com/midhatn/adaptive-inference/actions/runs/41318388842/job/124883207088)
failed because a timeout-regression fixture directory remained after cleanup.
The original pair ended with **13 jobs passed and one failed**; 11 distribution
checks passed and one was skipped. The uploaded receipts show both CPU children
joined naturally, with expected exits and closed logs. They do not capture the
underlying deletion error, so the exact trigger remains unknown.

Source review found a reachable ordering problem: the bounded Stop wait can
return while its retained post-exit verifier still reads SQLite and result files.
Joining the child process alone does not finish that verification. The bounded
fixture correction awaits the existing verifier before removing its directory,
following the documented [shielded-task behavior](https://docs.python.org/3.12/library/asyncio-task.html#shielding-from-cancellation).
The injected five-second timeout and twenty-second regression teardown guard
remain unchanged; there is no runtime or model change.

Nested seed cases had also swallowed cleanup errors because their `doCleanups`
calls lacked the running test's result. The correction routes those existing
cleanups through the active outcome and includes nested failure details in the
outer assertions, consistent with the pinned [CPython implementation](https://github.com/python/cpython/blob/v3.12.10/Lib/unittest/case.py).
This exposed a separate, actual WinError 32 in the selected-result fixture:
two transaction context managers had left their SQLite connections open. Those
connections now explicitly close while retaining commit/rollback semantics,
as described in the [SQLite connection-context documentation](https://docs.python.org/3.11/library/sqlite3.html#how-to-use-the-connection-context-manager).
That focused failure remains distinct from the original hosted failure.

The [additive source record](../provenance/task-handover/fixture-stop-verification/README.md)
preserves the prior complete fixtures and readers, with the old source assertions
unchanged. The final two-module batch passed **36 checks in 41.864 seconds**.
All 42 retained children joined and all 30 fixture directories were removed;
one intentionally failed setup required its expected cleanup kill. The
[validation record](../provenance/task-handover/fixture-stop-verification/validation-2026-11-01.json)
retains the earlier focused failure and an intervening import error separately.
The additive historical-source mapping passed **60 checks in 83.749 seconds**,
with unchanged checked sources and no remaining helper thread. The complete
corrected source suite then passed **1,332 tests in 322.037 seconds**, with frozen
source and its retained child joined at exit 0. Package and hosted checks belong
to that corrected source. These
software-fixture checks confer no new physical restart or video qualification.

## SQLite concurrency fixture ownership

Publishing the closed video evidence exposed a test-only cleanup failure in
[PR #30's original Windows 3.11 job](https://github.com/midhatn/adaptive-inference/actions/runs/41307228260/job/124849998301)
at source `fd4d483df65ba8bfe8b581ef27134f2e23141975`. The concurrent task-store
fixture reached its per-thread ten-second wait with a thread still alive, then
temporary-directory cleanup raised WinError 32 on its open database. The log
does not identify which worker or operation was delayed. The original pair of
hosted runs finished with 13 passes and this one failure; it is not relabelled
as a runtime defect or a successful run.

The correction reuses that test file's existing owned-child helpers. The same
writer and three readers now run inside one retained child, with a 60-second
whole-workload emergency allowance. A timeout still fails, after killing and
joining the child, and retains its output and diagnostics. This follows Python's
[documented communicate/timeout cleanup](https://docs.python.org/3.11/library/subprocess.html#subprocess.Popen.communicate).
Named threads and a best-effort pre-timeout traceback make future failures
inspectable. Product lock/SQLite timeouts and runtime sources are unchanged.
The original parent prompt/revision, 20 writes, 75 reader observations, monotonic
revisions, exact history, final revision 21 and history length 22 remain checked.

All **18 focused checks passed in 3.047 seconds** on Python 3.11.9 with explicit
worktree imports. A deterministic regression held a real database open, retained
the expected timeout failure and its stdout/stderr, joined the exact child, then
deleted the database. All 11 owned children were terminal and temporary roots
were removed. The tested file SHA-256 is
`d7518ece8db9e668abdeaf3c311d626582ca2ec2d0bc926effdc35da3815a9de`;
the private focused receipt is
`63523490fbe2513f57ff3f8c8161b8c3df2991a766d3797af1671c7986972efd`.
The original failed-log hash is
`92de645e70daf36a68f2029be0cd170d73fa572933c750969e3606119c3dc6e9`.
Corrected head `72ac717dbbcb11684e2687a2992a462a0f078f39` passed all **14 original
hosted jobs**, including all 12 distribution/archive checks, in its
[push run](https://github.com/midhatn/adaptive-inference/actions/runs/41308758485)
and [PR run](https://github.com/midhatn/adaptive-inference/actions/runs/41308761836).
PR #30 merged as `c348398089e544bf54add2beaaf73550f8951efc`; the merged tree
`16ef2a78a4ec0f132e7ab294f7ec3fcad3c10dd1` exactly matches that tested head.
Its original [post-merge run](https://github.com/midhatn/adaptive-inference/actions/runs/41310054137)
also passed all seven jobs and six distribution checks on attempt 1.
This fixture validation makes no new physical inference or video claim.

## First adaptive video diagnostic

**1 November 2026, observation source `3136e357f2c9cfd16608926dfa0b28b2fbbee7a3`:**
the first installed IQ3_S video diagnostic and its planned no-AI follow-up are
closed. The [sanitized task/foreground record](../provenance/video-coexistence/adaptive-diagnostic-2026-11-01.json)
separates task correctness, observed policy behavior and measurement failures.
Its source tree equals merged preparation `f6c0da1c1a20c81f51a4f505c0407ed77ec04a0f`.
The physical installation remained version 0.3.0/source `7306a53085ddc31d53d2ba50e91975c80cfc0014`,
with the previously pinned Hermes SDK and unchanged IQ3_S quality. Publication
of the newer reference alpha did not silently upgrade this composition.

The original inventory task passed all **19 terminal checks**: three provider
calls, exactly one nonreused physical write, the correct 23-unit answer, one
Resume and one normal Stop, original 900-second execution budget and retained
owned cleanup. The actual parent joined normally after 727.265 seconds, without
emergency termination. Independent closed-record review verified all 33 audit
input hashes and the underlying task/effect/control records. All four native
owner generations retained confirmed cleanup and their actual process exits.
The observer returned 1 after three connection errors following shutdown;
that remains distinct from task success and is not itself cleanup proof.

The initial sampled switch to Chrome preceded observed closed admission by at
most 1.018529 seconds, within the proposed two-second observation target. This
occurred before video playback and is not a video-onset measurement. Across
playback, 948 independent observations retained the same foreground identity,
with at most 0.204 seconds between samples and monotonically increasing input
idle time. All 178 measured-window status observations showed closed admission
and no active provider request: 139 parked and 39 restoring. These are sampled
observations, not continuous controller-input or residency proof.

The successful write receipt preceded genuine video Start by **72.709 seconds**
and observed GUI handback by **282.868 seconds**. The final provider request
began after playback but before handback; its reply completed afterward. Thus
the intended **output-write-after-handback gate is unmet**. Restoration did
overlap the last portion of playback, but active inference did not.

The browser completed 180.0128 seconds with **26/10,799 dropped frames
(0.240763%)**. The [following no-AI control](../provenance/video-coexistence/baseline-after-2026-11-01.json)
completed 180.0008 seconds with **21/10,799 (0.194462%)**. Both used the same
actual 1044×642 viewport and unchanged playback settings. Both meet their
absolute 0.5% drop limit, but the original pre-reboot control used 1536×730.
These are descriptive observations, not a matched improvement or regression
acceptance. The original 0.546296% negative control remains failed.

An operator/context-recovery delay missed the adaptive capture's start window:
PresentMon exited before genuine playback Start and produced no CSV. Its normal
process exit is preserved, but it supplied no playback measurement. A failed
accessibility Start attempt is retained separately from the later trusted click.
The following control used a timely capture; that cannot repair the missing
adaptive trace. Its 11,353 captured rows include a **292.367-ms display-residence
candidate** in the measured window. Display metadata identities were zero and
no retained mapping establishes the actual video surface. That candidate remains
visible in the record; physical display-stall acceptance is **unknown**, not a
pass or a confirmed visible stall. No audio-sync or full M3 qualification is claimed.

The [revised next step](../PLAN.md#m3--protect-actual-desktop-activity) fixes
operator timing and verifies actual geometry before a fresh comparison, keeping
the original task, quality, budgets and thresholds. No runtime policy change is
justified by this incomplete comparison alone. Private raw records remain local;
the public summaries retain their hashes and limits rather than private machine
identities, paths or prompts.

## First no-AI video control

**1 November 2026, source `04e2c288fb14ff2d76a02f77bddac763979c7643`:**
the original Sunflower 1080p60 clip completed a genuine Start, 10.0015-second
warm-up and 180.001-second observation in Chrome 156.0.8078.79 on the laptop's
1920×1080, 144-Hz AMD display path. No inference/controller task was running.
The [sanitized measurement record](../provenance/video-coexistence/baseline-before-2026-11-01.json)
retains the exact source/input identities, results and qualification limits.

The browser reported **59 dropped frames out of 10,800 (0.546296%)**. This
**fails the prospectively fixed 0.5% target**; 54 drops would meet that limit.
Media progressed 179.969066 seconds, counters remained monotonic, the visible
playback settings were unchanged, no observation buffer was truncated, and no
pause, seek, waiting, stalled or error event occurred during measurement.
Thirty-nine drops occurred in a roughly seven-second cluster. The cause is
unestablished. A completed observation is not a quality pass.

PresentMon 2.6.0 recorded 11,366 rows from the browser GPU process and exited
normally under its retained parent. Before capture, the operator substituted
the documented raw QPC time option for date-time output, following source review
of potentially repeated local-time conversion. The durations and acceptance
limits did not change. This uses [PresentMon's existing timing output](https://github.com/GameTechDev/PresentMon/blob/v2.6.0/README-ConsoleApplication.md)
and [Windows' shared performance counter](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps),
with retained UTC brackets; no new timing framework was introduced.

The trace changed between two stream identities and later lost its nonzero
swap-chain identity. A 382.8327-ms displayed-frame residence was recorded, but
continuous attribution to the actual video surface is unresolved. The
independent physical-stall verdict is therefore **unknown**, not pass or a
confirmed visible stall. A 90.4731-ms union-coverage gap at the stream change is
also a measurement limit. The separate 376-ms browser callback gap cannot
replace that missing attribution. The page server was intentionally interrupted
after its terminal save; its shell returned 1, while the capture child and
parent returned 0. These outcomes remain separate.

Independent reviews confirmed measurement validity, the failed drop target and
the display-attribution limit. The [revised M3 sequence](../PLAN.md#m3--protect-actual-desktop-activity)
retains this measured negative control for one matched adaptive functional
diagnostic and the following no-AI control. It does not repeat the baseline to
obtain a green result, weaken thresholds, or claim complete video/M3 acceptance.
Raw machine/UI logs remain private; the public record is a sanitized summary,
not an independently replayable copy of all private observations.

## Video coexistence preparation

**1 November 2026:** the [video example](../examples/validation/video_coexistence/README.md)
reuses aiohttp file/range serving and browser media-quality counters for a genuine
Start, 10-second warm-up and requested 180-second measurement. Five component
checks passed in 0.539 seconds on Python 3.11.9/aiohttp 3.14.5; the actual test
parent and HTTP cleanup completed. Source syntax checks also passed. This used
synthetic counters and file bytes, without real browser playback.

Commit `d82eb7cdcd791e1cbca73f91d069003e9d730650` adds a retained parent for the
ordinary installed desktop command and a read-only foreground/status observer.
It reuses the existing TaskSpec/profile validators, activity reader and
task-handover examples. The task remains 900 seconds with a separate 2,700-second
outer limit; emergency termination remains a failed attempt. The observer sends
only bounded GET requests, retains actual sampling gaps and unknown CPU values,
and does not read active task database or result contents.

Its five focused checks passed in 1.373 seconds on Python 3.11.9 with the pinned
dependencies and explicit worktree imports. The actual parent, three inert child
processes and four fake HTTP server threads joined; only the main thread remained.
Two earlier failed fixture attempts are preserved. Their expectations concerned
existing validator wording, short connection-refusal timing and a sleep-derived
gap bound; the helper implementations did not change between attempts. The final
check compares saved timestamps with the reported gap and preserves an incomplete
observation. It does not establish successful real-controller shutdown.

Independent source/evidence review accepted both preparation changes. The private
binding receipt SHA-256 is
`37230b2f536c914751fdff654d1abe3e64152700f838b2be66ba43341dad3c7a`;
its hash identifies retained evidence, not public access to its local inputs.
No real activity sampling, video/capture measurement, IQ3_S task run or native
resource cleanup is qualified by these checks. The prospective comparison and
its unchanged acceptance boundaries are in [M3](../PLAN.md#m3--protect-actual-desktop-activity).

The single-task terminal auditor then passed six focused checks in 0.792 seconds
on the same pinned Python 3.11.9 environment. It reuses the existing task/effect
projection, task contract checker and independent inventory oracle. The fixtures
use synthetic closed records and actual read-only SQLite; all 27 audit connections
closed, the test parent exited normally and only the main thread remained.
Independent review accepted the source and retained evidence, identified by
SHA-256 `7b4a313d7c68849ddbd0b3fe85141e66359d0aa579b2dfdb4b3e6a8a4b6e10fe`.
No installed case was replayed. Genuine Resume/Stop verification requires actual
operator/window/action observations bound to the durable records; missing or
ambiguous evidence stays incomplete. Caller-owned handle attestations are
reported separately from saved child-wait evidence. This checker always leaves
video and whole-M3 qualification false: those require the physical comparison.

### Ordinary-window observation correction

Operational review before the first adaptive launch found that the original
auditor required the operator to observe host/session identifiers that the
ordinary installed window does not display. No physical task was started with
that assumption. The corrected auditor joins the three observable OS window
identifiers to a preserved, hashed copy of the ordinary ready record captured
before Resume. It matches those identities and the ready task to the terminal
checkpoint and host binding. Host/session identifiers are explicitly reported
as host-retained data, never invented live observations.

The existing query-only activity reader supplies window/process identity;
the [example instructions](../examples/validation/video_coexistence/README.md#auditing-one-closed-inventory-task)
cite the supported Windows APIs. Runtime code, quality, budgets, genuine
Resume/Stop ordering, sole durable acknowledgement, output oracle, write-count
and cleanup predicates remain unchanged. Ten focused checks passed in 1.398
seconds on pinned Python 3.11.9, including mismatched identity/task/readiness,
changed bytes/hash and post-Resume capture refusals. All 77 read-only SQLite
connections closed and the actual test parent joined with exit 0; only the main
thread remained. The private receipt SHA-256 is
`5223549d0d6e042d7d36e3c465dbd927e1e35e2806a54fc17ecdaa4acbda8c39`.
This is synthetic component validation, not a completed physical adaptive task.
Independent source/evidence review accepted the corrected join and verified
the recorded source hashes, ten outcomes and closed connection records without
repeating the tests.

### Video example source-archive correction

The first [PR #29](https://github.com/midhatn/adaptive-inference/pull/29) head,
`d43910be9ad19026105526e2cb9369df5338f13b`, exposed an archive omission:
`page.html` was not included by the existing extension-based manifest rule.
The original Ubuntu 3.11 core suite completed successfully (1,326 discovered
checks, including 39 skipped), followed by the downstream validation/build
steps, before the unchanged distribution verifier rejected the
archive. The original failed checks remain failed; they were not rerun.

The correction explicitly includes only this example's `page.html` and `page.js`
using the existing [setuptools manifest mechanism](https://setuptools.pypa.io/en/latest/userguide/miscellaneous.html).
A fresh private snapshot of `d43910b` plus that one-line rule passed a standard
isolated source build and the unchanged archive/runtime verifier: **1,202 source
files and 61 runtime modules**. The validated runtime wheel stayed unchanged.
Build, verifier and retained parent all joined with exit 0. The already-passing
core suite was not repeated locally. The private completion receipt SHA-256 is
`a7cceceb78b39a08f799e2e9c85f55d36352e01fa26dacfc0266e3a53cf8fe1a`;
the tested archive SHA-256 is
`86854031a435003f4afb66cb698242f386ca80c49888dc1edb5662fbe4e41593`.
This local archive binds that source snapshot; subsequent documentation and
the final PR revision receive their own hosted archive checks. No runtime,
model, browser setting or playback acceptance limit changed.

### Continuation fixture observation freshness

The archive-corrected revision `a744657b561a0002c11f43537fc8f917002f8466`
exposed a separate Windows/Python 3.12 failure in
[the original PR job](https://github.com/midhatn/adaptive-inference/actions/runs/41282720512/job/124777738128).
The final status request lacked the expected `status` field after the child
joins and duplicate-Continue assertions had passed. The actual reply was not
included in that failure, so its precise cause remains unknown. Both children
joined with their expected exit codes and no cleanup kill. The original failed
log and child artifact remain preserved; this is not a rerun of that job.

Source review found that this isolated fixture omits the ordinary host's
observation loop. It now explicitly refreshes the existing runtime after child
completion, then checks the full reply before reading its status. This restores
the normal freshness prerequisite and retains diagnostic output for any future
failure. It does not prove that stale status caused the original failure.
The existing source-lineage entry records the exact reversible test change;
predecessor pins and historical archives remain unchanged.

All **44 existing host and required source-lineage checks passed in 33.948
seconds**, with no skips, on full Python 3.11.9 and the pinned dependencies.
All 38 children joined and the parent exited normally; the sole forced cleanup
belongs to the existing deliberately failed setup case. The unchanged stale
observation rejection test passed. The one-second freshness limit, 0.1-second
I/O allowance, other timeouts and product code are unchanged. The private
validation receipt SHA-256 is
`f5175e61121b1d94edf77ca7d3fc394092396e980b20c558c62cfa9053e8228c`.
Independent review verified the exact source change, byte-for-byte reversal,
retained validation and child joins without repeating the tests.
Local Python 3.11 validation does not replace the corrected revision's hosted
Python 3.12 checks. This changes no physical experiment or installed runtime.

## Reference alpha publication

[v0.4.0a1](https://github.com/midhatn/adaptive-inference/releases/tag/v0.4.0a1)
was published on 1 November 2026 at tested source
`57f673f8e934e275bc2bd51e85d434dc7025bc9a`. Both original workflows passed all
seven jobs ([push](https://github.com/midhatn/adaptive-inference/actions/runs/41273495800),
[PR](https://github.com/midhatn/adaptive-inference/actions/runs/41273498549)),
with no reruns or cancellations. PR #28 merged at
`e9d17b7dfadba27b3b572f2ce04a7d1b41d2e506`; its tree exactly matches the tested
candidate. That merge also passed its seven original
[main-branch checks](https://github.com/midhatn/adaptive-inference/actions/runs/41275107785).
A fresh standard isolated source build and the existing verifier
matched all 1,191 source files and 61 runtime modules, including metadata and
license notices. The previously validated runtime wheel is unchanged.

All five uploaded assets matched local sizes and SHA-256 digests before
publication and again in the published release. The public tag points to the
tested source. The attached manifest, checksums and release validation preserve
the old failures and distinguish each local, hosted and installed evidence scope.
Source archive SHA-256: `ddbf4c3c5b8a63e8103c891bfb0577e21f8cf80bf4a33ab672df6e168fa5d058`.
Wheel SHA-256: `953da66c0dc0840b0eddf5d6d66e158a628a67e5f29540af35b421bb45557fa9`.
This delivery does not add a physical video, autonomous media, NPU-speedup or
reboot qualification, and does not silently upgrade the recorded installation.

## Reference delivery checks

**1 November 2026:** setup predecessor `a9eff31bf4e2257723e34d8b30188dbf8b8efb81`
passed all 14 original jobs across its push and PR workflows. The next launcher
head `5ccf7391dd07723ab8c3ce5d6553ab9cd624dec4` encountered a separate ordinary
Windows 3.12 continuation-fixture timeout before any successor worker launched.
Its [original job and diagnostic interpretation](../provenance/task-handover/continuation-timeout-diagnostics/README.md#whole-fixture-orchestration-guard-1-november-2026)
remain recorded. The precise delay cause is unknown. A prospective 30-second
test orchestration guard does not qualify the original five-second attempt or
change any product task budget. The deliberately injected timeout keeps its
five-second guard. Corrected-source checks and release packaging must be assessed
at their own revision; the installed results below remain separately scoped.

The correction passed 50 affected source/readiness checks on Python 3.11.9 and
34 continuation-host/diagnostic checks on Python 3.12.9. The latter used local
`aiohttp` 3.11.13 and `psutil` 7.0.0; it is not the hosted locked-dependency
environment. Both runs explicitly loaded this checkout and recorded actual
module origins. They are local CPU-fixture/source validation, separate from the
corrected head's hosted checks and all installed IQ3_S evidence.

A later original [Windows 3.11 job at `fbc78b9`](https://github.com/midhatn/adaptive-inference/actions/runs/41267272612/job/124732589702)
passed the continuation and injected-timeout checks, then failed a snapshot
test's final thread-liveness assertion after four-second joins. The log does
not identify which thread or operation was slow. The [prospective completion-guard change](../provenance/control-mailbox/README.md#snapshot-fixture-completion-guard-1-november-2026)
retains the original read barrier, 50-millisecond non-commit check, snapshot
content assertions and product SQLite settings. Its five existing tests passed
once in 0.554 seconds on Python 3.11.9, with explicit current-source imports,
both retained threads joined and parent exit 0. Independent source/evidence
review accepted this narrow correction; the original hosted attempt stays failed.

The `fbc78b9` workflows finished with 13 passes and the one snapshot failure.
The separate alpha head `1efe6cd4e9957fbb9627a43e5614a18062b7acb0` finished
with six successful jobs and one [Windows 3.11 cancellation](https://github.com/midhatn/adaptive-inference/actions/runs/41267498706/job/124733245107).
GitHub's check annotation confirms the cumulative 15-minute job limit. All
1,306 core tests passed in 813.388 seconds, and subsequent provenance/validation
steps passed through the demo. Cancellation interrupted the profiles command;
build and distribution checking never ran in that job. It remains canceled,
not a complete pass. No workflow was canceled or rerun by the coordinator.

Following the documented [GitHub job timeout control](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idtimeout-minutes),
the prospective Windows portable-job allowance becomes 30 minutes. The other
platforms and offline-source job retain 15 minutes. The same locked dependencies,
test commands, assertions, individual fixture guards and artifact checks remain
required. This is an outer CI scheduling allowance, not a product deadline or
proof of the slowdown's cause. The new head still needs its own complete hosted
result before merge or release.

The next alpha [Windows 3.11 job at `ebe0f1a`](https://github.com/midhatn/adaptive-inference/actions/runs/41268742104/job/124736929014)
failed the pending-reply fixture's two-second snapshot-entry wait after 551
tests in 315.436 seconds. Its log does not establish authority entry or the
delayed operation, and the intended ordering assertions were not reached.
The [one-method setup correction](../provenance/desktop-control-core/README.md#pending-reply-fixture-authority-entry-1-november-2026)
reuses the module's existing authority-entry event pattern before the unchanged
short read-entry wait. All response/held-read/completion limits, intent and
single-request assertions, runtime source and historical source bytes remain
unchanged. The existing 28 mailbox-runtime tests plus one retained-source check
passed in 4.914 seconds on Python 3.11.9 with every locked dependency version,
explicit current-checkout imports and parent exit 0. All 28 fixture cleanups
were observed complete; only the main thread remained. This is CPU fixture and
source evidence, not a new native-resource or model result. Independent review
accepted the bounded correction and its retained evidence. Original CI stays
failed; the correction still needs its own exact-head hosted checks.

Corrected source `6be262996a3e42851cdf3f31a46342cd235ceca9` passed all 14
original jobs ([push](https://github.com/midhatn/adaptive-inference/actions/runs/41269784559),
[PR](https://github.com/midhatn/adaptive-inference/actions/runs/41269789838)) before
[PR #25](https://github.com/midhatn/adaptive-inference/pull/25) merged. Alpha
`d5837f9f44dbcf7af3c28149dad0945bc6002f50` passed all seven original
[push jobs](https://github.com/midhatn/adaptive-inference/actions/runs/41269982741).

Its subsequent [Windows 3.11 PR job](https://github.com/midhatn/adaptive-inference/actions/runs/41270791467/job/124742964115)
failed an injected-timeout diagnostic: selected-child exit 124 replaced the
required normal Stop exit 4. The intended five-second timeout was observed;
the selected child lived approximately 15.187 seconds before its emergency
watchdog ended it. Both children joined without parent cleanup kills. Saved
cooperative-cleanup fields precede final owner release and normal exit, so they
do not qualify this failed attempt. The precise final delay remains unknown.

The [prospective selected-child guard correction](../provenance/task-handover/continuation-timeout-diagnostics/README.md#selected-cpu-child-emergency-guard-1-november-2026)
passed 48 existing host, timeout-diagnostic and source-lineage checks once in
48.627 seconds on full Python 3.11.9 with every locked dependency version and
explicit checkout imports. All 42 retained children joined; the sole forced
cleanup belonged to the existing deliberately injected setup-failure test.
Both held diagnostics retained their five-second timeout, required exits
`[5, 4]` and no cleanup kill. The parent exited 0 and only the main thread
remained. The host fixture's explanatory comment has an identical AST and uses
the existing exact byte projection; historical archives and runtime/model
settings are unchanged. Corrected-head hosted integration remains required.

### Refused TCP connection fixture on macOS

The original alpha `70dc1cdf1225b501e27199887ec47e1d66d28f90`
[macOS 3.12 job](https://github.com/midhatn/adaptive-inference/actions/runs/41272546653/job/124748107031)
failed the deliberately refused-connection test with `ConnectionResetError`
from the client's stream read. It had run 766 tests in 60.354 seconds, with
37 platform skips. The test had occupied the only transport slot, sent a request
on another connection and expected empty EOF. Its later ownership and next-request
assertions were not reached; the original outcome remains failed.

The listener closes and reaps refused streams without reading their payload.
[RFC 9293 section 3.6.1](https://www.rfc-editor.org/rfc/rfc9293.html#section-3.6.1)
allows reset behavior when closing with unread received data, and
[CPython 3.12.10 streams](https://github.com/python/cpython/blob/v3.12.10/Lib/asyncio/streams.py)
propagate connection-loss errors to the reader. This supports a test portability
correction; the log does not establish the exact packet timing. Only the first,
intentionally refused exchange accepts `ConnectionResetError` as an alternative
to empty EOF. The shared exchange helper and second successful request remain
strict. Record reaping, refusal count, held-connection count, retained joins,
closed sockets, no remaining tasks and all timeouts stay required. No runtime,
source-projection or historical-archive changes are needed.

All 21 existing listener tests passed once in 3.224 seconds on full Python
3.11.9 with locked dependencies and explicit checkout imports. All 21 fixture
teardowns completed; all 20 tracked socket observations were closed, with no
pending tasks and only the main thread remaining. The actual test parent joined
with exit 0. This is local socket-fixture evidence; the corrected candidate's
own macOS CI remains required before release.

## NPU research integration

[PR #26](https://github.com/midhatn/adaptive-inference/pull/26) merged at
`46ecac6012c129601091b647d9f66abe05c3bd84` after all 14 original jobs passed for
reviewed head `aaabfd83f4ab7e52e162a3f1f8caa1ffd4d591e3`
([push](https://github.com/midhatn/adaptive-inference/actions/runs/41271397879),
[PR](https://github.com/midhatn/adaptive-inference/actions/runs/41271400923)).
Its final delta contains five documentation/data/manifest files; the newer main
runtime, tests and source mappings were preserved. Ten existing distribution
checks passed locally, followed by an isolated source/wheel build and verification
of 1,191 source files and 61 runtime modules at version 0.3.0. Those package
identities belong to the PR #26 revision, separately from the alpha below.

The [qualification guide](npu-qualification.md) and [measurement record](measurements/phoenix-lfm-drafter-20261029.json)
retain the limited teacher-forced Phoenix NPU diagnostic and its unqualified
quality, acceptance and complete-task claims. This contribution enables no NPU
backend and proves no IQ3_S or agent speedup. Integrating it into the alpha
changed no runtime or test bytes; that combined release still requires its own
hosted checks and final source archive.

## Windows reference alpha packaging

The `0.4.0a1` candidate changes the package version and delivery documentation.
Its only runtime-source difference from the immediate development predecessor
is the `__version__` assignment. The existing source view declares that exact
change while retaining the original 60-module physical source record and
rejecting unknown changes. Forty-three affected source-lineage tests passed
before integration of the separate test-guard correction; final combined checks
and hosted CI remain distinct gates.

After combining the release-version and original whole-fixture guard changes,
all 43 affected lineage tests passed again in 53.723 seconds on Python 3.11.9.
This predates the selected-child watchdog correction above and is historical
evidence for that earlier source view. The actual source, helper and test
origins were recorded, and the captured runtime/test/source-map hashes remained
unchanged during that run. The later host-comment and source-view changes use
the separate 48-check result above; the old 43-check source hashes are not
claimed to match the new candidate. Hosted checks and complete release-archive
verification remain separate.

A new isolated Python 3.11.9 environment, without inherited site packages,
installed the locked dependencies and regular candidate wheel. The existing
wheel verifier and installed-package check agreed on all 61 module hashes and
the version metadata. An actual installed `prepare-task` command preserved the
supplied objective, copied input and original task budget through the existing
TaskSpec validation. Its output retained `not_checked` semantic status. No
worker, GUI or model was launched. Independent source/package review accepted
this bounded result.

The candidate wheel SHA-256 is
`953da66c0dc0840b0eddf5d6d66e158a628a67e5f29540af35b421bb45557fa9`.
It is a new packaging identity, not another physical case17 or launcher test.
Use the actual release state and attached source/checksum records when
downloading; this entry does not assert that the prerelease has been published.

## Supported desktop setup helper

**1 November 2026:** the [setup and launch helpers](../examples/desktop/README.md)
generate the existing deployment profile and a reusable Windows command from
already installed components. They reuse the task picker and controller without
changing the runtime wheel, task budgets, model assets or quality settings.

Five focused checks passed on Windows/Python 3.11.9. They cover generated profile
contents, existing-contract rejection before output, cancellation and forwarding,
picker cleanup, and the actual generated command executing an inert Python
stub. The first attempt's older global import and incorrectly quoted outer test
command remain recorded; the successful attempt explicitly imported the current
checkout and corrected that test invocation.

The setup command also ran successfully with the retained case17 installation.
It verified the existing host wheel, pinned Hermes interfaces and native owner's
files/dependencies/model metadata. Readback confirmed the selected components,
hashes, gateway settings and foreground policy matched that installation; only
the operator's backend revision label changed to the helper's generic label.
The copied launch script matched exactly and its run folder was empty. That
setup-only check launched no worker, model or GUI.

The first actual launcher attempt then stalled inside `tk_getOpenFile`, with
no targetable window and no run/task created. A read-only
[py-spy stack](https://github.com/benfred/py-spy#dump) identified the blocked call;
it did not establish its underlying cause. The exact owned test process was
terminated and its parent joined nonzero. That attempt remains failed.

The correction shows a small startup window and invokes the existing picker
from its **Choose task** button after entering Tk's event loop. A fresh installed
check displayed that window, selected the existing inventory specification and
inputs, and displayed the original objective with **Task paused**. One genuine
**Stop engine** click closed the controller. The actual parent joined with exit
0; terminal records confirmed zero provider calls, no native backend launch,
joined retained obligations, and closed GUI, listener and transport resources.
There was no Resume and the inventory task was not executed. UI automation's
unavailable nested element and closed-window refreshes were retained; observation
was refreshed rather than repeating a task control.

Five focused checks passed again for the changed visible-entry flow. This is a
bounded installed launcher/startup/Stop result on the existing deployment, not
new inference acceptance, measured desktop coexistence or reboot recovery.

The checked setup source has SHA-256
`e99f3ae9c235145b150e6136c485a002efa6229d763ba54ac826dc19508134c5`;
the launch source has SHA-256
`e23eebc34323c7fb45cd6a34e741f8ef75b365be76aaf8c47e488345d40bb8fd`.
Both are preserved in the repository and complete source archive. The
component tests are [directly reproducible](../tests/test_desktop_setup.py);
actual installation paths and model assets remain local prerequisites.

## Case17: complete foreground continuation and two-task handover

**1 November 2026: both original terminal audits passed for the same installed
IQ3_S run.** The primary recovery/handover audit passed all 99 checks. The
separate first-admitted-cycle foreground and saved-read lineage audit also
passed. Each audit ran once after both retained supervision processes joined;
earlier failed cases were neither replayed nor combined into this result.
Bounded independent terminal review accepted the combined scenario with no
blocking finding, checking the closed evidence and its source identities.

The service yielded during genuine document work, preserved the saved input
read and original task through its 900-second resource-wait expiry, and
continued after one explicit **Continue saved task**. The inventory output
matched the independent 23-unit oracle. **New task** selected a distinct welcome
task and session in the same retained controller; it completed with format-only
acceptance. One **Stop engine** produced normal shutdown and verified release
of the owned workers, windows, native services and connections. Six cumulative
provider calls produced two physical output writes. The original prompt,
history and inventory output remained preserved across the task handover.

Actual controls were one Resume for each task, one Continue, one New task and
one Stop, with no Pause or Retry. A file-picker value-setting attempt was
rejected by the UI automation helper and recovered through the visible filename
field. That unsuccessful input is retained; it did not repeat a task control.

The foreground record contains 25 genuine document actions, 24 wholly before
the expiry seal. The later action is preserved but excluded from preseal
coverage. The maximum adjacent start-to-next-end interval was 54.680872 seconds;
the final preseal tail was 37.453106 seconds. Fourteen intervals missed the
30-second operating target, but none violated the unchanged strict 60-second
coverage gate. The audit verified onset during the same first admitted cycle,
continuous foreground hold and causal saved-read lineage. This is not proof of
GPU preemption or a measurement of desktop responsiveness.

The actual parent joined with exit 0. The GET-only observer joined with exit 1
after three connection errors following shutdown, with the terminal result
already present: 1,618 valid responses in 1,621 samples. Cleanup is established
by the independent retained-process/resource checks, not by those connection
errors. No emergency termination or extra execution budget was used.

The installed runtime source remained
`7306a53085ddc31d53d2ba50e91975c80cfc0014`, with the same IQ3_S assets, 65,536
context, 10,923 output allowance, high reasoning and 8,192 reasoning-token budget.
The three executions retained 900 seconds each, the 2,700-second outer bound,
eight cumulative requests per logical task and the existing admission limits.
The reviewed checker correction used the producer's exact authorization-time
plus 900 calculation; it changed no runtime or acceptance budget. Its
[source and citations](../provenance/explicit-continuation/deadline-arithmetic/README.md)
remain separate from historical acceptance records.

| Retained record | SHA-256 |
| --- | --- |
| Terminal result | `122af7d5ebdf939d5c7ec5c178c09b2d56b5690106a5324ec2b2458d6c5be6dc` |
| Original primary audit | `6a0e6f14360a4aed403ab1efdbb946daf6c0f151162aad24bf4e3141aa81b4d0` |
| Original foreground/lineage audit | `8fa5059cb817e5ebd8228ead738bc36e8e388b2abba53d0f3dc75ba7b7431cc5` |
| Actual UI observations | `8be65e46288848c8f078a8ebe5e82f893958192b494a24239a34d72cbfc220e9` |
| Actual supervision joins | `9f57602d8c5342409de4233fb3b0724d23fdb8cef0b74ff7003d152397c06b26` |
| Corrected harness manifest | `75809e201f9b8b6595ea429f605f19b92ded944fb8b16527be4a9ba9ca5fc4f3` |
| Independent terminal review | `4c4d44b689a4fb01bc55c1450b457f54cfd05d1f1f27b8fdec462490c5847cd6` |

These hashes identify retained private evidence. The subsequent
[public acceptance package](../provenance/task-handover/acceptance/README.md)
preserves the sanitized result, fixed selectors, tested build/runtime map and
file-only replay. Actual replay and replay with all 33 inputs relocated produced
identical public result/manifest bytes. The relocated replay attempted no
database, process, network or shell calls and imported no runtime module.
The [fresh-run workflow](../examples/validation/task_handover/README.md)
preserves the exact harness/predicates and five narrowly reversible helper-path
adaptations. Seven focused source/fixture checks passed on Python 3.11.9 and
3.12.9; eight exporter checks passed on Python 3.11.9. Those checks are not
another model trial. Two exporter authoring refusals were retained: selecting a
binding digest from the wrong receipt field, and substituting a resolved path
for the model's original raw read argument. Both were corrected without changing
the original predicates; neither refused attempt created output.

The public source workflow still requires actual installation/deployment
records and external IQ3_S assets. It does not provide an automatic fresh-machine
installer or the private inputs for replay. The next practical delivery is a
usable installed reference using the existing host and task controls. Full M2,
computer restart, games/video coexistence, autonomous media quality and speedup
remain separate requirements. Cases14/15/16 below keep their recorded failures.

The checker/reporting head `f049342060b3ae8d04f237bf5632d2b9f459869d` passed all
14 hosted jobs on their original attempts: [PR run](https://github.com/midhatn/adaptive-inference/actions/runs/41257834524)
and [push run](https://github.com/midhatn/adaptive-inference/actions/runs/41257830828).
Those are source/CI results for that exact commit, separate from the installed
runtime identity and from later documentation commits.

The subsequent reporting-only head
`bd0abd7cee7a4589b13d89f6bee08e0a5f914b95` also passed all 14 original attempt-1
jobs: [PR run](https://github.com/midhatn/adaptive-inference/actions/runs/41260983340)
and [push run](https://github.com/midhatn/adaptive-inference/actions/runs/41260978937).
This is separate from validation of the later public workflow/exporter code.

## Safe resource-wait expiry and continuation development

The [resource-wait recovery extension](admission-wait-recovery.md) handles a
saved, undispatched request whose execution budget expires. Source and component
checks cover its exact checkpoint and control prefix, verified cleanup, explicit
continuation, repeated execution generations and preserved cumulative limits.
The predecessor keeps the complete old request; the continuation grant records
its digest, and the successor rebuilds through the supported saved-conversation
entry. A later error after
an operation starts still requires reconciliation.

The public [saved-history SDK check](../examples/validation/hermes_saved_history/README.md)
exercises the actual pinned Hermes conversation prologue, request builder and
middleware with a scripted terminal response and checked import origins. It is
not a full agent or model trial. The [source lineage](../provenance/task-handover/safe-admission-wait/README.md)
preserves the narrow predecessor inputs needed to reproduce earlier acceptance.

Hosted Linux/macOS checks on `0cacf969` exposed four fixture errors: a synthetic
900-second expiry was checked against the host performance counter. Python
documents that counter's [undefined reference point](https://docs.python.org/3.11/library/time.html#time.perf_counter).
The same four errors were reproduced locally with a simulated host clock of
100 seconds. The corrected fixture uses its existing synthetic clock for the
receipt check too. All 34 affected tests then passed on Python 3.11/3.12; an
additional long-host-clock run passed on 3.11. The added regression still rejects
pre-seal and nonfinite observations. Runtime code and expiry guards are unchanged;
the earlier hosted failures remain part of the history.

The following Windows Python 3.12 check on `24713ab3` failed while opening a
CPU-fixture readiness marker in setup. The bounded
[readiness correction](../provenance/task-handover/fixture-readiness/README.md)
retains the original child and time limits. Its deterministic denial reproduction
and actual Windows sharing-handle regression pass; all 50 focused Python 3.12
source/CPU-child checks passed without skips. The exact earlier fixture and
historical manifests remain preserved. This is a test-only change.
The first readiness publication, `c3d99c1`, then failed an older test-reader
identity check omitted from the focused selection. The follow-up preserves the
three dependent test sources and their exact assertions; all 69 lineage and
readiness cases pass on Python 3.12. The earlier focused review was insufficient
for that dependency, and its failure remains recorded in the readiness packet.

The completed checks at `9308707` were **13 successes and one failure**. The
[Windows Python 3.12 job](https://github.com/midhatn/adaptive-inference/actions/runs/40384008747/job/121787353059)
failed during the selected worker's initial Pause acknowledgement, before the
test's intentional result corruption. Its log lacks observation timestamps, so
the exact failed freshness clause remains unmeasured. A separate real CPU-worker
and SQLite reproduction aged one valid observation by two seconds; it produced
the same permanent continuation/database fault with unchanged source. The
[acknowledgement-read correction](admission-wait-recovery.md#delayed-acknowledgement-observations)
is runtime development, separate from the preceding fixture-only fixes. Its
regressions cover expired reads followed by fresh ones, unchanged intent and
cache on discard, deadlines, Stop, child exit, malformed state, actual SQL errors
and strict post-write behavior. The deterministic age injection is not a
measurement of the hosted delay or an installed model result.
The same reproduction passes against the two-module candidate: the selected
worker completes with no runtime faults, both children join without forced
termination, and the source stays unchanged. The focused group passes **48/48**
on each of Python 3.11 and 3.12: 17 new cases, 28 existing mailbox cases and three
existing host cases. Full assembled-source, package and installed gates remain
separate from those focused results.

The new wheel `e8dd65996661c470e0f4be8ad8d5eccea1e0674a3126c1e3d295e1f3ec2d89c7`
has now passed its actual isolated host/worker installation sequence: both
offline installs, both import audits, three installed SDK dispatcher cases,
three shared-clock comparisons, and native-input/resource checks. All seven
steps joined successfully. Independent review confirmed the exact installed
60-module map in both environments, unchanged SDK identities, signed driver
621.01 and preserved prior installations. Private gate SHA-256:
`a07b2b1ece6fb98f86e68a485eff9ca0668effa4190e839f23e3cf2ffc24a888`.
These installation checks do not execute the model task. The new recovery
harness separately passed 41 independently replayed component cases; that is
preparation evidence rather than an observed installed recovery outcome.
That wheel predates the acknowledgement-read correction. Its installation
receipts remain valid for that package and must not be reused for a changed one.

Installed IQ3_S qualification of this extension remains pending. These checks
do not establish native resource release, GUI behavior, physical reboot recovery,
performance, autonomous media completion or a pass for the failed trial below.

The acknowledgement-read successor uses wheel SHA-256
`18469c0cf967f391cbb23433e6496e48756645d8dfb880352936a336413857a4`.
All seven isolated installation steps and independent review passed for that
exact wheel. All fourteen hosted checks passed on source head
`5fd3d7a66590effa3b85d6bcf0d02c6b8f9b0c8c`, including the retry of a Windows job
that had exceeded its whole-job time limit. The original timeout remains a
separate unsuccessful attempt. These are preparation results for case07 below.

## Ordinary-task handover development

The installed two-task IQ3_S scenario remains unqualified. On 26 October 2026,
the candidate built from source head `841989abfcc442f9615a0d1390670a4de8e5c0bd`
used wheel SHA-256
`d2a10deb4a1eb6b911988357b2f8838dd62afe805402ace2367b3ed84b0b5e61`.
Its source tests, provenance checks, fourteen hosted checks and isolated
installation gates passed. The following real run, retained as case06, failed
the original 900-second task budget before completing inventory or selecting
the welcome task. Those earlier passes do not establish end-to-end completion.

One real model request and one inventory read completed, with no output write.
Of 895 valid external observations, 784 showed the engine parked and 720 reported
foreground activity; no controller fault was reported. These are sample counts,
not exact durations or desktop-responsiveness measurements. The original task,
session, three native-history messages, completed read and pending next request
survived, and both terminal databases passed integrity checks.

The worker returned `active / control_wait_deadline` through its generic failure
path. It did not produce a safe-expiry or service-stop receipt, and the shutdown
Pause remained unacknowledged. The product therefore correctly refused to claim
cooperative cleanup. Separate native evidence confirmed all nine retained native
process exits and listener release; the GUI and gateway listener also recorded
closure. The retained parent exited with code 1 after about 912 seconds without
an outer timeout or emergency termination. Both parent and observer were joined.
Observer connection loss alone is not cleanup evidence.

The unchanged acceptance auditor rejected `normal_parent`. An independent
fourteen-check diagnostic review confirmed this failure classification; it did
not pass the task. Two distinct Resume acknowledgements exist, while the root
record shows one successful automated Resume and an earlier rejected input.
The source of the second acknowledgement is unknown; no total physical-click
count is inferred. There is no second task, manual Stop, FP16 result or performance
claim. The installed pause-observation race did not appear in the recorded
exception chain, but this is not proof of absence of all races.

Private terminal result SHA-256:
`881a62f79e60ebe93d7a822a05886f44aee41bb0ea271a46aa83396cf37a7187`.
Independent failure-review SHA-256:
`c1e77836463bd623710f85077754e97a945365113ed4410aeb3bfc5db5823202`.
These identify retained evidence rather than a public reproducible acceptance
receipt. The [roadmap](../PLAN.md) records the safe-wait expiry lifecycle gap and
the separate foreground-coexistence work that this outcome prioritizes.

The next installed run, **case07**, also failed. Its first real IQ3_S request
completed, and foreground activity triggered admission closure and native drain.
The native owner then reported `TerminateProcess` error 5, six retained processes
and only five confirmed exits, although its visible active list was empty.
Server exit zero and an empty list did not satisfy complete release; the adapter
correctly refused it. The worker preserved its pending request and returned its
cooperative service-stop outcome, exit 4. It did not reach verified expiry exit 6,
explicit continuation, task acceptance or a second task.

The host's terminal retention-failure loop cannot retry cleanup or produce a
successful result. Root explicitly terminated that exact runner after checking
its creation identity, executable, command and parent, then confirmed exit using
the same retained handle. Its original supervisor observed runner exit 125. The separate
root receipt records external emergency termination; the supervisor's own
`emergency_termination_attempted=false` describes only its unused timeout handler.
It is not a clean Stop. Both test listeners and observed test processes were
absent afterward, which establishes containment rather than product release.
The external observer recorded 473 valid responses and three connection errors;
connection loss does not establish successful shutdown.

The exact kernel timing was not captured. The receipt is consistent with a
documented Windows exit race, and the [roadmap](../PLAN.md) now prioritizes a
bounded same-handle termination check. Neither error 5 nor PID absence may be
accepted as exit without that signal and complete retained-process accounting.
The original failed case and native source remain preserved; a changed owner
requires its own deployment identity and fresh installed qualification.

The [native-owner correction](../examples/validation/windows_handoff/native/README.md#termination-denial-during-exit)
passes 30 focused source checks on each of Python 3.11 and 3.12. Two independent
checks cover the shared cleanup deadline across handles and unchanged complete
release requirements. An additional Windows CPU-child probe uses actual retained
handles, job membership and waits, with only termination denial and release
coordination injected. The predecessor retains its error; the candidate signals
and collects every owned process. Both children exit normally and are joined.
The reviewer's first collector incorrectly assumed one owned process; Windows
also created a console host. That failed review attempt remains preserved, and
the fresh replay checks complete owned-descendant accounting. These results
qualify the narrow source behavior, not a fresh native-model release or full
task handover. Independent review SHA-256:
`9e3d3ecd621b3e9b74b0ea0c3d79a31df9c3dcd0bcf43e788f60534d0f32b1b1`.

Hosted CI at `fc84187c124b9fbed9e115cc88a713c941eabd21` subsequently caught an
omitted historical source selection in the older arithmetic/shutdown checks:
those checks still compared the newer native helper with an exact predecessor.
The [correction](../provenance/windows-handoff/termination-race-predecessor/README.md)
preserves both original readers and every original assertion, verifies current
and predecessor hashes for exactly two declared helpers, and keeps other inputs
current. The affected 11 arithmetic and nine shutdown tests, three new source
selection tests and 81 provenance checks pass on Python 3.11 and 3.12 (104 per
interpreter). Independent source review passed 15 checks. These local results
belong to `d07f1012f6ae736ab90d2c8e8ceeb09055c72396`; hosted checks on the
corrected commit remain a separate gate. The original failed CI is retained.

On 30 October, all 14 hosted checks passed for research-integration commit
`920c0a577321d20a2f3f77174a68df3627a97f3c`. Its source archive verified all 1,072
expected source files and its wheel verified all 60 runtime modules plus the
required notices. This new archive was not installed over the qualification
wheel. The preceding `d07f101` push run passed all seven jobs; its duplicate PR
run finished with six successful jobs and one cancelled Windows job. Those
outcomes are retained separately.

### V6 inventory completion and the missed recovery boundary

The fresh case08 used the repaired v6 owner and unchanged IQ3_S runtime. Its
inventory worker completed three actual provider requests, executed native
`read_file` and one physical `write_file`, and produced the independently checked
23-unit result. The original prompt and native history were preserved. The
worker returned zero and its retained process was joined.

The task completed before the intended foreground resource-wait boundary.
The operator performed one Resume and one Stop; no safe expiry, Continue or
second task occurred. The parent therefore returned one, the original auditor
refused `normal_parent`, and the whole result retains both
`qualification_case_passed=false` and `clean_stop=false`. Missing operator
observations were left missing. This is a failed recovery qualification, not a
replacement for the required two-task acceptance.

The component cleanup evidence is narrower and positive: normal native release
confirmed all five retained descendants and the separate owner handle exited,
with server exit zero. GUI, pipe, listener, transport and asynchronous obligations
were closed or joined; no emergency termination was required. A recorded error 5
belongs to `QueryFullProcessImageNameW` during identity capture, so it does not
prove that the new termination-denial branch executed.

Independent review passed 48 evidence-integrity checks across 383 source and
evidence identities, using the existing terminal task/native/artifact validators.
Review SHA-256:
`7e2616824e96ab28a4ab42444a28f184020da3618498c2c8773d6f676ff95592`.
The live status exposed neither successful native `read_file` nor the saved
undispatched request. Gateway completion was not treated as proof of either.
The [roadmap](../PLAN.md) revises the next experiment around an observable
in-flight boundary and immutable evidence afterward, without changing this
failed result or weakening task-progress, ownership and budget requirements.

### Foreground release and restoration with an unsuccessful timing test

Case09 retained the same installed wheel, IQ3_S quality and v6 native owner.
The original inventory task completed after native release and restoration:
three real provider requests, one native read, one native write and one physical
output write. The independent oracle accepted 23 units. Artifact SHA-256:
`f279173777ec0ddcbe467a5370337b8a4d4fa3c09c4c211e1740e8f1232a8e3e`.

The declared scenario required foreground activity during the first admitted
request, with open admission observed before the action and that same request
still active afterward. The trace contained 46 first-active observations, but
the action began about 9.11 seconds after the last of them. The latest complete
pre-action sample already showed the second request active and admission closed.
The post-action sample showed foreground-driven draining during that later
request. These observations do not satisfy either required onset condition.

The operator record also rounded a 64-bit Windows process-creation value while
transferring it through JavaScript. The immutable pre-Resume capture retained
the exact value and matched the actual retained GUI identity; the consumed UI
record remains inconsistent. This is a test-recording limitation, not evidence
of a changed runtime identity. Future binding transfers must preserve integers
through the existing [Python JSON reader/writer](https://docs.python.org/3.11/library/json.html).
[RFC8259](https://www.rfc-editor.org/rfc/rfc8259#section-6) explains the common
binary64 integer-interoperability limit that this Windows identity exceeds.

Both native owners released normally, confirming 7/7 and 8/8 lifetime descendant
exits. The final release separately retained six stop-time handles: its owner
and five then-active descendants. The first complete stop-time handle list was
not persisted, so that detail cannot be reconstructed. Worker, GUI, pipes,
listener, transport and asynchronous cleanup records support closure; there was
no emergency termination. No termination-denial branch coverage is established.

Independent review passed 60 integrity/component checks across 401 pinned files,
SHA-256 `720dfca7e4a962016097a0312e0e6b1ab6fc6936d0bf6c9e0d3e4b2256ddfb61`.
The separate native review is
`47b650e26c5aadb7d9de522d77b41711255b17e8f9bbd3426a05c7a3097c7977`.
No safe expiry, Continue or second task occurred. The original parent returned
one, the original auditor failed `normal_parent`, and both
`qualification_case_passed=false` and whole-trial `clean_stop=false` remain
unchanged. The supplemental auditor was not used as an alternative. These
component results do not qualify the full recovery workflow.

The next correction is limited to the operator procedure: promptly observe the
existing append-only GET trace, bound all UI text output, perform a fresh genuine
action, and copy complete identity records without integer rounding. Runtime,
quality, task acceptance, timing predicates and execution limits remain fixed.

For documentation/ledger head `e85b68147613f476bd89da834ec0939aa6391e51`, the
[push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41035632823)
passed all seven jobs. The [PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41035639711)
passed six; its Windows/Python 3.11 job exceeded the cumulative 15-minute job
limit during core test discovery, and later steps were skipped. The checkouts
have identical tree `1a52efe071dc59d1638c3924b36b03ad4e7d7a6a`. The successful
Windows job completed 1,258 core tests in 447.901 seconds and its remaining steps.
This is 13 successful jobs and one cancelled job, not 14 passes; the differing
duration is not diagnosed as an infrastructure-only failure.

### First-request foreground transition with an unsuccessful continuous hold

Case10 kept the same installed wheel, IQ3_S quality, native owner and execution
limits. Its bounded cue used only the existing append-only GET observer; the
operator then inspected a fresh screenshot and performed actual document input.
The trace records the same first request active with admission open before the
input, then active with admission closed for foreground activity and draining
afterward. It subsequently records that request complete and the engine parked.
This establishes the onset component, not the complete recovery scenario.

The interval from the second action's start through the third action's end took
**66.1093105 seconds**, exceeding
the unchanged strict `<60` condition. Trace samples also changed to foreground
recovery margin/dwell. Admission remained closed and no second request dispatched
during that gap, but continuous foreground hold was not established. The operator
returned to quiet recovery and allowed the original task to finish within its
existing budget, then used normal Stop once. There was no extra Resume, safe
expiry, Continue or second task.

The inventory oracle accepted **23 units**, three real requests, one native read,
one native write and one physical output write. Artifact SHA-256:
`48de85ae982b910b3f88139528b182c45fdce62c0e005428e0aea2d49c7d1af9`.
The Python recorder preserved the complete A binding exactly, including its
64-bit integer creation identity, while leaving all nonbinding action fields
unchanged. Its three recorded input hashes and output/backup hashes were checked.
B and expired-window transfer were not exercised by this failed attempt.

Both native owners released normally, confirming 10/10 and 7/7 lifetime
descendant exits. The final stop set separately retained the owner plus five
then-active descendants; two lifetime descendants had exited earlier. The first
complete stop-time handle list was not persisted. Worker, GUI and associated
cleanup records support closure without emergency termination; monitor joins
remain inferred from successful pinned close paths rather than separate raw
thread-join flags. No termination-denial branch coverage is established.

Independent review retained 60 component/integrity checks across 439 input
hashes, receipt SHA-256
`0664d15d8ef4e1128a475684e0a410159bb9a5e60fc2bebcbf268d6e09911516`.
The separate native review is
`1b268a113b8e02af7fbffb3b2860b3b25b34974022d6c8a7a8cdeeb5b49e0c95`.
The original parent returned one and its auditor failed `normal_parent`;
`qualification_case_passed=false` and whole-trial `clean_stop=false` remain
unchanged. The supplemental auditor was not run. Component evidence does not
convert the consumed case into a qualification pass.

The review also preserved a checker assumption and its narrow correction. The
native read used the exact absolute path of the bound 70-byte, four-line input.
An initial component assertion expected a literal relative path; its failed
receipt remains preserved. The successor review checked the exact bound path,
input hash, full returned content and native intent/result. It did not change
the original supplemental lineage rule, whose literal-relative-path predicate
remains unestablished. A future equivalence rule needs separate source review
before another case; matching content or basename alone is insufficient.

The preparation's 22 new synthetic helper tests and two additional independent
failure cases cover bounded observation and lossless recording. They are not
runtime qualification. The next operator correction uses existing QPC feedback
and a 30-second action target, deferring nonessential work outside the hold while
retaining the strict 60-second condition and genuine observed input. See the
[roadmap](../PLAN.md) for the remaining gates and citations.

### Resource waiting interrupted by the agent's inactivity watchdog

Case11 retained the same installed wheel, IQ3_S assets, quality settings and
execution limits. The first actual document action occurred while the first
request was active and admission was open. The next retained observation showed
that same request active with admission closed and the controller draining for
foreground activity. The request completed and the native engine parked.

There were 27 actual document actions. Their maximum adjacent start-to-next-end
interval was **38.4695074 seconds**, below the unchanged strict 60-second limit.
Some actions occurred after the worker failed but before the operator observed
the failure, and remain in the truthful record. No expiry seal exists, so this
does not establish the complete continuous hold through safe expiry.

Hermes's turn watchdog reported **611.1 seconds without activity**, last labelled
as starting the second API call. Its committed interruption caused the existing
guard to refuse further authority. The saved state and ledger contain one
request, one attempt, one admission and no deferrals; the admission-attempt limit
was not reached. The original task, exact 70-byte/four-line input read, three
native history rows and prepared second request remain saved. There was no
output write, task acceptance, Continue or second task. A one-shot readiness
check correctly refused the already-terminal case instead of creating an
expiry receipt.

One native lifetime released normally: **8/8 retained descendant exits**, plus
the separate retained owner. The final stop set had the owner and five then-live
descendants; three other descendants had exited earlier. GUI, pipe and listener
closure are supported by failure-containment receipts. The transport still
records `stop_failed`, and cooperative product Stop remains unconfirmed.
The parent and observer returned one; no timeout or emergency termination was
used. The original auditor ran once and failed `normal_parent`. The supplemental
audit was not run. **Qualification and whole-trial clean Stop remain false.**

Independent terminal review retained 762 component/integrity checks across 367
input hashes, receipt SHA-256
`623def7fcb5ac22ce179ab7f13c20937516a0edf44612638c3fbe527b5662099`.
Its separate native review retained 108 checks and 32 input hashes, SHA-256
`08a070a5b1b29314ecae11389581f0fda08250e6f3f0431c46b939dd50386e48`.
The A-only Python recording preserved the complete integer identity and all
nonbinding action fields. No expired-window or B observation was invented.

Source inspection explains the integration gap: the case11 guard reports an
acknowledged user Pause, while admission waiting performs health checks without
an activity stamp. The subsequent source correction reuses the existing coherent owned
wait observation and serialized activity guard before the original deadline.
It does not disable Hermes's watchdog or renew task authority. The inspected
[merged Hermes activity fix](https://github.com/NousResearch/hermes-agent/pull/131916)
supports reporting a previously invisible legitimate activity; it concerns MoA
streaming, not this adaptive wait. The [roadmap](../PLAN.md) records the required
focused, installation and fresh physical qualification gates. Case11 remains
consumed and failed regardless of any later correction.

### Admission-wait activity correction: source and SDK components

The correction changes only `desktop/hermes/pause_activity.py` in the runtime.
It derives a fresh coherent wait only for actual waiting/active demand and a
saved, undispatched request. It checks the exact checkpoint, request, native
history, owner and original deadline, then reads the SDK lease and current time
after potentially slow reads. Changed identity, interruption or cleanup
revocation prevents another activity stamp. The existing 15-second cadence and
900-second execution bound remain; no timer, automatic Resume or lease renewal
is added. Pause with newly arriving Resume/Cancel retains its normal control path.

Nineteen focused tests pass against the final source. A controlled-clock worker
case waits beyond 600 seconds and reaches the original 900-second safe expiry
with its request and completed read preserved, without another provider dispatch
or tool effect. Ten affected selected-worker tests also pass after their scripted
agent gained the existing SDK activity hook. The first regression run retained
124 successes and seven failures caused by that fixture omission; its original
candidate and failed output remain distinct from final-source results.

The optional [actual Hermes component check](../examples/validation/hermes_admission_activity/README.md)
passed all three cases on the pinned worker interpreter. Its healthy wait uses
the actual activity writer and watchdog for 60 activity stamps through execution
second 885, with no stamp at 900 or 901. An otherwise silent turn is actually
interrupted at 600 and its lease component deactivated; the guard cannot revive
it. A bounded contender exercises a reserved abort claim that verified owner
activity invalidates, then joins without publishing an interruption. Receipt
SHA-256: `5f3d1ec8468d8609f6fad269ec802f648f40ddc4ba69cdb41e65f51727221106`.
These are controlled-clock components with reduced SQLite and a scripted lease
row, not a complete agent, durable SDK heartbeat, physical-time benchmark or
installed IQ3_S recovery. The existing SDK dispatcher and saved-history checks
separately pass three and two cases against the changed source.

The existing source-preservation mechanism retains the complete previous module
and two original source-test readers; all 59 other runtime modules stay unchanged.
Fifty-four affected source/AST checks passed separately on Python 3.11.9 and
3.12.9. Independent review confirmed exact prior bytes and rejection of an unknown
input. Historical source assertions and manifests remain intact.

The complete source suite passed **1,282 tests with no failures or skips** on
Windows/Python 3.11.9 with all 15 locked dependency versions, in 329.279 seconds.
All **81 source-preservation tests** passed separately. The source receipt is
`114d361588e26c16e2c16ccaf3b1bb7b3a98b661c0c671e316e2d3ab9c44ff0e`;
the preservation receipt is
`6b234af37ce54751cf0694f67183a74a55b27efddbefcf804c92fceda780bf15`.
These test durations are validation timings, not inference performance results.

The preceding full run remains failed: 28 child-readiness identity failures and
one resulting cleanup-control failure. Its virtual-environment executable was a
Windows redirector that started a second process, whereas the fixtures require
the actual child to retain the launched PID. A bounded local probe and independent
review confirmed the mismatch. The corrected run used the full interpreter and
the same pinned libraries; all 1,084 source hashes, 1,282 test identities and
assertions were unchanged. No identity check was relaxed. This follows the
version-matched [CPython launcher behavior](https://github.com/python/cpython/blob/v3.11.9/PC/launcher.c#L755)
and its [multiprocessing treatment of the redirector](https://github.com/python/cpython/blob/v3.11.9/Lib/multiprocessing/popen_spawn_win32.py).

Fresh archive checks verify 1,084 source paths, all 60 runtime modules, wheel
RECORD hashes and license files. Publication then adds a narrow Git attribute
rule to preserve the tested SDK reference file exactly; an actual checkout with
`core.autocrlf=true` preserves its bytes. The roadmap and this evidence account
are updated after validation. These three metadata/documentation changes are
recorded separately from the unchanged tested program and are checked in the
final archive; behavioral suites are not repeated for them. Existing failed
runs and the first archive remain preserved. The fresh isolated installation
has since passed all eight steps and independent review. It checks both installed
environments, dispatcher and admission-activity SDK components, shared clocks,
native inputs and predecessor preservation. The physical results below do not
requalify case11 or establish general foreground performance.

### Current installed head and physical recovery checks

Exact source `7306a53085ddc31d53d2ba50e91975c80cfc0014` passed all **14 hosted
jobs**, seven each in the [PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41062578967)
and [push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41062565459),
on their original attempts. The twelve portable jobs reported 1,282 core tests
and 81 preservation tests, with explicit platform skips: 36 on Linux/macOS, one
on Windows/Python 3.12 and none on Windows/Python 3.11. The two source trees were
identical. Earlier failures and cancellations remain separate outcomes.

Wheel `50919bc2dd7c4cabdc661f57cab387d2df0eb999e3ca467a03852ed6ea15e33f`
passed the eight-step isolated installation. Independent gate
`c32e20a02463bb414497e9c6d697c220eaaa105a13c2f9a71c1a5f4844e22a1c`
binds the installed 60-module payload in both interpreters, dispatcher checks,
three actual SDK admission-activity cases, clocks, native inputs and predecessor
preservation. This establishes installed-component readiness, not a resource
reservation, physical task acceptance or a performance gain.

| Physical evidence | Observed result | Limit |
| --- | --- | --- |
| Case12 original task | Safe expiry, one Continue and the independently checked 23-unit inventory output; three cumulative model requests, one input read and one physical output write. | The old private checker required a completion-only prompt hash from the expired worker and raised `KeyError`, before recovery-acceptance publication, task B or user Stop. Whole qualification failed. |
| Corrected prompt-hash checker | Both workers retain model, quality, context, SDK and fixture checks; the successful worker retains the mandatory prompt digest. Independent original/selected prompt and metadata comparisons remain. All 44 focused tests passed with no skips, followed by independent source review. | Private harness correction only. Its initial fixture expectation error remains preserved; no runtime change, deadline extension or retroactive case12 pass. |
| Case13 task A | Actual controlled expiry and one Continue led to published safe-wait and inventory acceptance. The 23-unit output, original prompt, saved read and history remained exact after task B. Three cumulative requests and one physical output write. | This is the original-task recovery component, not a complete foreground/two-task qualification. |
| Case13 task B | A distinct task and session read the bound brief and wrote one 382-byte text output. Its worker and durable task record reported completion after three requests. | Format-only validation; no semantic-quality claim. The checker failed before publishing B acceptance or observing user Stop. |
| Case13 foreground and cleanup | Twenty real document actions were retained. Five native lifetimes recorded complete descendant release; both GUI endpoints, pipes, listeners and transports closed. | The 202.0352201-second action gap fails the strict 60-second rule. Both invocations joined with exit 1. Cleanup after failure is not normal user Stop; `qualification_case_passed` and `clean_stop` remain false. |

The case12 checker correction follows the published producer: its
[successful result](https://github.com/midhatn/adaptive-inference/blob/7306a53085ddc31d53d2ba50e91975c80cfc0014/src/adaptive_inference/desktop/hermes/run_recovery.py#L569)
contains the prompt digest, while its
[expiry result](https://github.com/midhatn/adaptive-inference/blob/7306a53085ddc31d53d2ba50e91975c80cfc0014/src/adaptive_inference/desktop/hermes/run_recovery.py#L633)
represents incomplete work. The initial added fixture expected a later refusal
than the existing durable-store validator actually produced. That failed test
attempt is preserved; the corrected regression checks the earlier refusal and
comparison with the independently retained prompt. The acceptance predicate
was unchanged between those test runs.

The case13 discrepancy was in the receipt reader. The
[producer](https://github.com/midhatn/adaptive-inference/blob/7306a53085ddc31d53d2ba50e91975c80cfc0014/src/adaptive_inference/desktop/hermes/recovery.py#L454)
writes UTF-8 JSON lines with unescaped Unicode. The checker omitted an encoding.
Python 3.11's [text-file default is locale-dependent](https://docs.python.org/3.11/library/functions.html#open),
and [PEP 597](https://peps.python.org/pep-0597/) describes this Windows portability
error. Independent decoding of the unchanged receipt as UTF-8 equals the durable
write exactly. Decoding those same bytes as `cp1252` reproduces the discrepancy
solely in two em dashes in the original text. IDs, path, fingerprint, result and
artifact hash match; this does not establish a duplicate or lost write. The
separate post-run host observation reports `cp1252`, but is not presented as a
historical in-process encoding measurement.

The fresh private checker changes only that reader to explicit UTF-8, retaining
strict decode failures and every content, identity and duplicate-write check.
All **47 focused tests passed on their first invocation**, with no failures,
errors or skips and unchanged tested source. The 44 existing tests remain; three
new tests exercise the actual reader on real UTF-8 receipt files under a
deterministic legacy-encoding default, reject malformed UTF-8, and retain
refusal of changed content, call/operation identities and duplicate receipts.
The fixture reuses the existing real SQLite recovery producer with its reduced
native-history fixture; this is not a full SDK or model test.

A separate read-only projection of the closed case13 B files reproduces the old
reader's refusal and confirms that the corrected reader recovers the actual
three requests, six native-history rows and one 382-byte write. The downstream
check reaches missing GUI-resume records after its preceding task, quality,
prompt, wire and artifact checks. Complete B transport and job-identity fields
were not persisted, so none were invented. This partial retrospective diagnosis
cannot publish the missing case13 acceptance or supply user Stop. Focused-test
receipt SHA-256:
`6a4da3af5d417e5301243e9516c1a24ce3dcde053128263b705bde33cfa60a3a`.

The original primary audit failed at `normal_parent`; the official foreground
supplement was not run. Independent evaluation of the unchanged onset predicate
rejects the retained activity gap. Neither issue is removed from case13.

The independent case13 review passed 471 evidence-integrity checks across 391
pinned files, SHA-256
`7760b9b325ab0258a6fd902d0a77f13eddf1e7c5044c7ee4e47664aae761b3cd`.
These identify retained private evidence, not a public reproducible acceptance
receipt. Case12's corresponding review is
`48578b0df4a4d712cf33c627fc329ba0ea0c0e8dc32468af7b5a52a44edcc4e2`.
The [roadmap](../PLAN.md) keeps a fresh complete qualification as the next live
gate. No physical reboot, general media-quality, arbitrary-engine or performance
claim follows from these results.

#### Case14: primary recovery/handover passed; foreground supplement failed

The fresh run used the same installed `7306a53` payload, V6 native owner, IQ3_S
assets and quality, with the reviewed UTF-8 checker. Its original 900-second
execution budget expired during a verified safe resource wait. An actual expired
screen was observed before one Continue. The inventory task then produced the
independently checked 23-unit result and published safe-wait and task-acceptance
records. A native task/file chooser admitted the separate welcome specification
and input directory; its new window was captured before one Resume. That task
published its own format-only acceptance. One user Stop completed normal cleanup.

The unchanged primary audit passed **99 checks**. Six cumulative provider calls
produced two physical writes, one per task. The original inventory prompt, read,
history, output and counters remained intact across continuation and task B;
the second task had separate task/session authority. The parent joined with exit
0 after 1,457.406 seconds, with no timeout or emergency termination. Three native
lifetimes accounted for 7/7, 6/6 and 6/6 descendants, and both GUI endpoints,
listeners, transports and all five retained preparation/worker processes closed.
The external observer joined with exit 1 after its expected three connection
errors following service closure; its 1,439 valid observations are not themselves
proof of cleanup. Retained owner evidence supplies that proof.

The additional first-inflight foreground audit nevertheless returned
`hold_not_preserved`. All audited hold rows kept admission closed, with no second
dispatch or reported backend uncertainty. Twelve early rows had a different
reason: eleven `foreground_recovery_margin` and one `foreground_recovery_dwell`,
instead of the predicate's required `foreground_activity`. The later parked
observations and normal task recovery do not erase this refusal. The lineage
stage after that failed predicate was not reached. Thus the product's recorded
`qualification_case_passed=true` belongs to the original primary audit;
**the combined foreground/recovery scenario is failed**.

The operator retained 55 actual document actions. Their maximum adjacent
start-to-next-end interval was 29.4707506 seconds; the last completed pre-seal
action began 7.6725251 seconds before sealing. Those pass the unchanged temporal
coverage requirement. The first record was standalone window activation, however,
and the first navigation key followed about 17 seconds later. All twelve reason
violations occurred before that key. A `foreground_activity` sample also returned
before the key's bracket, so the key is not presented as the proven sole cause of
the transition. Compact action notes and clocks were retained during the hold;
the structured captions were transcribed afterward from the displayed UI
observations, with that provenance declared and the original compact log kept.

Microsoft distinguishes [last session input](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getlastinputinfo)
from [foreground activation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow).
The latter documents focus and input routing, not a guarantee that activation
refreshes the input-event timestamp. [Keyboard/mouse input](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)
is a separate operation. These contracts and the retained action sequence support
a prospective procedure correction, not an independently measured historical
input age: the observer does not save raw input-age/CPU samples. The existing
policy keeps admission closed in both recovery states. No runtime or acceptance
rule is changed to turn this run into a pass.

The next first action will retain the full useful transition when activation is
needed: QPC before activation, activation and refresh, inspection of the actual
document, an immediate state-derived navigation input and refresh, then QPC after.
Both UI substeps and their latency remain explicit. Each input uses a separate
observed UI call; there is no automatic key loop. If latency misses the original
inflight request, the unchanged overlap check must still fail. The original
case14 records will not be regrouped, retried or reclassified.

Primary audit SHA-256:
`1e218b3f2c56c74d1fd5d1ee049ab46f6091babcb1f68ef7bad7f58f7ae3d569`.
Failed supplement SHA-256:
`640feeab44a1e700daf769bf1c0df18901473aaaa2d3408c86575253bd41fdf1`.
Independent terminal review passed 3,059 evidence-integrity and identity checks
across 2,866 pinned files, preserving the failed combined outcome. Its SHA-256 is
`330933877ab119086cf98a43621f5a9cb63bb4bbfa9912a40041bc126d3987b7`.
The review verifies the preserved compact action records and declared caption
provenance; it does not independently reconstruct unsaved screenshot contents.
These identify retained private evidence, not a public reproducible acceptance
release. The full foreground gate and sanitized reconstruction package remain
required before advancing the combined milestone.

For the preceding documentation-only head `ac5d5b9`, the
[PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41081619157)
passed all seven jobs, while the
[push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41081611814)
passed six and cancelled Windows/Python 3.12 at its cumulative 15-minute limit.
The cancelled job had passed its core and preservation suites and built packages;
the timeout interrupted archive reading. Its equivalent PR job passed on the same
source tree. This remains **13 successes and one cancellation**, without a retry;
it does not replace the separate 14 successful jobs for the installed source.

#### Case15: primary recovery passed; foreground coverage failed

On 1 November 2026, a fresh case used the same installed `7306a53` runtime,
V6 owner, IQ3_S assets, quality and original budgets. The unchanged primary audit
passed **99 checks**: safe admission-wait expiry, an observed saved-work screen,
one Continue, the original inventory acceptance, a separate welcome task and one
Stop. Six cumulative provider calls produced two physical writes. Inventory has
the independent 23-unit oracle; welcome remains format-only. The primary result
is bounded private evidence, not a complete foreground or public reproduction pass.

The actual parent joined with exit 0 after 1,458.437 seconds, without timeout or
emergency termination. The observer joined with exit 1 after three connection
errors following closure; it retained 1,442 valid status responses. The primary
owner audit verifies cleanup separately. A subsequent read-only process/listener
observation found no remaining owned runtime processes or qualification listeners.

The foreground supplement failed at **`real_activity_hold_gap`**. All 32 recorded
document actions finished before the wait was sealed, but action24's start to
action25's end spanned **63.3778490 seconds**, violating the unchanged strict
less-than-60-second requirement. Their individual brackets lasted 0.5465117 and
0.5281718 seconds, with 62.3031655 seconds between them. Across 31 adjacent
intervals, the median was 22.0501411 seconds; four missed the 30-second operating
target and one failed the actual 60-second gate. The final pre-seal action began
18.5124573 seconds before sealing.

The first action now truthfully included activation, an inspected document
refresh, a meaningful navigation key and its refresh, spanning 7.6786183 seconds.
This does not prove that the onset correction qualified: the supplement stopped
at coverage before evaluating the later onset, continuous-hold and lineage
predicates. The original primary `qualification_case_passed` field does not
override the failed combined result. Case14's different failure remains unchanged.

The action record does not attribute the missed interval to reasoning, tools,
service scheduling or the runtime. Microsoft recommends [QPC for same-machine
elapsed intervals](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps),
and Python's [performance-counter contract](https://docs.python.org/3.11/library/time.html#time.perf_counter)
includes time elapsed during sleep. Neither guarantees an operator response deadline.
Keep the actual elapsed interval; do not subtract time or infer a product defect.

The next procedure review will reduce work between genuine observed actions:
retain short factual notes, defer polished analysis, and place required progress
messages after a completed action and before the next fresh observation. Assess
that operator path with bounded genuine work before another model trial. This
is a prospective feasibility step, not a measured fix. All predicates, models,
quality, time/request budgets and failed records remain intact; no automatic
input or synthetic activity is introduced.

Primary audit SHA-256:
`d5fc3f8cb51539cfc1b354f6276a5b79d6bf3b1e29714ed0b1d5bd7a881d8391`.
Failed supplement SHA-256:
`57e7593e3b8e33450809338b3fcd8e2cb7e310bf529fd0bb2f9236e21b0572b6`.
Foreground action record SHA-256:
`8b984335689292b9f92f04523a3f560854ee134f9d44c65bfe66dcdce03851c2`.
Independent terminal review passed 355 integrity/identity checks across 111
exact input pins, confirming the original inventory oracle, source identity and
retained cleanup while preserving the failed combined result. Review SHA-256:
`f542262d749bf5b54f26748cc6fc11ed22e8f8540e7ef9c86aee55bfac191829`.
These hashes identify retained private evidence. They do not make that private
run publicly reproducible or establish physical reboot, media quality, general
desktop responsiveness or a performance improvement.

Separately, development revision `33ae7f01c3deba44e6f11d2a546fdff26029b7ea`
passed all **14 original-attempt hosted jobs** in its
[PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41249549616)
and [push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41249544792).
All four Windows jobs reported 1,290 core tests and 81 provenance tests; Python
3.11 had no core skips and Python 3.12 had one. Both new timeout-diagnostic
regressions and the original successful-continuation test passed in all four.
Their archive checks verified 1,097 source files and 60 runtime modules. The PR
checkout and published package share tree `5140531a0a9187fe08de3c21a5617e91365e6d8d`.
This leaves installed `7306a53` unchanged and does not explain or erase the prior
`4d2f5a7` result of 13 successes and one actual timeout failure. Later reporting
commits require their own applicable checks; these CI results are exact-revision evidence.

#### Case16: original task completed; exact-duration checker failed

The next fresh run retained installed source `7306a53`, the V6 owner, IQ3_S
assets, quality and all original limits. It reached verified safe resource-wait
expiry, displayed the saved-work screen and received one Continue. The continued
inventory worker completed with the independently checked 23-unit result. The
private qualification checker then rejected `one_exact_wait_grant` before
publishing recovery acceptance or selecting the second task. There was no New
Task, Task B or user Stop. The original primary audit ran once and failed
`normal_parent`; the additive foreground audit was not run. **The whole case
remains failed**, including its `clean_stop` claim.

Closed-data diagnosis evaluated all fourteen conjuncts of the rejected grant
check. Thirteen passed. The sole failure was the assertion that subtracting the
stored authorization time from the stored deadline must equal exactly 900.
The runtime constructed its deadline by adding 900 to the authorization time;
that producer-form equality holds exactly in the saved grant. Binary floating
point subtraction instead yielded `900.0000000000018`, about 1.82 picoseconds
above 900. This is a checker arithmetic defect, not evidence of an added runtime
allowance. The stored predecessor, history, single grant and successor deadline
remained exact in the separate diagnosis.

Python documents that each floating-point operation can introduce rounding and
that reversing an operation need not recover the original value exactly.
The prospective correction checks the producer's addition identity, with finite
numeric timestamps and a deadline strictly after authorization. It keeps the
exact 900-second budget and all other identity, history, quality and request
checks. It adds no tolerance, clock conversion or budget extension. The
[deadline-arithmetic source record](../provenance/explicit-continuation/deadline-arithmetic/README.md)
preserves the original public checker and cites the existing producer and
[Python arithmetic contract](https://docs.python.org/3.11/tutorial/floatingpoint.html).
It cannot retroactively supply the missing second task, Stop or acceptance.

The corrected public example passed its existing aggregate wrapper on Python
3.11.9 and 3.12.9: 52 checks on each, comprising 45 existing checks and seven
focused regression/source-preservation checks. The prospective private
safe-wait checker passed 24 checks on each interpreter, comprising its 19
existing predicate cases and five deadline regressions. These use complete
synthetic fixtures; no model or installed runtime was changed or rerun. The
private successor is not an activated qualification harness. Independent review
cleared the correction and reporting; source preparation and the next functional
model run remain pending.

The closed foreground record contains 27 actual document actions. Its maximum
adjacent start-to-next-end interval was **48.813776 seconds**, with nine misses
of the 30-second operating target and no interval reaching the strict 60-second
boundary. The last completed preseal action began **8.759196 seconds** before
sealing. The first complete activation/inspection/navigation bracket lasted
**8.3366181 seconds**. A separate descriptive trace review found the same first
request active with open admission before that full bracket and foreground
draining afterward. All 749 subsequent preseal hold rows had closed admission,
`foreground_activity` and no pending request: 25 draining, seven releasing and
717 parked. These descriptive checks do not substitute for the unexecuted
additive audit or qualify the combined scenario.

The actual parent joined with exit 1 after **1,143.609 seconds**, without timeout
or emergency termination. The observer joined with exit 2 after 1,116 valid
responses and three connection errors; its terminal-path observation was still
false at its own endpoint. Independent cleanup review confirmed the retained
worker, GUI, listener, transport and two native-release records, including
5 + 9 descendant exits. A separate later availability observation found no
remaining test processes or listeners. Failure cleanup is not a normal user
Stop. The failed path did not retain the success-only final job enumeration or
all worker birth-identity rows; the review preserves those limits.

Independent terminal review confirmed the inventory oracle, three cumulative
provider calls (one before continuation and two afterward), one physical write,
the exact grant diagnosis and the failed overall outcome. It passed 322
evidence-consistency checks across 110 input pins; these are review checks, not
additional model trials. Receipt SHA-256:
`50d8839ae7c219ab350236146146162df9c5008521c4fd4ff57bbe9c7797667f`.
The separate cleanup-review receipt is
`e7098f6b85bb19b084deef13a50d709e040f2335e61ae16d02bb0d19cd2046a9`.
These hashes identify retained private evidence, not a public reproduction pass.

### CI diagnostics and isolated HTTP fixture validation

At documentation head `938a9a123c2b9ad3991a8863856650e601798cf4`, the
[PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41040556106)
passed all seven jobs; the [push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41040549390)
passed six and cancelled Windows/Python 3.11 at its cumulative 15-minute limit.
Both checkouts have tree `104a22c0dc9859172530e269d4aa586749935239`. The successful
Windows counterpart passed 1,258 core tests in 508.419 seconds and all remaining
checks. Cancellation interrupted AST copying during lineage verification, which
identifies the interruption location, not the cause of the accumulated delay.
Together with the preceding timeout at a different test, this warrants a bounded
duration investigation. It remains 13 successful checks and one cancellation,
with no runtime regression or infrastructure-only cause established by these
documentation changes.

At documentation head `d3bc4032753cf52db78a6ead6c5c0fa8d25e5e87`, the
[PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41046301890)
and [push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41046296284)
finished with **12 successful jobs and two cancellations**, both at the cumulative
15-minute limit. The push Windows/Python 3.11 job passed 1,258 core tests in
809.063 seconds before a later cancellation. The PR Windows/Python 3.12 job
logged `ERROR` for `test_clock_crosses_after_admitted_before_begin`; no final
traceback was retained in its log or inspected diagnostic artifact. That error
remains unexplained. The opposite-event counterparts passed, including 1,258
core tests in 426.573 seconds on Windows/Python 3.12. Both checkouts have tree
`0a86b0f12a487b04f5800ae48248203f4e684263`.

One focused local Python 3.12 control of that exact test passed in 0.354 seconds:
safe expiry preserved pending work with no second begin or transport call. It
uses a scripted SDK and actual worker/recovery control flow, not a model run.
This pass does not diagnose the hosted error or establish that all CI passed.

The subsequent workflow change adds only standard unittest `--failfast` to core
discovery. Passing runs retain the same collection and assertions. Failed runs
stop after the first failure/error; tests not reached must be recorded as not
executed. The matrix's `fail-fast: false`, timeout and always-run diagnostic upload remain
unchanged. CPython reports stored tracebacks after the current test and cleanup
return, so blocked cleanup or job termination can still prevent a report.
This is a diagnostic change, not a runtime correction or duration improvement.
See [Python 3.11](https://docs.python.org/3.11/library/unittest.html#command-line-options),
[Python 3.12](https://docs.python.org/3.12/library/unittest.html#command-line-options)
and the pinned [CPython runner](https://github.com/python/cpython/blob/v3.12.10/Lib/unittest/runner.py#L235).

At diagnostic-change head `39d2d90b291603113c3dd6b017681ca8367a8872`, the
[push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41050044491)
and [PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41050053294)
finished with **13 successful checks, one failure and no cancellations**. All
four Windows jobs passed. Both checkouts have tree
`3a5cb999528892c84a910c332cf093a6bf7e9e60`. The failed
[push macOS/Python 3.11 job](https://github.com/midhatn/adaptive-inference/actions/runs/41050044491/job/124043555978)
reported `AssertionError: unexpectedly None` in the disconnect/EOF test: its
owner snapshot was already None before the client response was closed. Fail-fast
preserved the traceback and exit 1 after 907 tests in 80.571 seconds, including
35 skips; remaining core tests were not executed and later steps were skipped.
The [matching PR job](https://github.com/midhatn/adaptive-inference/actions/runs/41050053294/job/124043585767)
passed that test; its core suite reported 1,258 tests in 146.390 seconds with
36 skips. This observed
diagnostic result does not explain the earlier `d3bc403` error or resolve
cumulative CI duration variability.

The subsequent [fixture-only correction](../tests/test_immediate_admission.py)
gives this deliberately event-held stream a separate bounded five-second read
timeout, asserts a non-None owner before closing, and releases its finish event
in `finally`. Ownership and post-EOF checks remain. Every other fixture test
keeps 50 milliseconds; the dedicated timeout method is unchanged. The
[Python Event contract](https://docs.python.org/3.11/library/asyncio-sync.html#asyncio.Event),
[aiohttp read-timeout contract](https://github.com/aio-libs/aiohttp/blob/v3.14.5/docs/client_reference.rst#L2235)
and [timer implementation](https://github.com/aio-libs/aiohttp/blob/v3.14.5/aiohttp/client_proto.py#L287)
support separating these scenarios. A competing 50-millisecond timeout remains
a hypothesis about the failed hosted execution; its gateway history was not
retained.

The two affected tests passed once each on local Python 3.11.9 with pinned
aiohttp 3.14.5 (0.684 seconds), and Python 3.12.9 with installed aiohttp 3.11.13
(0.655 seconds). The latter is an older-dependency compatibility control, not
dependency-equivalent CI validation. Test-file blob
`6235532acc1ac06209c75f733dbb7dc7d2f99e87` binds this correction. Actual session
timeouts were five seconds and 50 milliseconds respectively; timeout cases
still returned 502 with uncertain completion, no retry proof and one backend
call. Lifecycle checks observed the same owner before and after client close,
then one completion after explicit EOF without uncertainty. Their histories
recorded `client_disconnected=false`:
closing the client and yielding once does not prove that the server observed a
TCP disconnect. No runtime code, installed dependency or model was changed.
Fresh exact-head hosted CI remains a separate gate for this fixture correction.

At fixture-correction head `aec8d9070f1509268e7d9b3e9944c14c3f374e75`, the
[PR workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41054525936)
passed all seven jobs. The [push workflow](https://github.com/midhatn/adaptive-inference/actions/runs/41054518769)
passed five and cancelled both Windows jobs at the cumulative 15-minute limit:
**12 successes and two cancellations**. Both tested trees are
`9b1e2c51645f7b54dbe629f9e876e93f28e4fd8a`. Both affected HTTP tests logged `ok`
in all 12 portable jobs. The push Windows/Python 3.12 job completed 1,258 core
tests in 752.991 seconds with one supported-interpreter skip and individually
completed its later validation/build steps; its overall result nevertheless
remains cancelled. Push Windows/Python 3.11 has no completed core summary: it
was interrupted during a SQLite commit in task creation. That location does
not identify the cause of cumulative delay. The passing PR Windows counterparts
completed 1,258 tests in 674.558 and 680.898 seconds respectively. This validates
the fixture correction within those bounds; it does not qualify the separately
developed activity bridge or explain earlier unresolved failures.

## Explicit continuation after safe expiry

The [source-bound continuation record](../provenance/explicit-continuation/acceptance/README.md)
and [public result](../provenance/explicit-continuation/acceptance/result.json)
cover one installed Windows/Hermes/Strata IQ3_S task on 26 October 2026. One real
Resume and Pause led to safe expiry of the first 900-second execution. One
Continue in the same window granted another 900 seconds and requested Resume
through fresh acknowledgements. The original objective completed before the
successor budget ended; one Stop produced normal owned cleanup. No Retry was
used.

The three cumulative model requests are two before Continue and one after it.
The sealed predecessor and its history stayed immutable. The report remained
four rows, 17 units and 4,350 cents, with one physical file write. Model, context,
quality and the shared eight-request ceiling remained unchanged. The independent
terminal audit passed **70 checks**, binding **214 private inputs**, including
actual task/native history, request/effect files, UI observations, both retained
worker exits and native/window/control cleanup.

The qualified wheel SHA-256 is
`02010db139127855e4ec5a5542e1bda3c5f7dde12ea650fe9235181cef83ce66`,
with 57 runtime modules from source freeze
`73fbec145f95a7f97b60ba51dd8cbe737b3124b37c442417ac4acc69effe8906`.
The acceptance record binds source, package and actual installation gates.
Later documentation and evidence additions form a separate publication overlay;
they do not change the identity of that qualification wheel.

The external observer retained 1,147 valid status responses in 1,150 samples and
exited with code 1 after three connection errors following Stop. Its samples
establish observed service availability before and after Continue. They do not
establish cleanup or task completion; those follow from retained process/resource
proofs. UI times are operation brackets, not exact click timestamps or latency
measurements.

The final host component separately passed 295 supplied checks plus one
independent receipt-integrity case, and its qualification harness passed 37
synthetic/source-equivalence checks. Public export tests and custodian replay
are described in the acceptance record; they remain distinct from the actual
model trial. Earlier failed development and expiry evidence remains preserved.
This result does not complete M2, establish physical reboot recovery, qualify
arbitrary tasks/engines or broader foreground activity, or claim a performance
or precision improvement.

## Safe expiry of a paused task

The [paused-expiry acceptance record](../provenance/paused-budget-expiry/acceptance/README.md)
binds the corrected installed Windows/Strata/Hermes composition to one complete
IQ3_S trial. Two model requests produced one correct report write with no
validation rejections. One genuine Resume and one genuine Pause preceded the
original 900-second deadline. The verified Pause was observed 654.325 seconds
before that deadline; the execution seal followed the deadline by 0.174 seconds.
The saved report and native history remained unchanged, and the task stayed
pending and paused rather than being marked complete.

The same window displayed the saved-progress expiry message and kept Stop
available. There were 55 complete status-request intervals after verified expiry
and before the Stop timing bracket. One genuine Stop was followed by normal
runner, worker, GUI, listener and owned-native cleanup. The independent terminal
audit passed 46 checks. These observations establish availability in that interval,
not UI or network latency performance. The observer's three connection errors
after service closure remain inconclusive for cleanup; retained process and
resource evidence establishes cleanup separately.

The correction passed 104 focused checks on Python 3.11 and 3.12. Independent
review passed those 104 plus one worker-cleanup regression. The public
[Hermes dispatcher example](../examples/validation/hermes_pause_dispatch/README.md)
passed three cases through the pinned SDK, including the installed wheel on the
actual Python 3.14 worker. Those dispatcher checks use a reduced native-history
fixture and are separate from the live model trial. The failed clock-domain and
constructor-thread trials remain failed and preserved in the acceptance record.

This result does not qualify active or uncertain-work expiry, automatic budget
renewal, another task in the same host, broad foreground workloads, physical
reboot recovery or the complete M2 milestone.

## Installed Windows desktop composition

The [installed cold01/full01 receipt](../provenance/installed-desktop/acceptance/README.md)
binds one regular installed wheel and explicit Windows deployment to two
independently accepted cases. Cold Pause/Stop produced no model calls, native
launches or file effects and retained the unfinished paused task. The full case
made three actual IQ3_S requests, wrote the correct 4-row/17-unit/4,350-cent report
once, preserved its context across a safe retained-worker replacement, then
joined its worker, GUI, control connections and native owners normally. The
independent terminal audits passed 35 and 47 checks respectively.

The tested source passed 985 required software checks; its focused 348 product,
GUI and qualification cases are included in that total. An independent regular
wheel installation repeated those 348 cases outside the checkout. Twenty later
evidence-selection tests verify the new public receipt's refusal/privacy rules;
they are not additional live-model validation.

The full GUI's first Stop click did not register; the second produced normal
shutdown. This limitation remains explicit. Cold minimize/restore reused the
same window, without testing destroyed-window reopening or a physical reboot.
Both full readiness observations had GUI CPU below 0.05 cores, so this installed
case does not itself demonstrate the new policy's distinction above the old
threshold. The report had zero validator rejections and supplies no real-model
correction evidence. That historical build does not qualify pending-task expiry;
the later paused-expiry result above has its own source and evidence.
Pressure/foreign-foreground trials, arbitrary tasks and daily-use always-on
completion remain separate work.

## Persistent-controller portable components

The optional demand-aware handoff and runtime timing components, combined with
the corrected task store, passed **263 core software tests** on Windows/Python
3.11 in 28.733 seconds. The new coverage includes 23 demand-controller tests and
19 timing fixtures plus four independent timing probes. Native acknowledgements
and model replies are simulated in these cases; the timing tests exercise the
actual gateway, scheduler and local HTTP code.

The [controller contract](persistent-controller.md) separates restoration,
dispatch and idle release. The [timing contract](runtime-timing.md) retains the
existing learner per verified runtime and captures it at dispatch. Both are
opt-in; neither result is a latency improvement, a new model qualification or
completion of M2. Exact reviewed inputs and the accepted historical runtime are
[preserved locally](../provenance/persistent-desktop/README.md).

## Task-store verification correction

The [verification correction](task-store-verification.md) passed **217 core
software tests** on Windows/Python 3.11 in 23.991 seconds. This includes 17 new
SQLite/OS-lock regressions and four independent probes, each discovered once.
Independent review of the frozen component repeated its 75-test suite and all
four additional probes; runtime promotion is byte-exact. The
[source record](../provenance/task-store-verification/README.md) preserves its
earlier fixture failures and exact predecessors. The original unexplained
composed Windows failure is not attributed to this correction without proof.

These results cover storage behavior and existing portable contracts. They do
not qualify the new store inside a live persistent Hermes/controller workflow.
Linux/macOS validation is separately recorded by exact-head CI. Older readers
must be stopped and joined before upgrade; mixed-version access is unsupported.

## Complete foreground handoff and Hermes worker restart

The [controlled-11 receipt and reproduction guide](../provenance/windows-handoff/controlled-11/README.md) record one complete accepted workflow on Windows with the existing IQ3_S model, pinned Strata owner and installed Hermes SDK. Both arithmetic tasks passed independent integer checks on their first attempts. Real foreground interaction caused admission closure and verified backend release, a declared NVENC tool produced and decoded 90 frames, and the same model configuration was restored. Hermes preserved its accepted report and native history across a safe worker restart, then finished the original task without repeating the report write.

The two 45-second animation phases had full observed foreground coverage and p95 paint intervals of **17.4944 ms** and **18.6084 ms**, within the predeclared 25-ms budget. This measures GDI paint submission and host-message scheduling, not physical display or input latency. The earlier baseline and uncontrolled runs are historical numerical references with different native/runtime revisions. No causal performance improvement is established.

The final independent export validates the complete ordered transition history, no controller fault, closed admission, no active or pending request, no uncertain completion and confirmed owned-process cleanup. It retains the preceding run's recorded pass as **unaccepted** because that run ended with a controller fault and an incomplete pre-close ledger. Failed startup, missing interaction, wrong arithmetic and queued-provider watchdog outcomes remain identified separately; none contributes missing acceptance evidence to the successful run.

The agent's 780 durable wait observations span **81.375 seconds** during release and restoration following foreground demand. They begin 1.828 seconds after the second animation window ends; none overlaps that visible window. The first handoff independently confirms native release inside the first animation window, 7.375 seconds after its active response completes. The recorded sequence establishes safe waiting and continuation, not 81 seconds of simultaneous visible foreground work.

This establishes one bounded native composition and one same-boot installed-agent restart. It does not qualify a persistent service, physical reboot or power loss, arbitrary tools, games, video playback, other native engines, or real-model correction after a rejected answer. The receipt records actual wait durations; passing this run does not demonstrate waiting longer than the old 180-second watchdog. Model assets are metadata-bound, not fully content-hashed. The [source-bound receipt](../provenance/windows-handoff/controlled-11/result.json) is authoritative for exact fields and limits.

## Real Hermes file task on IQ3_S

The [sanitized receipt and three task artifacts](../provenance/hermes-iq3-s/README.md) record one accepted Windows task using the existing IQ3_S model, exact Hermes commit `14e1e43a23761b369641208e204365cd6cb9399d`, the canonical optional routing plugin and the released v0.2.0 gateway wheel. The parent read a four-row synthetic CSV and wrote a report. A host-created production child independently read the CSV and report, checked the arithmetic and wrote a verification. Independent acceptance recomputed **4 rows, 17 units and 4,350 cents**, including every per-item total.

All **six actual model requests** (three normal, three background) and **five native file operations** completed successfully. Public hooks supplied child classification; the prompt and harness did not inject a class. Both agents retained context 65,536, output allowance/reserve 10,923, high reasoning with 8,192 reasoning tokens, disabled speed projection and the declared PCIe fraction 0.37. Actual serialized requests and gateway history matched. Both phases stopped naturally. The task took 208.627 seconds; this is one observed duration, not a comparative performance result.

The task's owned child-process job was empty. The gateway ended with six completed requests, no active/pending work and no uncertain completion, then closed cleanly. The separate backend owner confirmed all seven retained process identities exited, with server exit code zero; both listening ports were absent afterward. Sampled minimum physical RAM was 10.870 GiB, commit headroom 32.602 GiB and VRAM 1,103.285 MiB. Sampling does not establish a continuous guarantee. Native source and model metadata were checked; the model weights were not fully content-hashed.

The [parameterized Windows reproduction runner](../examples/validation/hermes_tool_task/README.md) is a subsequent refactor. Its separate receipt covers twelve CPU boundary tests and six synthetic responses through the actual pinned Hermes SDK, including five native file operations. It has not been rerun against a model after parameterization. The original real receipt remains bound to the original runner hashes. No alternative inference model was used. Logs, assistant reasoning and private host records are excluded from the public export.

This proves a bounded serial file-tool workflow for this composition. The host chose the child, so it is not autonomous-delegation evidence. It does not establish foreground/game responsiveness, resource-lease handoff, idle-model reload, operating-system reboot recovery or every matrix target's native behavior.

## Generalized client and host integrations

The generalized-integration revision passed **110 core software tests**, **17 preservation checks** and **12 task-boundary checks** locally. The current handoff revision separately passes **174 core**, **64 native-owner/host**, **20 harness**, **11 foreground**, **17 preservation** and **12 task-boundary** tests locally. The source-bound SDK receipts below exercise real installed libraries or pinned original host code with simulated responses; none invokes an inference model.

| Check | Evidence and scope |
| --- | --- |
| LangGraph, CrewAI and retained AutoGen | [15 successful HTTP requests plus 6 refused overrides](../provenance/python-clients/README.md): normal/background text, streaming and strict tool-schema transport; selected model and separate gateway credentials preserved |
| Hermes public-hook plugin | [Pinned SDK tests](../integrations/hermes-plugin-tests/README.md): 41 current-SDK tests; 40 older-SDK passes and one explicitly unavailable cron-hook skip; separate admission checks |
| OpenClaw configuration | [Composer and exact host schema](../examples/agents/openclaw-config.md): supplied model, credential and fallback settings retained; schema evidence is not a full application run |
| Aider, Continue and Cline | [Preserved client transports](../provenance/client-config-transports/README.md): 2 Aider and 4 current plus 4 published JavaScript transport cases; Cline's missing reasoning-budget forwarding remains an explicit limitation |
| OpenHands | [26 configuration/transport cases](../integrations/openhands/README.md), including two actual released-gateway compositions with a fake backend; use the documented `litellm_proxy/` selector to preserve the declared request options |
| SGLang and Ollama | [6 client/gateway fixture cases](../integrations/openai-admission/README.md): executable shared admission guides, request/stream preservation and clear native-server limits |
| LM Studio | [SDK constructor regression](../provenance/lmstudio-baseurl/README.md): `baseUrl` fails type checking and leaves the default remote URL; `baseURL` selects the intended local endpoint, with no socket connections |

Independent review reproduced a real defect in the three Python factories: nested `extra_body.model` and authorization headers could override the selected identity. The shared option validator now refuses those before constructing/sending a client request, while preserving ordinary generation options, tool schemas and tracing. The six negative SDK checks attempted zero dispatches; all fifteen normal SDK cases still passed. Source hashes identify the corrected factories and validator.

The [upstream delivery ledger](upstream-delivery.md) records published proposal heads and outstanding contribution requirements. A submitted PR is not an accepted integration. Fixture coverage is not native qualification of SGLang, vLLM, Ollama, Apple hardware or any other unexecuted backend.

## Portable gateway release acceptance

At commit `e1d14978328d61267dcbda6fbaa55cdc882f3394`, all **45 gateway/profile/CLI tests plus 4 reconstruction-admission tests** passed in each of six GitHub CI jobs: Windows, Linux and macOS, with Python 3.11 and 3.12. Every job also ran the local HTTP demo, listed the eight engine profiles and built wheel/source distributions. [CI run and artifacts](https://github.com/midhatn/adaptive-inference/actions/runs/40038431587).

A separate fresh, non-editable wheel installation outside the checkout passed the installed `profiles`, `demo` and `doctor` commands on Windows. Its eleven Python module files matched the source, required license notices were included, and the source distribution included the reconstruction helpers. The demo's backend is simulated; the HTTP transport, queue and feedback paths are real. The demo proves equal-cost normal/background ordering and one rejected result followed by a caller-validated correction.

The same gateway source then completed **eight real Strata model requests**: four normal and four background. Full returned text was checked against the exact integer answer (`437` or `493`), all requests stopped naturally, and each class's fourth request used three earlier execution observations. The gateway ended with zero active/pending requests and no uncertain-completion state. The separately operated backend owner confirmed all six retained processes exited with server exit code zero. Exact source/model/settings, per-request timing, answers and counters are in the [sanitized receipt](../provenance/gateway-strata-2026-10-24.json); the [runnable check](../examples/validation/README.md) is included.

This is serial arithmetic and feedback engagement on one Windows/Strata composition. It does not establish comparative speed, prediction accuracy, installed-agent tasks, native priority or tool leases. Gateway scheduling metadata is consumed at the gateway; both classes share its queue. The backend owner remains separately operated predecessor software.

### Retained failure: idle backend reload

The first gateway attempt timed out before any model answer. Strata had unloaded after 60 seconds of idle time. A subsequent status observation reported `reload_footprint_unavailable`: the recorded requirement was 55,901,364,224 bytes free physical RAM, versus 50,850,979,840 available. The nonstreaming reload-admission path can wait without sending HTTP bytes until the gateway's 120-second read timeout. Direct no-model HTTP probes and request framing checks succeeded. This diagnosis combines observed backend state and code inspection; the original waiting thread's stack was not captured.

The accepted run started immediately after a fresh owned backend startup. It qualifies the ready-backend path, **not idle unload/reload recovery**. The gateway and old backend sources were unchanged between attempts. No generation was automatically retried; the operator restarted after inspecting the backend. Native lifecycle/admission coordination remains a tracked development stage in [PLAN.md](../PLAN.md).

## Portable resource/context additions

The post-v0.1.0 source adds the optional sustained-headroom admission policy and explicit context-budget planner. On Windows/Python 3.11, **75 software tests and 4 reconstruction-admission tests passed**, and wheel/source distributions built successfully. The [source-bound acceptance receipt](../provenance/portable-policies-acceptance.json) identifies the tested runtime and test files. This run includes the earlier 45 software tests; the 75 is a total, not 75 additional tests.

New checks exercise fresh/replayed/stale/invalid observations, pressure and recovery, idle sampling, unchanged HTTP request fields, active-owner preservation, cleanup, exact moving-margin compaction targets and CLI exit codes. A fault-injection review found that an already-failed sampler could prevent HTTP-client cleanup; the connection pool now closes in a `finally` block and the regression passes. The software checks use simulated headroom and loopback HTTP fixtures, not new GPU/model or foreground-interference measurements.

Source review also ran the pinned upstream policy and context-budget fixtures for the reused mechanisms. Source extraction setup failures were resolved by restoring exact dependency bytes. These checks do not qualify installed Strata companions, a real compiler/video handoff or the complete [always-on goal](always-on-controller.md).

## Durable task continuation

At `734fbe7`, the durable task store and resumable feedback runner passed **95 software tests in total**, plus the existing four reconstruction checks, across Windows, Linux and macOS on Python 3.11 and 3.12. [CI run](https://github.com/midhatn/adaptive-inference/actions/runs/40043584632). Every job also ran the demo and built wheel/source distributions. Twenty of the software tests cover task-store ownership, checkpoint transitions, the persistent feedback runner and its process-restart demonstration. An independent focused review reran the 18 store/runner tests successfully and found no blocking defect within the documented local-store contract.

The [sanitized restart receipt](../provenance/restart-survival-2026-10-24.json) binds the tested source hashes to a real process-termination exercise. A new worker retained the original task and rejected feedback, produced the accepted inventory total of 42 on the second attempt, and reopening the completed task invoked no callbacks. A competing live owner was refused. A separate worker died after one external delivery but before its acknowledgment; two fresh resumes stopped for reconciliation and did not repeat the delivery. All seven workers exited. Separate tests recovered an uncommitted SQLite rollback journal without accepting its interrupted changes.

The generation and tool callbacks are deterministic fixtures. This is process/disk-state evidence, not an installed-agent, operating-system reboot, physical power-loss or distributed exactly-once guarantee. The [host integration contract](task-survival.md) explains the remaining startup, identity and reconciliation work.

## Fresh source reconstruction

### Standalone source preservation in v0.2.0

The [offline reconstruction receipt](../provenance/offline-source-2026-10-24.json) records restoration from the bundled sources on Windows/Python 3.11.9. The gate disabled Git transports and Python socket access; its positive control confirmed that an HTTPS Git request was refused before networking. Restoration issued no fetch/clone commands and attempted no Python sockets.

The verifier checked every resulting tracked file and complete final tree: **4,785 Strata files, 3,608 llama.cpp files and 16,784 Hermes files**, totaling **25,177**. The preserved original baseline commits, source inventories, overlay hashes and expected final trees matched. Fifteen preservation/restore/guard tests passed, including corrupted or incomplete input refusal, raw bytes and file modes, original commit identity, existing-output preservation and repeatable bundle creation.

The [reference verifier](../third_party/reference-sources/verify.py) independently checks 13 original source/license/notice files in five groups. The [distribution check](../provenance/check_distribution.py) verifies that complete source archives include the current source, local bundles, manifests and notices, while runtime wheels contain the matching modules/licenses. CI runs these gates alongside the portable tests. No preserved upstream code, model or compiler is executed by the source restoration test.

Testing the built source archive in a deeper Windows directory exposed Git's default path-length limit during index refresh, despite intact source bytes. Restoration and independent verification now explicitly enable Git's long-path support. A real-Git regression restores a path longer than 260 characters and confirms the failure with that option disabled on Windows. The preservation suite now contains 16 checks; the earlier short-path receipt above remains unchanged.

Current development adds a seventeenth preservation check for exact receipt-bound fixture bytes, and a separate [current Hermes snapshot](../integrations/hermes/current-source/README.md). That snapshot restores all **20,897 tracked files** at the plugin/task SDK revision from the preserved baseline plus a checked 47,850,166-byte delta. Windows restoration passed with exact commit/tree identity and a clean checkout, while network-denial positive controls, existing-output refusal and missing-baseline refusal passed. It is separate from the original 25,177-file restoration and does not replace that baseline. CI also runs this additional restoration with network access denied.

### Earlier network-assisted reconstruction

On 24 October 2026, the included setup scripts fetched the pinned public GitHub commits into new empty locations and applied their checked overlays. All 88 expected Strata changed files and all 7 Hermes changed files matched SHA-256 hashes of the intended canonical Git content. Expected reconstructed trees and patch hashes are in [provenance/reconstruction.json](../provenance/reconstruction.json).

The reconstructed Strata source passed 54 CPU tests covering queue ordering, bounded cost estimation, real service/HTTP integration with fake engines, route delivery, preparation reservations and parking/seed feedback. The reconstructed Hermes source passed its 2 request-intent test methods, which exercise the canonical request-builder matrix. Four reconstruction admission tests passed: existing destination preservation, corrupt-patch refusal, fixed remote identity and path traversal refusal. These checks used Windows/Python 3.11.9 for Strata/setup and Python 3.14.7 for Hermes. They ran no model or new native build.

Reproduce these checks with the commands in each [integration README](../integrations). Test fixture throughput is not an inference benchmark. The hash-locked sources and scripts are public; dependencies and hardware remain separate prerequisites.

## Historical local prototype results

These are operator-observed, bounded results retained from the earlier workstation prototype. Raw runs include private machine state and are not redistributed. Public sanitized source and summaries permit code review and new reproduction, but the following numbers are not independently certified by the existence of this repository.

| Check | Observed result | Boundary |
| --- | --- | --- |
| Native Windows CUDA build at a69684f1 | 183 build steps; thirteen utility/protocol programs passed; all 1,638 retained process identities exited | CUDA 13.4 / MSVC 14.44, architecture 89; live-memory test used protocol-only mode, no model; not HIP/SYCL/Metal qualification |
| Mixed pending-request model check at 9eff | Active owner completed, then normal, then background; canceled pending request produced no generation; all 6 retained handles exited | Three short full-quality arithmetic requests; no throughput or task-quality improvement claim |
| Actual Hermes parent/production-child check | Two real production request-builder paths completed at declared quality; normal/background host intent reached the native service; all 14 retained handles exited | Sequential requests, explicit constructor budget; no leased-tool execution |
| Standalone core at c6b + exact Windows process-rights overlay | 8/8 arithmetic responses correct and naturally completed; eight timing observations; each class's fourth request used three earlier observations; all 8 retained handles exited, server exit0 | Persistent legacy Windows owner; not the new generic gateway; no comparative speed or prediction-accuracy claim |

The standalone check used the native binary SHA-256 `744205e4e024b5cbba19e4b560678ffe21e6899e59050929f7af51557f3c6198`, manifest `19a85d390981380b3ceeb021a885b25f415110174cedfb3dcdc0552cd0ab052b`, and a 23.9375 GiB startup cache selected from 41.956 GiB free effective RAM/commit. Minimum sampled headroom was 11.116 GiB physical RAM, 31.656 GiB commit and 1147.285 MiB VRAM. Sampling is not a continuous residency guarantee. The model/pack contents were metadata-bound, not fully content-hashed.

The quality baseline was IQ3_S/context 65,536, 10,923 total output cap, 8,192 reasoning tokens/high, CPU vision enabled, MTP/projection off. The arithmetic calls did not exercise vision. These figures establish functional execution and feedback engagement for that workload, not general reasoning quality, automatic hardware tuning or optimal scheduling.

## Failures retained and corrected

- Initial persistent startup omitted the server's required owner attestation and failed before model dispatch. The owner was corrected to bind a fresh private key to exact configuration and arguments; an actual mock-server parser/drain regression was added.
- The first timing-feedback attempt remained cold on its second equivalent request: parking injected a new seed between prediction and observation. c6b removes seed only from the copied latency identity, preserving native seeds/replay and all quality/runtime/route distinctions. The unchanged eight-request fixture subsequently passed.
- A fixed 42 GiB owner threshold refused startup at 41.594 GiB free RAM. The owner was corrected to reuse the existing cache policy before eager loading, preserving startup allowance and headroom. It then started with a smaller cache; the emergency guards were unchanged.

The c6b correction collected 225 CPU tests: 224 passed and one POSIX-only test was skipped on Windows; the final legacy owner's 17 CPU tests passed. These historical counts are distinct from the freshly reconstructed 54 + 2 + 4 checks above. Prior unsuccessful receipts were retained locally, not relabeled as successful runs.

## What is not established

No comparative latency/throughput win, broad task-quality improvement, arbitrary-tool recovery, visual browser interaction, GPU kernel preemption or general autonomous operation is claimed. The bounded native handoff above qualifies only its declared GPU tool and agent task. Exact reconstruction does not make a fresh native binary bit-identical across toolchains. The upstream branches and this standalone gateway are separate deliverables; review the tested revision and composition for each claim.

## Hosted positive idle-release wait (2 November 2026)

The original `bf26c3c` push workflow passed; its PR workflow failed one
Windows/Python 3.12 positive idle-release test. Thirteen of fourteen jobs,
eleven core suites and eleven distribution checks passed. The failed job
skipped distribution verification. The [source-bound record](../provenance/video-tool/hosted-idle-release-fixture-2026-11-02.json)
preserves the original failure and distinguishes it from the local diagnosis.

The test stopped waiting for a parked controller after three seconds while
the hosted log recorded slow synchronous drive turns. A controlled local
status-save delay reproduced that timeout. Giving only this positive test
wait thirty seconds let the same delayed case refresh its absent-demand
observation, respect the original idle grace, release exactly once and close
normally. That controlled delay is not a reconstruction of the original
hosted state or scheduling.

All 20 affected-module tests passed. Independent review checked 103 file-only
conditions and four manual scope points, with no findings. The general wait
helper, behavior assertions, 77 runtime modules, real SQLite/thread/persistence
operations and production freshness, idle and close limits are unchanged.
This fixture correction adds no release-latency or physical qualification;
the successor still requires its own original hosted results.
