# Adaptive Inference roadmap

**Updated: 11 December 2026. Status: living plan, with evidence-based completion gates.**

This is a **research-first implementation plan**. The destination and acceptance
standards guide the work; the proposed mechanisms and sequence remain revisable.
Before implementing a new approach, inspect existing work and use the findings
to choose or change the next step. After validation, update the plan again when
the result changes that decision. Follow the [planning loop](#how-the-roadmap-changes)
throughout the milestones, rather than treating this document as a fixed checklist.

## Destination

Make an always-on agent practical on an everyday computer. A person can browse,
play a game, watch video or work while the agent gives foreground activity
priority. The agent can also make room for a compiler, video tool or another
supported workload, then continue the original task. Closing an application or
restarting the computer should preserve the objective and completed work.

Always on means that the lightweight controller, task records and recovery
mechanisms remain available. The largest model may be unloaded. When resources
are insufficient, honest waiting is a correct outcome. Shared hardware cannot
promise unlimited background progress with literally zero contention.

The first objective is a functional, understandable system on one supported
composition. Better speed, broader hardware support and more sophisticated
prediction follow demonstrated needs. Corrective model iterations are normal;
a claimed completion still needs an independent acceptance check.

This repository is the canonical source for policy, contracts, adapters, tests,
evidence and citations. See the [always-on vision](docs/always-on-controller.md),
[integration contract](docs/integration-contract.md) and
[source-preservation contract](docs/source-of-truth.md).

### Engineering requirement for the active goal

Develop this project using current, evidence-based best practices for agent-led
software engineering. Apply the [collaboration workflow](docs/multi-agent-collaboration.md#engineering-practices)
throughout every milestone: research existing solutions, define a bounded user
result and acceptance criteria, implement a small reviewable change, run the
appropriate checks, obtain independent review where useful, integrate through
protected pull requests, and leave a reproducible handoff. Use observed failures
and review feedback to improve both the implementation and this plan.

Prefer a working end-to-end increment over speculative frameworks, optional
optimization or exhaustive outlier handling. Preserve failed evidence and
qualification standards; agent agreement alone is not validation. Revisit a
practice when new research or project evidence shows a better approach, keeping
the supporting citations and the reason for the change in this repository.

## Starting point

This snapshot distinguishes released work, development work and future goals.
A roadmap entry is not a qualification receipt.

| Area | Position at this revision |
| --- | --- |
| Released foundation | Version 0.4.0a1 is the supported Windows reference alpha, including task preparation and desktop setup on the portable gateway, durable task and source-preservation foundation. Later development changes do not alter its published assets. |
| Real task evidence | A recorded IQ3_S Hermes parent/child file workflow completed with independently checked artifacts. It does not establish foreground handoff or reboot recovery. |
| Native foreground and tool work | One complete source-bound Windows/IQ3_S workflow is accepted: real foreground interaction, verified release, checked GPU encode, restoration and clean shutdown. |
| Resource-aware agent waiting | Immediate admission and the pinned Hermes recovery adapter completed the same accepted workflow, with durable waiting following foreground interruption and one same-boot worker restart. |
| Desktop protection observation | A later qualification withheld model startup while a foreground game was active. That observation is not a gaming-performance benchmark or a completed qualification. |
| Integrated M4 development | Bounded IQ3_S compiler/video foreground handoffs and automatic worker recovery with an exact completed result retained by the surviving tool host are accepted at their recorded scopes. Active compiler interruption now passes an installed SDK gate with scripted provider/signals; the observer correction has component evidence. Their physical qualification remains open. |
| Restart development | Same-boot application close/reopen is accepted for the recorded tasks. The reboot-budget foundation is integrated, but the first actual reboot attempt expired before continuation; successful OS-reboot recovery remains open. |
| Linux/Colab `llama.cpp` runtime | Active default Linux/Colab engine (`LlamaCppLinuxAdapter`, `backend_kind="llamacpp"`, `ggml-org/llama.cpp` `b13171` / `88405c1af`, PRs #45–#47, #49–#53). Verified `real_end_to_end` and `installed_agent` across dual 16 GB CUDA Linux (4-pillar `always-on-controller` acceptance including 3-way A/B/C CUDA responsiveness, mid-tool PGID interruption, installed `Hermes v0.23.6` restart reconciliation + `v1.0.2` WAL check, authenticated `/control/*`, stale-telemetry fail-closed, and 3-cycle `SIGKILL` soak), Google Colab Tesla T4 (low-RAM hybrid + `cpp17-stdout.v1` + `nvenc-testclip.v1`), and Google Colab NVIDIA L4 (full INT8 `ComfyUI v0.47.4` `Turbo Q8_0` + 20-step 141f `MiniMax-H3` + `172.26 s` restore + full-budget CPU `mmproj` critique; mixed INT8 UNet / `nif0` `Q4_K_M` CLIP verified `+21.17 GiB` Phase-4 RAM relief with Phase-6 restore completion open). Historical Colab Strata `v0.2.28`/`v0.2.29` receipts and legacy `backend_kind="strata"` remain preserved separately. |
| Full always-on experience | Everyday Windows desktop browser/game/video qualification, multi-hour/full-day soak, physical OS reboot/power-cut recovery, native Windows `llama.cpp` adapter, passing visual/human-listened media quality, and native qualification of additional engines/agents remain development work. |

The [evidence ledger](docs/evidence.md) and its source-bound receipts define
accepted results. Development work earns a released capability only after its
own acceptance gate. Existing successful tests will be reused; failed and
interrupted runs will remain identified as such.

## Milestones and dependency order

**Active architectural direction — 11 December 2026 (`ggml-org/llama.cpp` master as default Linux/Colab engine):**
Following PR #44 (`b1c6abd74c0a`), merged PR #45 (`690ec54`: active managed tool-PGID exclusion, loopback `control_host` enforcement, operational `restore_disk_gib` separation, fail-closed T4/L4 suite pass gates, and `live_colab_e2e.py` handoff call-contract fixes), and merged PR #46 (`7e8e8f3`: `feat/llamacpp-hybrid-adapter`), active Linux/Colab development uses [`ggml-org/llama.cpp`](https://github.com/ggml-org/llama.cpp) (`LlamaCppLinuxAdapter`, default `backend_kind="llamacpp"` across `ColabProfile`, `ColabHost`, `cli.py`, and all six `examples/colab/` runners). Legacy `backend_kind="strata"`, the `0.4.0a1` Windows release, all 77 baseline predecessor modules, and all historical Strata receipts remain preserved and separately labeled.

- **Locked model & quality baseline unchanged:** `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`, `general.architecture=qwen4exp`, split 2-shard GGUF with `per_layer_token_embd.weight` PLE and `GGML_TYPE_Q2_0 = 42`, plus `mmproj-Qwen3.8-Flash-Next-BF16.gguf`), `65,536` context, `max_tokens=10923`, `q8_0` KV cache, `reasoning_effort="high"`, `reasoning_budget_tokens=8192` (`reasoning-budget = 8192` in the Router Mode INI; omitted from HTTP request bodies for `llamacpp` calls as required by `adapters.py`), `experimental_speed_projection=False`. No switch to `Qwen4-35B-A3B` and no CoS.
- **Verified hybrid GPU/CPU/RAM/SSD parity in `ggml-org/llama.cpp` `b13171` (`88405c1af`):** Upstream CUDA 12.8 prebuilt binaries run natively on Ubuntu 24.04 (GLIBC 2.39, Colab runtimes) and Ubuntu 26.04 Linux workstations with native `LLM_ARCH_QWEN4EXP` (`qwen4exp`), lazy-mapped PLE (`per_layer_token_embd`), and `GGML_TYPE_Q2_0`. `LlamaCppLinuxAdapter` enforces `-lm mmap|auto` (`--load-mode`), `-lzm on|auto` (`--lazy-mode`), `-ngl all`, `-cmoe` (`--cpu-moe`), `--moe-cache-mib` (`6144` T4 / `12288` L4), `--moe-cache-cpu-share`, `--cache-ram 0`, `--fit off`, `LLAMA_MOE_CACHE_DIRECT_IO=1` on low-RAM T4 (explicitly rejecting superseded `--mmap`/`--direct-io` flags), `--cache-type-k q8_0 --cache-type-v q8_0`, CPU vision projector (`--mmproj` + `mmproj-offload = false`), and deterministic Router Mode (`--models-preset`, `--models-max 1`, `--no-models-autoload`, `POST /models/load`, `POST /models/unload?wait=1` with defensive `GET /models` fallback poll) combined with `PosixJob` PGID containment on `stop()` and distinct verified `owner_id` on restore. Tier-1 elastic VRAM shrink fails closed (`LlamaCppUnsupportedOperationError`) because `llama-server` releases VRAM only on full Tier-2 unload/park.
- **Verified `real_end_to_end` Linux workstation receipt (`evidence_tier="real_end_to_end"`, PR #46 `00ced0b`, dual 16 GB CUDA Linux workstation, locked `IQ3_S` + CPU `mmproj`, `65536` ctx, `q8_0` KV, `max_tokens=10923`, `reasoning_effort="high"`, `reasoning-budget=8192` in INI):**
  - Warm `ColabHost` + `LlamaCppLinuxAdapter` start: `3.97 s`; Tier-1 shrink refused fail-closed (`LlamaCppUnsupportedOperationError`).
  - Gateway `/v1/chat/completions` text: HTTP `200`, `finish_reason="stop"`, `8.18 s` (`~18.3 tok/s` decode).
  - Gateway `/v1/chat/completions` CPU `mmproj` 2-image vision (`reasoning_budget_tokens` omitted from HTTP body): HTTP `200`, `finish_reason="stop"`, `5.86 s` (`~20.7 tok/s` decode).
  - `cpp17-stdout.v1` tool handoff → Tier-2 router unload/park → CMake/g++/CTest build & exact SHA-256 verification (`3.36 s`) → auto-restore (`4.00 s`) with distinct verified `owner_id`.
  - Clean `host.close()`: `0` compute PIDs remaining, full VRAM reclaimed.
  - **Dual 16 GB CUDA Linux workstation M2/M3/M5/M6 priority & 3-cycle fault-injected soak (`evidence_tier="real_end_to_end"`, `fb00583`):**
    - Live `/v1` vs `/background/v1` admission under real `IQ3_S` generation completed in strict priority order (`["interactive", "background"]`, both HTTP `200`, total `8.48 s`).
    - Three consecutive real `SIGKILL` crashes of the live `llama-server` router PID auto-recovered across **4 distinct verified `owner_id` lifecycles** (`65.5–65.9 s` each, matching `60 s` `input_hold_s` + `1.5 s` recovery + `~4 s` warm load) with **zero VRAM drift** (`11,283.0 / 10,887.0 MiB` on every cycle), HTTP `200` completions (`6.09 s` each), atomic `TaskStore` snapshot restore preserving `adaptive_inference.demand.v1`, and clean close (`0` compute PIDs, `16,144.1 MiB` free/GPU).
- **Verified `real_end_to_end` Google Colab Tesla T4 (`15 GiB` VRAM, `11.53 GiB` free RAM, Ubuntu 24.04 GLIBC 2.39, `ggml-org/llama.cpp b13171`, `IQ3_S` + CPU `mmproj`, `65,536` ctx, `q8_0` KV, `max_tokens=10923`, `reasoning_effort="high"`):**
  - Low-RAM `-lm mmap -lzm on -ngl all -cmoe --moe-cache-mib 5120 --cache-ram 0 --fit off` + `LLAMA_MOE_CACHE_DIRECT_IO=1` (`v6`, `2,051.76 s`): `348.61 s` cold load using **`2.05 GiB` RAM** (`9.485 GiB` free, `11,812 MiB` VRAM used); fail-closed Tier-1 shrink refusal; live `/v1/chat/completions` HTTP `200` `finish_reason="stop"` (`0.529 tok/s` decode, `425.44 s`); live external `h264_nvenc` + CPU contention → Tier-2 park → hysteresis auto-resume (`321.54 s`, distinct `owner2`, `9.853 GiB` free RAM); tool-handoff Tier-2 park + auto-restore (`257.93 s`, distinct `owner3`); honest T4 Q8 MiniMax-H3 refusal (`waiting_reason="insufficient_resources"`, `quant_downgrade_permitted=false`); atomic snapshot sync/restore; clean close (`14,912.69 MiB` free VRAM = 100% baseline, `0` compute PIDs).
  - Focused live T4 tool verification on `main` (`fb00583`, `18.41 s`, exit 0): `nvenc-testclip.v1` with PR #50's sanitized `build_linux_nvenc_env()` (`h264_nvenc`, `1280×720`, `90` frames, `4.28x`) and `cpp17-stdout.v1` (`stdout_sha256: 0ea4bc14...`) both passed and verified under `ColabHost`. Earlier incomplete attempts (`v1`–`v5` harness/timeout checks and `v6` stripped-env NVENC failure) are retained verbatim in `docs/evidence.md`.
- **Verified `real_end_to_end` Google Colab NVIDIA L4 (`22.6 GiB` VRAM, `51.23 GiB` free RAM, Ubuntu 24.04 GLIBC 2.39, `ggml-org/llama.cpp b13171` + `ComfyUI v0.47.4`, `fb00583`, `2,614.93 s`, exit 0, all 8 phases passed):**
  - Auto-selected `-lm mmap -lzm on` + `direct_io_moe_cache=True` (`LLAMA_MOE_CACHE_DIRECT_IO=1`, `--moe-cache-mib 12288`) because the `84 GiB` GGUF exceeds `80%` of `52 GiB` container RAM (eliminating the cgroup v2 `memory full avg10 >= 10.0` restore-thrashing retained verbatim from `v2` & `v3`):
    - Phase 1: `IQ3_S` + CPU `mmproj` load `167.56 s` (`49.61 GiB` free RAM, `19,112.9 MiB` VRAM used).
    - Phase 2: Tier-2 Router Mode park `5.03 s` (`22,563.1 MiB` free VRAM, `51.23 GiB` free RAM).
    - Phase 3: `ComfyUI v0.47.4` `Turbo Q8_0` `1024×576` (`68.39 s`, min `41.53 GiB` RAM, peak `16,234.9 MiB` VRAM).
    - Phase 4: `ComfyUI v0.47.4` 20-step `MiniMax-H3 Ref2VA` 141-frame `960×544` `24 fps` `5.875 s` (`1,113.71 s`, min `1.169 GiB` RAM, peak `22,780.9 MiB` VRAM).
    - Phase 5: Clean ComfyUI stop (`22,563.1 MiB` free VRAM).
    - Phase 6: **One-shot zero-PSI `IQ3_S` auto-restore in `172.26 s`** with distinct verified `owner_id`.
    - Phase 7: Full-budget (`max_tokens=10923`, `reasoning_effort="high"`) 2-image CPU `mmproj` vision critique of the `Turbo Q8_0` still and 6-frame `MiniMax-H3` contact sheet returned HTTP `200` (`434.05 s`, `2,261` completion / `3,737` total tokens, identifying frame-level livery preservation vs. logo/helmet/wheel/motion-blur defects).
    - Step 4 & Phase 8: MP4 + technical audio validation passed (`960×544`, `141` frames, `24.0 fps`, `5.875 s`, `-19.19 dBFS` RMS, `0.0417 s` A/V onset delta; semantic audio honestly marked `incomplete` with `vision_cannot_substitute_for_audio=true`); `host.close()` confirmed `cleanup_confirmed=true`, `0` remaining PGID/cgroup PIDs, and `controller_fault=null`.
- **PR sequence & remaining phases:**
  1. *PR #45 (`690ec54`, **merged**):* Engine-agnostic managed tool-PGID exclusion, loopback `control_host` enforcement, operational vs. fresh-install `restore_disk_gib`, fail-closed T4/L4 suite pass gates, and `live_colab_e2e.py` handoff fixes.
  2. *PR #46 (`7e8e8f3`, **merged**):* `LlamaCppLinuxAdapter` as default Linux/Colab engine across `ColabProfile`/`ColabHost`/`cli.py`/all 6 `examples/colab/` runners, live-hardware hardening (`owned_pgids()` liveness pruning, `LinuxActivityReader` interactive `/v1` external-idle preservation, `LinuxExecutable.from_path()`), and `real_end_to_end` dual 16 GB CUDA workstation verification.
  3. *PR #47 (`c1b6fea`, **merged**):* Migrated active Linux/Colab documentation (`PLAN.md`, `README.md`, `examples/colab/README.md`) from Strata to `ggml-org/llama.cpp` master while preserving all historical Strata receipts, model locks, freshness records, and evidence tiers.
  4. *PR #49 (`83185f1`, **merged**, supersedes #48):* Registered durable demand + `profile.restore_requirements` + `upstream_read_timeout_s=900.0` in `live_colab_e2e.py` and added zero-weakening cold-mmap `memory_full_avg10` restore PSI ergonomics during `ColabHost.adapter_restoring_active()`.
  5. *PR #50 (`fb00583`, **merged**):* Added `LlamaCppLaunchSpec.direct_io_moe_cache` (`LLAMA_MOE_CACHE_DIRECT_IO=1`) with automatic `-lm mmap -lzm on` activation in `setup_colab.py` whenever model GGUF size ≥ 80% of container RAM (fixing Colab L4 Phase 6 restore PSI thrashing while preserving `-lm auto` on ≥120 GiB hosts), added sanitized `build_linux_nvenc_env()` + `VIDEO_SCHEMA` wiring in `live_colab_e2e.py`, and normalized Python 3.13+ `ast.dump(..., show_empty=True)` in `tests/colab_linux_lineage.py` (verified `6/6` on Python 3.14 without touching pinned `tests/ast_preservation.py`).
  6. *Remaining open follow-ups:* L4 `MiniMax-H3` GGUF `Q4_K_M` RAM-relief evaluation (once `city96/ComfyUI-GGUF` PRs `#481`/`#492`/`#493` merge or via `molbal/ComfyUI-GGUF` `35da9968d8ee`), visual quality iteration on `MiniMax-H3` 141-frame output + independent human audio listening (`replaces_human_listening=false`), and Windows physical active-tool / reboot continuation items retained below.

**Historical Colab Strata baseline — 8 December 2026 (`feat/colab-t4-l4-always-on`, preserved):**
A standalone Linux/Colab always-on runtime (`src/adaptive_inference/colab/` and
`examples/colab/`) implements and verifies M1–M6 contracts on live Google Colab
**Tesla T4** and **NVIDIA L4** GPUs, incrementally verified first on `Strata
v0.2.28` + `ComfyUI v0.47.0` and then upgraded (with user approval) and
re-verified live on [`Niko1221/Strata v0.2.29`](https://github.com/Niko1221/Strata/releases/tag/v0.2.29)
(`3f72fa282604`, `strata-control 0.1.77` commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`,
`strata-engine 0.1.73` from `v0.2.29` `strata-feed.json`) and
[`Comfy-Org/ComfyUI v0.47.4`](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.47.4)
(`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`), serving the user-directed
checkpoint [`ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`)](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/main/IQ3_S),
pinned `hermes-agent v0.23.6` (`a6d60eda2aa6d0bf59189a79647ca8e35600a141`),
`ComfyUI-GGUF` (`6ea2651`), and Python `3.14.8`. The user explicitly rejected
switching to `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` (logged in the freshness
record only; zero switch or download performed). Historical
[`Niko1221/Strata#1493`](https://github.com/Niko1221/Strata/pull/1493) remains
in history/research only; no upstream PR edits are made without target
validation. Verification is hardware-partitioned across the two tiers (all 11
prior `v0.2.28`/`v0.47.0` receipts remain preserved alongside the 5 new
`v0.2.29`/`v0.47.4` receipts):

- **Colab Tesla T4 (`provenance/colab-t4/`):**
  - *`v0.2.29` live suite & E2E (`t4_v0229_suite_result.json`, `t4_v0229_e2e_result.json`):*
    `IQ3_S --mmap-experts --ple-io direct` live load (`90.8 s`, `7.349 GiB`
    avail RAM), Tier-1 `shrink_vram(1400)` -> `1,929.8 MiB` free and
    `restore_vram(0)` -> `703.8 MiB` free, live `T4_V0229_OK` (`213.87 s`,
    `0.4 tok/s`, `61.0%` hit), external PGID `h264_nvenc` + CPU Tier-2 park
    (`14,912.7 MiB` free VRAM, descendant PGID `169381` exited, `port_free=true`),
    `recovery_s=5.0` hysteresis resume (`new_owner_id: strata-b463bb6fa0254add94804a11cac81f49`,
    `distinct_owner=true`), interrupted+passed `cpp17-stdout` (`23 units`) +
    live `h264_nvenc` (90 frames, `LD_LIBRARY_PATH=/usr/lib64-nvidia`,
    `job_memory_mib=None`), snapshot restore, and `Hermes v0.23.6 SessionDB`.
  - *Preserved `v0.2.28` baseline (`t4_suite_result.json`, `t4_live_e2e_result.json`, `t4_soak_result.json`):*
    initial live `--mmap-experts` E2E (`180.07 s`, `~0.5 tok/s`), crash orphan
    cleanup (`rc=-15`), T4 media refusal without quant downgrade, and 3-cycle
    fault-injected soak (`20,480 B` SQLite DB).
- **Colab NVIDIA L4 (`provenance/colab-l4/`):**
  - *`v0.2.29` + `ComfyUI v0.47.4` live E2E & Autonomous Media (`l4_v0229_v0474_e2e_result.json`, `l4_v0229_v0474_autonomous_full.json`, `l4_v0229_v0474_suite_result.json`):*
    `72/72` Linux non-lineage unit tests (`Ran 72 tests in 9.109s OK`), `IQ3_S
    --resident-experts --vision` load (`89.42 s`, `43.729 GiB` avail RAM),
    Tier-1 `2048 MiB` shrink/restore (`2,171.125 / 1,989.125 MiB` free),
    `acquire_tool(COLAB_COMFY_VIDEO_REQUIREMENTS)` Tier-2 park (`24.24 s`,
    `51.123 GiB` avail RAM, `22,563.125 MiB` free VRAM), `ComfyUI v0.47.4`
    `Turbo Q8_0` (`steps=8`, 2-car prompt, `111.31 s`, `34.598 GiB` min RAM) ->
    **full 20-step `MiniMax-H3 Ref2VA 8-bit` 141-frame MP4** (`1,164.46 s`,
    `min_available_ram_gib=1.218`, `peak_vram_used_mib=22,750.88`), clean
    ComfyUI stop -> `complete_tool` auto-restore of `Strata v0.2.29` (`174.8 s`,
    `distinct_owner=true`), live `IQ3_S + CPU strata-vision` multimodal
    evaluation (`304.03 s`, `6.4 tok/s`, `90.3%` hit — confirming both red and
    blue cars present, generally good identity in front/angled views, plausible
    motion, and honest side-view artifacting/checkered texture drift on frame
    140), and `validate_media_output` passed (`960x544`, `141` frames, `24.0`
    fps, `5.875 s`, start/duration delta `0.0 s`, `content_av_onset_delta
    0.0417 s`, `-14.00 dBFS` RMS).
  - *Preserved `v0.2.28` + `v0.47.0` receipts (`l4_resident_smoke_result.json`, `l4_media_step2_baseline.json`, `l4_media_step3_adaptive.json`, `l4_vision_review.json`, `l4_autonomous_runner_full.json`, `l4_suite_result.json`, `l4_turbo_124f_result.json`, `l4_minimax_124f_result.json`):*
    co-optimized 141f baseline vs adaptive comparison, 124f tuning, and the
    earlier 8-step video critique (`l4_vision_review.json`).

**Material Colab limitations preserved honestly (visual realism and semantic
audio are NOT marked passed):**
1. *GGUF architecture gap:* `unsloth/MiniMax-H3-GGUF` is incompatible with
   `city96/ComfyUI-GGUF` (missing `minimax` architecture), so L4 media used
   official `Comfy-Org/MiniMax-H3` 8-bit `safetensors`
   (`minimax_h3_ref2va_pruned_int8_convrot.safetensors` +
   `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`) and `Comfy-Org/Qwen-Image-2.1`
   BF16 VAE (`qwen_image_2.1_vae_bf16.safetensors`).
2. *L4 memory ceiling vs Windows formula:* Windows' `2 * bundle_bytes + 7 GiB`
   (`103.3 GiB`) refuses on L4 (`52.96 GiB` RAM, 0 swap); with Strata Tier-2
   parked and `--cache-none`, `MiniMax-H3` 141f succeeds with `1.196 GiB` min
   free RAM (`< 7 GiB` margin) and `22,750.88–23,006.88 MiB` peak VRAM
   (`~27–283 MiB` below L4's `23,034 MiB` ceiling), documented alongside
   `--revalidated-ram-floor-gib 48.0`.
3. *T4 `--mmap-experts` and `POST /v1/vram` physics:* cold prompt speed is
   `~0.5 tok/s`; `POST /v1/vram` shrinks in `512 MiB` segments (~200–380 MiB
   offset cured via 1-shot retry) and `restore_vram(0)` requires
   `vram_timeout_s=30.0` (cured 5s timeout).
4. *Scrubbed POSIX tool recipe constraints:* `LinuxCompilerRecipe` requires
   `make` pinned + `PATH`, and `h264_nvenc` requires
   `LD_LIBRARY_PATH=/usr/lib64-nvidia` + `job_memory_mib=None` (CUDA UVM virtual
   address space).
5. *Autonomous Media Step 4 quality & audio boundaries:* technical
   `validate_media_output` passed (`141` frames @ 24fps, `960x544`, `0.0s`
   start/duration delta, `0.0417s` A/V onset delta, `-15.79 / -14.13 / -14.00
   dBFS` RMS), and upgrading to `ComfyUI v0.47.4` with the full **20-step**
   `MiniMax-H3` run (`l4_v0229_v0474_e2e_result.json`, `304.03 s`, `6.4 tok/s`)
   improved over the earlier 8-step run (`l4_vision_review.json`), confirming
   both red and blue cars present with generally good front/angled identity and
   plausible motion; however, it still reported honest side-view checkered
   texture drift/artifacting on frame 140, so visual quality is NOT marked
   unconditionally passed, and `semantic_audio_acceptance` remains `incomplete`
   (`vision_cannot_substitute_for_audio=True`).

**Post-PR #43 integration, live T4/CPU verification & clean pause (`2026-12-08` – `2026-12-10`):**
- [PR #43](https://github.com/midhatn/adaptive-inference/pull/43) (`7604e08c6095`) merged into `main` at `e1ef49786faa` (identical tree `3d28ab41d2f2`, `14/14` pre-merge CI passed on runs `48041876741` & `48041887553`; post-merge `main` run `48047069625` passed `7/7` on attempt 2, with attempt 1's untouched Windows `test_continuation_host.py:319` timeout preserved in `provenance/colab-linux-runtime/hosted-ci-48047069625-attempt1.json`).
- Follow-up parallel live Colab runs on `7604e08` added `provenance/colab-t4/t4_std_7604e08_daemon_e2e.json` (`88/88` Linux Python `3.12.3` `test_colab_*`, real `/proc/mounts` symlink/traversal guards, full-budget `max_tokens=10923` `Strata v0.2.29` completion, real POSIX `cpp17-stdout.v1` `SIGKILL` recovery with exact 1 compiler run, changed-`boot_id` budget transition) and `provenance/colab-t4/t4_highmem_7604e08_e2e.json` (T4 HighMem `50.99 GiB` RAM: `6.0 tok/s` avg / `8.9 tok/s` peak OS page-cache decode after `strata-engine 0.1.73` rejected `/../../jupyter-children` for pinned `--resident-experts`; active `shrink_vram(3000)` freeing `+1,414 MiB`; full untruncated `max_tokens=10923` `3,674`-token 6-frame vision review marking `minimax_h3_v0474_20step_141f.mp4` `visual_quality_passed_cleanly=false`; live 3-way M3 coexistence reducing NVENC overhead from `+23.4%` to `+1.1%` and CPU from `+15.9%` to `+1.0%` with `1.9 ms` HTTP `503` deferral; zero-leak 2-cycle live-Strata M6 soak; unscripted `IQ3_S` `cpp17-stdout.v1` tool handoff).
- Offline zero-GPU validation added `examples/colab/audio_review.py` (`MIT/ast-finetuned-audioset-10-10-0.4593`, `5/5` negative controls rejected, `3/4` saved L4 MP4 passes with `step2_141f` failure preserved in `provenance/colab-l4/l4_audio_classifier_eval.json`, `replaces_human_listening=false`), `examples/colab/live_colab_e2e.py`, and real `ffmpeg`-derived faulty-MP4 sync rejection (`provenance/colab-l4/l4_real_mp4_sync_probe.json`).
- Six live-hardware integration bugs caught on T4 were fixed (`cli.py` bundled `strata-control` Python + cold unparked `colab start`, `linux_activity.py` `/datalab/` prefix + ~1.0 s per-PID window / single-jiffy guard, `hermes_bridge.py` real `Hermes v0.23.6` `persistence_assembly` repository protocol, `boot_state.py` excluding `control.token`/`control-state.json`/`host.lock`/`runtime-owner.json` from snapshots, and `setup_colab.py` complete `Strata v0.2.29` `serve.server` config) and live-verified on Colab Linux CPU (`provenance/colab-linux-runtime/colab_cpu_pr44_fixes_live_verify.json`, `103/103` `test_colab_*` on Python `3.12.3`, zero `DeprecationWarning`s on real `Hermes v0.23.6`).
- Retrying `L4 / SHAPE_STANDARD` for the `MiniMax-H3` GGUF `Q4_K_M` text-encoder RAM-relief test hit `FAILED_PRECONDITION` across `7` attempts (`2`, `1`, and `0` active GPUs; retained in `provenance/colab-l4/l4_gguf_q4km_provisioning_unavailable.json`, no alternate GPU tier substituted).
- **Next incomplete work when resuming (reconciled 2026-12-11 after PR #50 `fb00583`):** (1) L4 `MiniMax-H3` GGUF `Q4_K_M` RAM-relief evaluation (`molbal/ComfyUI-GGUF` `35da9968d8ee` or upstream `city96/ComfyUI-GGUF` PRs `#481`/`#492`/`#493`, all still open as of `2026-12-11`) paired with default `ggml-org/llama.cpp` (`b13171`); (2) visual quality iteration on `MiniMax-H3` 141-frame output plus independent human audio listening (`replaces_human_listening=false`); (3) upstream `ComfyUI v0.48.0` / `hermes-agent v1.0.2` qualification (pinned `v0.47.4` and `v0.23.6` remain locked until qualified); (4) active tool-PGID exclusion (`PR #45`), `LlamaCppLinuxAdapter` default engine (`PR #46`), roadmap migration (`PR #47`), restore PSI ergonomics (`PR #49`), auto direct-IO lazy mmap / NVENC env / Python 3.13+ AST lineage (`PR #50`), and live `real_end_to_end` verification across dual-16 GB CUDA Linux workstation, Colab T4, and Colab L4 are **all complete**; (5) Windows physical active-tool / reboot continuation items retained below.

**Software Freshness Audit (`2026-12-08` historical baseline + `2026-12-11` live check, preserved alongside all tested evidence):**
- `2026-12-11` upstream delta check: `ggml-org/llama.cpp` **`b13171` (`88405c1af`, `2026-12-11T06:49:18Z`)** is the latest upstream `b*` release and verified live across dual-16 GB CUDA Linux, Colab T4, and Colab L4; `city96/ComfyUI-GGUF` PRs `#481`/`#492`/`#493` remain open upstream; `Comfy-Org/ComfyUI v0.48.0` (`2026-12-09`) and `NousResearch/hermes-agent v1.0.2` (`2026-12-11`) exist upstream while `v0.47.4` and `v0.23.6` remain pinned until explicitly qualified; `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` remains explicitly rejected.

**Historical `2026-12-08` audit record (preserved verbatim):**
- `Niko1221/Strata`: Initial `v0.2.28` (`engine 0.1.73`) receipts preserved;
  subsequently upgraded (user-approved) and verified live on `v0.2.29`
  (`3f72fa282604`, `strata-control 0.1.77` commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`,
  `strata-engine 0.1.73` from `v0.2.29` `strata-feed.json`, published
  `2026-12-08T06:29:11Z`).
- `NousResearch/hermes-agent`: Tested `v0.23.6`
  (`commit a6d60eda2aa6d0bf59189a79647ca8e35600a141`), which is the latest
  GitHub release (`2026-12-02`); `main HEAD` is `c4d08937bdf2` (`2026-12-08`).
- `Comfy-Org/ComfyUI`: Initial `v0.47.0` receipts preserved; subsequently
  upgraded (user-approved) and verified live on `v0.47.4`
  (`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`, `2026-12-08T06:33:09Z`).
  `city96/ComfyUI-GGUF` remains at `6ea2651e7df6` (`2026-01-12`).
- `unsloth/Qwen-Image-2.1-Turbo-GGUF` (`bd53e520a644...`, `2026-11-11`),
  `Comfy-Org/Qwen-Image-2.1` (`aacf31a6d48e...`, `2026-10-29`), and
  `Comfy-Org/MiniMax-H3` (`4b53a3519143...`, `2026-11-15`) are already at
  latest upstream revisions.
- `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF`
  (`44ffdcf79f095f919c39039aec829d7591813fe9`, `lastModified 2026-12-07T16:57:45Z`)
  exists with `Qwen4-35B-A3B-GSQ-RCO-IQ3_S-00001-of-00002.gguf` (`16.61 GB`) +
  `mmproj-Qwen4-35B-A3B-BF16.gguf` (`902.8 MB`) as an optional newer candidate;
  **the user explicitly rejected switching to `Qwen4-35B-A3B-GSQ-RCO-GGUF`**
  (logged in freshness record only; zero switch or download performed), and the
  verified baseline remains `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`).
- `ggml-org/llama.cpp` (`2026-12-11` active Linux/Colab engine addendum):
  Verified upstream release `b13171` (commit `88405c1af`, CUDA 12.8 prebuilt;
  runs natively on Ubuntu 24.04 GLIBC 2.39 Colab runtimes and Ubuntu 26.04
  Linux workstations), serving the unchanged locked
  `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`) + CPU
  `mmproj-Qwen3.8-Flash-Next-BF16.gguf` baseline.

**Previous continuation — 9 November 2026:** PRs #34–#39 are merged in dependency
order at `f362ed0ed8c0f9f6552bd71c9c3ba9e8a847aa3a`. Its tree
`7d17387075e4ac11be05384c5c1b109eaa76f149` matches reviewed development head
`08053a00d92c065b88bda3ce14f80a7cfe078f0f`. The [Unreleased notes](CHANGELOG.md#unreleased--development-after-040a1)
describe this source increment; the published version remains `0.4.0a1`.
The latest automatic-recovery source passed 1,595 local core tests and all
16 remaining workflow commands. Its real IQ3_S foreground/worker-loss trial
passed 49 closed-audit checks at the exact-known-result boundary described in
the [evidence ledger](docs/evidence.md#physical-iq3_s-foreground-recovery).
That result does not complete M4 or qualify successful computer-reboot recovery.

The roadmap/engineering-practices and CI-fixture follow-up
[PR #40](https://github.com/midhatn/adaptive-inference/pull/40) is also merged,
at `d33c979e1047f9c125ab94788fcbb2b3d8ef6c12`, after all 14 original hosted
jobs passed. Its [retained validation](provenance/ci-fixtures/2026-11-09/record.json)
preserves earlier failures. All 77 production runtime modules remain unchanged.

**Latest bounded gate — 9 November 2026:** an installed Hermes SDK worker
interrupted an actual compiler test, retained its feedback and completed a
distinct successful compiler call within the same task and original budget.
[Independent closed review](provenance/compiler/installed-active-tool-interruption-2026-11-09.json)
passed 61 checks. Provider responses, foreground/resource observations and
inference-owner actions were scripted; actual IQ3_S inference was not run.
The [observer correction](provenance/video-coexistence/observer-shutdown/record.json)
has owned-loopback/component evidence; earlier physical observer failures remain
failed.

**Next bounded work:** qualify active-tool interruption with actual IQ3_S and
physical foreground activity, using the reviewed observer correction and existing
owned-process/handoff mechanisms. Preserve completed effects, the original task
and budget, and unchanged IQ3_S quality. Worker loss while a tool is still active,
whole-host loss and the M5 restart/reboot sequence remain separate gates. The
expired reboot trial stays closed; successful continuation needs a fresh,
separately coordinated case. Keep this main workflow ahead of optional ports or
optimization. Do not replay accepted trials merely because their source merged.

The dated delivery paragraphs below retain their original evidence and sequence;
the current milestone table and continuation above determine the next work.

**Reference alpha delivered — 1 November 2026:** [v0.4.0a1](https://github.com/midhatn/adaptive-inference/releases/tag/v0.4.0a1)
is published from `57f673f8e934e275bc2bd51e85d434dc7025bc9a`, after all 14
original hosted jobs, final source/wheel verification and actual merge-tree
verification passed. All five uploaded assets and the public tag were checked.
The following delivery-follow-up paragraphs preserve the earlier sequence;
their completed gates are not instructions to rebuild or repeat qualification.
The first [M3 video sequence](#m3--protect-actual-desktop-activity) has now closed.
The original IQ3_S task and owned cleanup passed, but operator timing and changed
window geometry left the intended handoff/video comparison incomplete. Correct
those measurement conditions before a fresh comparison; do not replay the
completed cases or weaken their limits. Physical desktop, tool/media and reboot
acceptance remain separate gates.

**Current M2 gate — 1 November 2026:** case17 passed the complete bounded
foreground, resource-wait continuation and two-task handover scenario. The
original primary audit passed all 99 checks, and the separate foreground and
saved-read lineage audit passed on the same run. The correct 23-unit inventory
result survived expiry and one explicit Continue. A separate welcome task
completed in the retained controller, then one normal Stop released its owned
resources. Welcome acceptance is format-only. The [evidence ledger](docs/evidence.md#case17-complete-foreground-continuation-and-two-task-handover)
records the actual controls, six calls, two writes, source identities, joins,
foreground observations and limitations.

The [accepted result and file-only replay](provenance/task-handover/acceptance/README.md)
and [fresh-run qualification source](examples/validation/task_handover/README.md)
now preserve that workflow in this repository. The source adaptation changes
only declared helper locations; the runtime and qualification predicates stay
unchanged. A fresh physical run still requires an actual supported installation
and its retained deployment records. The public sources do not fabricate those
records or automatically install a fresh machine.

**Next delivery: a usable installed reference.** Follow the
[ordinary user workflow](docs/reference-workflow.md) and remove its practical
setup/task-preparation obstacles. Reuse the installed desktop host, task contracts and controls to provide
one documented Windows/IQ3_S/Hermes workflow: start once, submit a useful task,
see truthful waiting and completion states, continue saved work, accept another
task and stop normally. Ordinary use must not require private receipt-file
editing or manual backend juggling. Remove only practical setup or control
obstacles found in this path. Do not introduce another runner, proof framework,
speculative failure campaign or repeat of the completed physical scenario.

Prioritize the main workflow over uncommon failures or optional optimization.
The `prepare-task` command now supplies objective-plus-file task preparation
through the existing contract. The [setup helper](examples/desktop/README.md)
now generates the deployment profile and reusable Start launcher from installed
components, reusing the task picker and existing controller. It leaves the
runtime package, model quality and control policy unchanged. A genuine
launcher/task-picker/paused-start/Stop check now passes on the supported
installation. The first hidden-start attempt remains failed; a visible Tk
startup window fixed the observed entry path without changing the controller.
Finish delivery of this narrow reference alpha, then move on to resource
coexistence, useful tool handoff and restart
recovery. Extra investigations belong on this path only when they block it.

The release follow-up exposed an ordinary Windows CPU-fixture continuation wait
that expired after five seconds before a successor worker launched. Its retained
diagnostics narrow the phase but do not establish the slow operation. Keep that
original CI failure and use a prospective 30-second whole-fixture guard, following
CPython's test-timeout convention; the deliberately held diagnostic still uses
five seconds. This [test-only correction](provenance/task-handover/continuation-timeout-diagnostics/README.md#whole-fixture-orchestration-guard-1-november-2026)
does not change product deadlines, child watchdogs, IQ3_S or task allowances.
Complete its exact-revision checks before merging the source and packaging the
reference alpha. Do not repeat the accepted physical scenario for this change.

The next original Windows job passed those continuation checks, then exposed a
different snapshot-fixture completion guard: a four-second thread join was
shorter than an individual allowed SQLite wait. Preserve that failure and its
unknown delayed thread/operation. Give the retained joins the same standard
30-second test completion allowance, keep the transaction/50-millisecond
non-commit assertions and product settings intact, and validate the existing
snapshot module. Collect the current CI outcomes before publishing another
correction, so independent failures can be addressed in one bounded follow-up.

The original alpha workflow then finished with six successes and one Windows
job canceled at its cumulative 15-minute limit. All 1,306 core tests passed in
813.388 seconds; subsequent checks passed through the demo, but packaging never
ran. The [retained job and timing evidence](docs/evidence.md#reference-delivery-checks)
justify a prospective 30-minute Windows CI job allowance using GitHub's existing
job timeout control. Other platforms and the offline job keep 15 minutes. This
supersedes the earlier instruction to retain that cumulative Windows limit;
all test assertions, individual guards and product/model budgets stay intact.
Require the complete corrected-head workflow before release. Detailed performance
work can follow if slowness still blocks delivery; do not start a separate
profiling or CI redesign project for this bounded correction.

The following alpha Windows job exposed another test setup-ordering issue:
its two-second held-snapshot entry wait expired before authority entry had been
established. Reuse the same module's existing authority-entry event pattern
before that short wait; preserve the response, held-read and completion limits
and every pending-response/intent assertion. The 28 mailbox tests and retained
source check passed with pinned dependencies. Keep the original failure and
unknown slow operation. Collect the current original CI outcomes, publish the
reviewed bounded correction, and require the corrected source's hosted checks.
Hold further draft-asset refreshes until that source has passed, to avoid
repeatedly packaging intermediate CI follow-ups.

The corrected source then passed all 14 original jobs and PR #25 merged. The
alpha's original push also passed all seven jobs, but its PR integration run
exposed a selected CPU-child emergency watchdog firing during the held-timeout
diagnostic. Preserve that failure and the unknown final delayed operation.
The [selected-fixture correction](provenance/task-handover/continuation-timeout-diagnostics/README.md#selected-cpu-child-emergency-guard-1-november-2026)
gives only that child's hang detector 60 seconds, covering already permitted
30-second entry, five-second hold and 20-second cleanup phases. Original-child
timing, intentional timeout, cleanup deadline, exact exits and no-kill assertions
remain unchanged. Forty-eight affected checks passed locally with all retained
children joined. The original alpha PR run is now closed with six passes and
one failure. Validate the corrected integration and refresh source assets only
after its own checks pass.
No product/model deadline or physical acceptance gate changes.

A later original macOS job exposed an EOF-only assumption in the deliberately
refused TCP-connection test. Reuse the [TCP standard's allowed reset behavior](https://www.rfc-editor.org/rfc/rfc9293.html#section-3.6.1)
in that one refusal assertion, retaining the subsequent ownership, next-request
and cleanup checks. This is a test portability correction, not a controller or
timeout change. Preserve the original failure, run the existing listener suite,
collect the original workflows and require corrected-head CI before release.
The [evidence ledger](docs/evidence.md#refused-tcp-connection-fixture-on-macos)
records its scope. Keep final archive refresh behind that gate.

The separate NPU research contribution, PR #26, passed all 14 fresh hosted jobs
and merged into main at `46ecac6`. Its qualification guide and measurement record
are included in the release candidate; no runtime or tests changed through that
integration. This supports optional M9 decisions without moving accelerator
optimization ahead of the foreground, tool-handoff and restart milestones.

The separate `0.4.0a1` release candidate now names the supported scope, reconciles
the changelog and preserves the old physical source records through the existing
exact source view. Its fresh isolated regular-wheel check verified all 61 modules
and an actual installed task-preparation round trip with the original budgets.
Complete the combined source/archive and hosted checks, then deliver it as a
prerelease. Package validation is separate from a new physical deployment;
measured desktop coexistence remains the next functional milestone.

The reference can be delivered as a narrow alpha before the full daily-use
milestone. Keep the existing IQ3_S quality, budgets, task-effect rules and
acceptance standards. Validate meaningful changes and reuse completed evidence
when its source and deployment remain unchanged. Prefer a straightforward
setup and task-entry path over additional qualification machinery. Broader desktop coexistence,
agent tools/media, application/reboot recovery and daily-use qualification remain
subsequent milestones; the two-task pass does not complete all of M2.

Cases14/15 retain their primary passes and failed foreground supplements.
Case16 retains its correct inventory component and failed deadline checker.
The [prospective arithmetic correction](provenance/explicit-continuation/deadline-arithmetic/README.md)
uses the producer's exact authorization-time-plus-900 calculation with finite,
increasing timestamps, without tolerance or runtime change. Case17 used that
reviewed correction in a fresh run; no failed case was repaired retrospectively.
Its 25 genuine document actions included 24 before the seal and no violation
of the strict foreground coverage gate. The 30-second operating target misses
remain recorded in the evidence.

Installed source remains `7306a53085ddc31d53d2ba50e91975c80cfc0014`. The later
checker/reporting head `f049342060b3ae8d04f237bf5632d2b9f459869d` passed all 14
hosted jobs on their original attempts. Source/CI, installed physical acceptance
and public reproduction retain their separate evidence boundaries.

| ID | Deliverable | Depends on | Current status |
| --- | --- | --- | --- |
| M1 | One complete corrected handoff and agent-restart workflow | Existing foundation | Accepted for bounded Windows/Strata/Hermes IQ3_S composition and verified `real_end_to_end` + `installed_agent` on default `ggml-org/llama.cpp b13171` (`88405c1af`) across dual 16 GB CUDA Linux, Colab T4, and Colab L4 (PRs #46–#47, #49–#53; historical Strata `v0.2.28`/`v0.2.29` receipts preserved) |
| M2 | A practical persistent controller with durable waiting and clear user intent | M1 for live integration acceptance | Active: bounded Windows foreground/continuation/two-task run passed; headless Linux/Colab `ColabHost` parked/demand/`/v1` vs `/background/v1` priority, authenticated loopback `/control/*` (`401` unauth, `200/201` Bearer), and stale-telemetry fail-closed verified live on `ggml-org/llama.cpp b13171` (dual 16 GB CUDA Linux, Colab T4, Colab L4); Windows persistent everyday use remains open |
| M3 | Measured coexistence with real desktop applications | M2 for broad qualification; a bounded control-window policy now feeds M2 | Active: early Windows policy work active; default `ggml-org/llama.cpp b13171` fails closed on Tier-1 shrink (`LlamaCppUnsupportedOperationError`) and uses Tier-2 router park + PGID containment — verified via 3-way A/B/C CUDA responsiveness benchmark (`1.09 s` park, `p95` `24.48 -> 18.68 ms` vs `18.88 ms` clean baseline) + mid-tool PGID interruption on dual 16 GB CUDA Linux and live `h264_nvenc` + CPU contention on Colab T4; broad Windows desktop browser/game/video qualification remains open |
| M4 | Agent-driven compiler and GPU-tool handoffs | M1 and M2; foreground acceptance from M3 | Active: bounded Windows IQ3_S handoffs accepted; default `ggml-org/llama.cpp b13171` verified live for `cpp17-stdout.v1` (dual 16 GB CUDA Linux including mid-tool interruption + Colab T4), `nvenc-testclip.v1` (Colab T4), and `ComfyUI v0.47.4` `Turbo Q8_0` + 20-step 141f `MiniMax-H3` Ref2VA (Colab L4 full INT8 end-to-end `172.26 s` restore + mixed INT8 UNet / `nif0` `Q4_K_M` CLIP `+21.17 GiB` Phase-4 RAM relief); passing visual quality, mixed-loader Phase-6 restore completion, independent human listening (`replaces_human_listening=false`), and live autonomous Hermes tool-calling media loops remain open |
| M5 | Recovery across application restart, sleep/wake and computer reboot | M2 and supported M4 effect contracts | Active: Windows same-boot close/reopen accepted; live installed `NousResearch/hermes-agent v0.23.6` (`a6d60eda`) full `ColabHost` restart + zero-duplicate-effect `reconcile_colab_operation()` (`tool_exec_count=1`, WAL `history_len=1`) + `v1.0.2` WAL check verified on dual 16 GB CUDA Linux alongside Colab T4/L4 `CLOCK_BOOTTIME` + atomic snapshot restore; physical OS computer reboot & power-cut recovery remain open |
| M6 | A reproducible daily-use release with fault and soak qualification | M3, M4 and M5 for its advertised scope | Bounded 3-cycle real `SIGKILL` fault-injected soak (`llama.cpp b13171`, dual 16 GB CUDA Linux, zero VRAM drift) and historical Colab T4/L4 Strata soak receipts verified; multi-hour/full-day Windows & Linux/Colab soak and passing visual/audio media quality remain open |
| M7 | Broader engine and agent adapters using the same contracts | M2 contract stability; native acceptance follows M3–M6 | Active: `LlamaCppLinuxAdapter` (`ggml-org/llama.cpp b13171`) verified across dual 16 GB CUDA Linux, Colab T4, and Colab L4 as default Linux/Colab engine (legacy `StrataLinuxAdapter` preserved); native Windows `llama.cpp`, Ollama/vLLM/SGLang/LM Studio/MLX-LM, and additional agents remain staged |
| M8 | Better policy and efficiency from measured evidence | Stable M3/M4 workloads and M6 baseline | Optional optimization |
| M9 | Additional hardware and distributed resource ownership | Relevant M7 adapters and measured demand | Conditional research |

The core order is **M1 → M2 → M3/M4 → M5 → M6**. Portable conformance work for
M7 can proceed alongside this path. Broad porting and optional research must
not displace a reproducible working reference system.

The dependency order can change when integration evidence identifies a
prerequisite. The 25 October adjustment brings a small part of M3 forward:
distinguish progress in the controller's own interface from actual contention.
This does not advance the broad desktop or reboot milestones.

### M1 — Finish the corrected complete workflow

**User result:** an agent finishes a useful task after foreground interruption,
resource handoff and a worker restart, without losing completed work.

**Accepted, 24 October 2026:** [controlled-11](provenance/windows-handoff/controlled-11/README.md)
passed the complete source-bound terminal audit after two arithmetic tasks,
two real foreground animation phases, a verified 90-frame GPU encode and a
same-boot installed-Hermes worker restart. Both arithmetic tasks passed on the
first attempt. The recorded durable wait spanned 81.375 seconds during release
and restoration following foreground demand; it began after the second visible
window ended. This does not demonstrate a wait longer than the former
180-second watchdog or waiting throughout a visible 81-second workload.

Failures changed implementation and procedure while the acceptance gate stayed
fixed. The [retained outcomes](provenance/windows-handoff/controlled-11/result.json)
and preserved predecessor sources record:

- A queued provider hit its private stale-provider watchdog during deliberate
  deferral. The adapter now uses public immediate admission and authentic
  non-dispatch receipts, keeping safe waiting outside provider execution.
- A Windows metadata query raced with process teardown. A bounded wait on the
  same retained handle can confirm exit; access denial alone cannot excuse a
  live process. Unknown startup outcomes still require reconciliation.
- Window activation without ordinary input did not establish user activity.
  Qualification now verifies the actual input-age observation.
- An arithmetic answer had correct item totals but a wrong grand total. The
  harness reuses bounded feedback with unchanged independent checks and saves
  every attempt; the unsuccessful run remains failed.
- A later run completed its tasks but failed final shutdown auditing. Intentional
  closure is now distinguished from uncertain completion, the harness captures
  the final transition ledger after close, and both scheduler and controller
  must be clean. The earlier recorded pass remains explicitly unaccepted.
- The wait collector starts before the visible window. The exporter validates
  all observations against their worker phase and reports the exact subset,
  revisions and duration instead of assuming every wait occurs on screen.

The accepted scope uses Windows, the explicitly owned Strata backend, installed
Hermes and the existing IQ3_S at the unchanged quality baseline. Its complete
source and sanitized evidence live here; private logs and model assets do not.
The following gate remains required for any new composition or changed run:

The acceptance workflow must:

1. Complete actual model requests with independently checked answers.
2. Detect real foreground activity, close new admission, finish or explicitly
   resolve current ownership, verify release and later restore the same quality.
3. Admit the declared GPU tool only after fresh capacity and confirmed release;
   verify its output, exit and return to inference.
4. Interrupt the installed agent with foreground activity and observe its
   durable resource-wait state outside provider execution.
5. Reach a verified safe report checkpoint, terminate that exact worker, start a
   new worker and finish the original objective using the saved native history.
6. Verify one report write, unchanged completed artifact, valid task result,
   no unresolved operation and complete owned-process/listener cleanup.

**Done means:** one source-bound terminal acceptance for the entire corrected
composition, independently reviewed. Component successes cannot fill gaps in a
failed whole run. Record the actual wait duration; a synthetic or shorter wait
does not prove a real wait longer than the previous watchdog.

Retain the earlier failed queued-provider path and its explanation. The existing
foreground animation's frame budget remains a bounded UI test, not a game or
physical input-latency benchmark. Publish the accepted scope through the release
process below. An upstream PR receives it only when it supports a relevant,
mergeable change with validation for that target repository.

### M2 — Make the controller practical to leave running

**User result:** start it once, see what it is doing, and let it wait and resume
without manually managing model servers.

Build a persistent service mode from the tested contracts. Keep bounded test
mode available; a qualification's finite process lifetime must not accidentally
become the product's definition of always on.

The first component reuses the existing TaskStore transactions and
ownership for durable inference demand; it introduces no second database.
Demand must exist independently of queued HTTP tickets because immediate
admission deliberately leaves no ticket when deferred. KEDA activation/cooldown
and Temporal durable waiting are inspected design references; only mechanisms
actually adopted will be credited as implementation lineage. The
[durable demand component](docs/durable-demand.md) passes 15 component tests,
including replacement-worker persistence and repeated observation without
consuming history. Independent review found no blocking component defect;
host integration and live acceptance remain separate steps. Its observation
does not grant dispatch or unloading, and demand cancellation does not yet
cancel the existing runner. The [task-control component](docs/task-controls.md)
now records ordered Pause, Resume and Cancel requests without taking that
runner's long-held lock. It reuses a separate task record in the same store;
only the actual owner applies and acknowledges a request at a safe checkpoint.
The existing launchers and Hermes runner still need the explicit hooks below.

**Plan adjustment from integration review:** an intermittent store-verification
error prompted inspection of SQLite's actual contracts. Live immutable reads and
independent raw header reads were unsupported patterns, although the specific
Windows failure's cause remains unproved. The
[storage correction](docs/task-store-verification.md) reuses the existing stable
lock for short operations and SQLite's recovery implementation. Its Windows
component passed 75 supplied tests and four independent probes. The focused
canonical correction subsequently passed all 14 CI checks across Windows, Linux
and macOS with Python 3.11/3.12 and offline source reconstruction. Compose one
exact corrected store in the host and every worker. Stop and join older
readers before upgrading; never mix the old and new access protocols. Preserve
failed runs and the accepted M1 source identity. Model quality and acceptance
requirements remain unchanged.

**Next integration sequence:** compose the already reviewed demand and cold-start
components with the existing native host, then add trusted user controls and
qualify the persistent composition. Research the exact preserved startup cache
planner before adding load feasibility; its RAM/commit estimate does not prove
GPU fit or reserve resources. A missing measurement must remain unknown.

The optional [controller component](docs/persistent-controller.md) now supplies
cold parked initialization, demand-driven restoration and idle release. Its
compatibility tests preserve the default bounded host path. The complete M1
runtime is archived inside the repository before changing the current runtime;
passing compatibility tests does not change the older result's source identity.

Component review also found an admission constraint: a prepared operation can
make demand ineligible while a queued request waits for an unloaded model. The
host must enforce immediate admission and resolve only a proven non-dispatch
before returning to durable waiting. Unknown provider outcomes cannot be
reclassified as safe waiting. Pause/cancel requests must be acknowledged by the
trusted task owner at a safe boundary, rather than editing a live task behind
its owner. Cold preparation must retain the existing startup barrier without
inventing a running owner or release receipt. These are integration requirements;
component tests alone do not qualify the persistent product.

Review feedback refined this sequence. The first control-status reader could
mistake concurrent valid acknowledgements for corruption; the corrected read
order and regression preserve the unsuccessful predecessor. Host composition
also exposed a soft setup deadline and a completed-timeout cleanup retry bug.
The successor retains setup work across timeout, fences late startup and joins
completed failures while preserving their original errors. These lifecycle
fixes passed component review; the installed-agent controls are connected at
Hermes' actual native-history safe points in the development composition. Its
complete cold-start, demand, waiting and cleanup path still needs successful
live qualification with unchanged IQ3_S.

The installed-agent bridge review exposed two further requirements. Saved
completion candidates need exact fields and types before resumed acceptance;
truthy malformed data must not become a successful task. Bootstrap must consume
already-recorded controls before creating waiting demand, otherwise a cancelled
task can briefly request a native load. Both original failures are retained in
development evidence. A controlled safe checkpoint will qualify pause, worker
replacement and resume without stopping an uncertain operation.

The first two live cases were deliberately separate from the full UI gate.
The pre-cancelled development case completed across two worker owners without
provider calls, tool effects or a native launch. A separate complete-task attempt
remained parked while the actual foreground ChatGPT process used sustained CPU,
then failed its existing 240-second readiness bound with clean shutdown and no
model launch. That is useful protection evidence but not a completed task.

**Priority established by that result:** finish and qualify the trusted own-window
control interface before another complete-task attempt. It must authenticate its
task/session, retain process/window ownership and distinguish the user's request
from unrelated foreground activity. Do not whitelist ChatGPT, force focus to
manufacture idle conditions, raise thresholds or extend the failed run's timers
to obtain a pass. Treat a new coexistence policy as separate M3 development,
with its own predeclared acceptance. Keep the
failed attempt and use a new source-bound case for any changed composition.
Every case retains its original deadline, prompt, arrival and attempt accounting;
worker exits precede host cleanup. These bounded cases do not establish indefinite
service lifetime, arbitrary tools or a reboot.

**25 October development feedback and next priority:** the owned GUI now passes
an actual cold Pause/Stop run with an installed worker, preserved task state and
clean shutdown. The complete GUI/inference/replacement workflow remains
unaccepted. Four full attempts failed before task inference. One was interrupted
by a Windows status-file replacement error; a scratch experiment rejected a
reader-only sharing fix. Subsequent observation reuses the existing gateway
status API instead of opening its live status file.

The fourth full attempt restored the native model, then yielded and released
it before admission; its original 240-second readiness gate failed. The saved API
trace contained no successful admission. A separate paused-task GUI profile,
spanning startup, waiting, Pause and Stop, found most measured GUI-thread CPU
time inside the native Tk event loop, with little
time in application callbacks. That diagnostic does not identify a native bug
or establish unprofiled performance. Further speculative rendering changes and
repeated identical retries are not the next step.

The conservative foreground policy currently requires sampled foreground CPU
at or below 0.05 cores through a five-second recovery dwell. It does not use the
already sampled host CPU busy fraction. Process activity alone therefore acts as an
admission veto, although it does not measure contention or responsiveness.
Bring the relevant M3 work forward as an explicitly versioned, opt-in policy:

1. Reuse the existing authenticated, serialized GUI status exchange to observe
   main-thread control-path progress. Require the exact retained window/session
   identity and genuine current user intent; a server response alone is not
   proof that the GUI processed it.
2. Combine fresh progress observations with host CPU headroom and existing
   RAM/commit, demand, ownership and resource-release checks. Preserve the
   conservative fallback for unqualified foreground applications.
3. Declare freshness, recovery and control-response budgets before testing.
   Validate missing/stalled progress, resource pressure and foreground switching
   as well as successful IQ3_S task completion and worker replacement.
4. Publish only the demonstrated scope. Control-path progress does not establish
   frame time, video playback, gaming performance or arbitrary application
   responsiveness. Those remain separate M3 workloads.

The first candidate's trial bounds are fixed before implementation and tests:

| Signal | Candidate requirement |
| --- | --- |
| Control exchange | Two consecutive successful authenticated status exchanges in one session and intent generation; host timestamps only |
| Exchange completion | Each authenticated arrival to joined, successfully closed connection at most 0.5 seconds |
| GUI progress | Previous successful closure to the next serialized status arrival at most 2.5 seconds; latest successful closure no older than 2.5 seconds |
| Host CPU | Clear at or below 80% busy; busy at or above 95%; intermediate values block new admission and recovery |
| Existing guards | Activity age at most 1 second; RAM and commit each at least 4 GiB; five-second recovery dwell; two busy samples to yield |
| Qualification limits | Original 900-second task, 240-second readiness and 1,800-second outer limits |

Selecting the cooperative profile does not permit fallback to the old
low-process-CPU rule when its health or host measurements fail. Invalidate old
evidence on intent/session changes, failed exchange completion, Stop, revocation
or clock regression. Normal per-request connection closure remains expected.
These are experimental control-progress bounds, not universal responsiveness
constants. Preserve raw CPU observations rather than rewriting them as idle.

This adapts the feedback-control principle studied in
[Heracles](https://research.google/pubs/improving-resource-efficiency-at-scale-with-heracles/)
and [Caladan](https://www.usenix.org/conference/osdi20/presentation/fried): use
signals relevant to interference and the protected workload. Their datacenter
results are not transferred to this Windows composition. Reuse the project's
existing control transport and feedback contracts first. Windows background QoS
remains a possible later actuator, not evidence of GPU or memory isolation.
The existing [research review](docs/research.md) covers Envoy and Netflix's
completed-request feedback and MARS's separate admission/execution layers.
[Python's stream contract](https://docs.python.org/3.11/library/asyncio-stream.html#asyncio.StreamWriter.wait_closed)
defines connection closure; it does not establish GUI consumption, hence the
following serialized main-thread request requirement. Recent
[DLFP results](https://arxiv.org/abs/2609.38386v1) reinforce this measurement
boundary: a scheduler interval need not measure completed GPU work. No scheduler
algorithm or published speedup from these references is claimed here.
Keep every failed case failed and retain its original deadline and quality.
The new policy must earn a new acceptance result; it cannot revise the old one.

**Later 25 October feedback:** the first live cooperative-policy attempt passed
initial admission and ran two real IQ3_S requests with its owned control window
in the foreground. Its readiness observation recorded healthy control progress,
fresh resource headroom and foreground process CPU above the old 0.05-core
recovery limit. This supports the narrow distinction the candidate was designed
to test; it does not establish arbitrary application responsiveness.

That fifth full attempt still **failed**: the model wrote correct per-item
amounts but incorrect unit and grand totals. The unchanged report check caught
the error before worker replacement, and normal shutdown released the owned
model and preserved the failed task. Initial admission is therefore supported;
complete-task and replacement acceptance were still outstanding at that point.

**Next adjustment:** make correctable tool proposals part of the existing
feedback path. The bounded recovery adapter deliberately refuses to overwrite
a completed file effect. Validate a proposed report before dispatching its
write, return diagnostic feedback through Hermes' existing native tool-result
loop, and retain rejected proposals separately from completed effects. Reuse
the shared `Verdict` contract and the existing eight-request budget and whole-task
deadline. Preserve the original prompt, IQ3_S quality, independent final oracle,
and exactly one dispatched report write. Do not wrap the agent in a second
conversation or retry loop, or silently repair its file outside the agent.

This follows established
[tool argument validation and bounded correction](https://pydantic.dev/docs/ai/tools-toolsets/tools-advanced/#tool-retries)
and the project's existing feedback design. Pydantic AI is a design reference,
not a new dependency; implementation uses the pinned Hermes public middleware.
Bind the validator identity to the durable task, preserve rejection feedback
across restart, and keep interrupted or uncertain effects blocked. Test a wrong
proposal followed by correction before the next source-bound full trial. The
fifth failure remains failed even if its successor succeeds.

**Sixth development trial: bounded recovery passed.** The successor completed
the real control-window/IQ3_S/installed-Hermes sequence with validation enabled:
two actual Resume commands, a verified report checkpoint, replacement of that
worker, completion from the preserved conversation and normal final Stop.
Independent terminal review passed 42 checks. Three real model requests produced
one correct report write; the replacement preserved its bytes and the completed
tool results. Both native model lifetimes and all retained controls and children
closed cleanly. The original prompt, deadline and quality settings were retained.

Both readiness observations belonged to their current intent generations and
passed the cooperative progress/resource checks. The first also admitted above
the old foreground-CPU recovery floor. This qualifies that bounded development
composition, not the complete M2 milestone or unrelated foreground applications.
The real model proposed a correct report on its first try, so this run does not
prove real-model correction. A separate installed-Hermes synthetic-provider
fixture exercised rejection, native feedback, correction and one actual write.

**Next priority: promote and qualify the installed composition.** Move the
reviewed control components into one maintained package with qualified imports,
preserved sources, citations and existing tests. Keep a library-only slice
clearly separate from a runnable desktop host. Then parameterize the existing
host/backend composition, preserve retained startup pipes and process ownership,
and qualify the installed wheel outside its source checkout. Packaging changes
cannot inherit a previous runtime's live qualification without checking the
changed launch/import path. Avoid a second miniature task runner or another copy
of the private experiment layout. Interface close/reopen, meaningful terminal
status text, cancellation, busy/quiet bursts and longer service use remain M2
work; computer reboot and broad desktop workloads retain their separate gates.

**Installation feedback:** use one complete installed composition, with the
existing host and GUI sharing the same full Python environment. Inspection of
the pinned CPython Windows launcher and a bounded process probe confirmed that
an ordinary virtual-environment launcher adds a process between the retained
launcher and the executing GUI. Keep the exact process/window ownership checks;
do not replace them with process discovery. Verify the child's installed import
closure, including package initializers, before acquiring its GUI resources.
The first installed task profile remains the qualified IQ3_S orders-report
workflow; packaging it does not establish arbitrary agent tasks.
For the first installed interface, the window's X minimizes the same owned
window to the taskbar, where it can be restored; Stop remains explicit shutdown.
Qualify that behavior without presenting it as window destruction/reopening or
process-restart recovery. Those broader interface-survival gates remain open.

The actual installation also exposed a packaging constraint: the selected
worker Python was externally managed, so ordinary package installation was
refused. Preserve that failure and the existing managed installation. Reuse
Astral's documented standalone archive deployment in a dedicated directory,
then verify the exact distribution, executable, installed wheel and actual
process identity before the live trials. Do not weaken ownership checks or add
another package bootstrap to work around the refusal. Archive variants must
be checked explicitly: the first archive had a different executable hash and
was withheld from execution. This is a deployment adjustment, not a model,
quality, task-budget or acceptance change. Sources and the supported procedure
belong in the [deployment guide](docs/installed-desktop.md).

**Installed reference qualification, 25 October:** the regular package passed
separate cold and full Windows trials. Independent terminal review passed 35
cold checks and 47 full checks. The cold case acknowledged Pause, minimized and
restored the same window, then stopped without model calls or file effects.
The full case made three real IQ3_S requests, wrote one independently checked
report, replaced the worker at a verified checkpoint and completed from the
saved task without repeating that write. The original quality, eight-request
allowance and 900-second deadline were preserved. Both native model instances,
workers, GUI and connections completed normal owned cleanup. The
[installed acceptance record](provenance/installed-desktop/acceptance/README.md)
binds this result to its exact package and deployment; it is not full M2,
computer-reboot, gaming-performance or general-task acceptance.

**Publication feedback:** fresh CI found test assumptions that the local run did
not expose: temporary-directory aliases on Windows/macOS and Python 3.12's
additional AST fields. The repaired fixtures use canonical temporary paths and
an explicitly bounded AST comparison, preserving the original expected hashes,
runtime checks and historical live receipt. The publication gate passed in
[PR #18](https://github.com/midhatn/adaptive-inference/pull/18):
all 14 checks passed on `de735ddedaad02703c6c379fca91287219644316`, and
the successor source archive verified 681 files against Git and all 52 runtime
modules against the accepted wheel. The merged tree is the unchanged reference
for the following interface work. These fixture repairs do not establish a new
model or desktop result.

The trial also exposed a usability issue: the first Stop click after task
completion did not register, while a second click completed normal Stop. Both
observations remain in that version's record. The follow-up reproduced the
interaction with background status polling and reused the existing serialized
channel to retain one local user command. Recording and owner acknowledgement
remain distinct; there are no parallel requests or automatic mutation retries.

**Retained-command successor accepted, 25 October:** the new installed cold and
full cases passed 38 and 50 independent terminal checks. Cold used one Pause and
one Stop click with no model launch. Full used one click for each of two Resumes
and one Stop after completion, with three real IQ3_S requests, one correct report
write, preserved worker-restart progress and normal cleanup. The
[successor record](provenance/desktop-control-intent/acceptance/README.md) binds the
actual package and complete result. The original quality and budgets are intact;
only the client changed among 52 runtime modules. The deliberate status-ordering
tests and the real GUI trials supply separate evidence: the live clicks were not
proven to overlap a poll. These results do not establish universal input
reliability, broader foreground performance or full M2. Safe task expiry was the
next gate and is recorded separately below.

**Publication test feedback:** one Windows CI job failed an existing intent test
while the other 13 jobs passed. A controlled delayed-authority reproduction
exposed its invalid assumption: a bounded `pending` response can arrive before
the retained Resume operation finishes and activates intent. The exact original
CI timing was not captured. Tests of completed activation must await that exact
retained operation; tests of pending replies must keep the distinction visible.
Keep the production response timeout and freshness limits unchanged, preserve
the failed CI run, and require fresh exact-head CI after the fixture repair.

The repair then passed 48 relevant checks on Python 3.11 and 3.12, and an
independent 48-check replay against the installed runtime. Restoring the old
premature helper made the new regression fail as intended. All 14 CI checks
passed on `26cc60dc4bc0f3b314cecc7aa05bf4913808a299` in
[PR #19](https://github.com/midhatn/adaptive-inference/pull/19), which merged with
the exact tested tree. The final source archive verified 694 files; the live
wheel and all 52 runtime modules were unchanged by this fixture repair.

Keep the ordinary host's lifetime independent of that task's deadline and the
qualification supervisor's emergency bound. After verified task completion it
can remain parked until an actual Stop. Preserve bounded task/qualification
checks and truthful unresolved-cleanup reporting. Each changed deployment must
earn its own relevant acceptance; the installed reference result does not
transfer automatically to different imports, launch paths or control behavior.
The first report still has its original 900-second task budget. The predecessor
recovery contract treated pending expiry as failure. The later
[paused-expiry qualification](provenance/paused-budget-expiry/acceptance/README.md)
accepts only an already verified safe Pause: the original budget is sealed, saved
work remains pending, and the controller stays available until Stop. Active or
uncertain expiry still fails. Explicit continuation and ordinary task use require
their own gates before the complete always-on M2 experience can be claimed.

Independent composition tests completed both simulated cases, then exposed a
watchdog defect: a failed diagnostic write could prevent the emergency exit.
The corrected runner now makes termination independent of reporting, stays armed
through final teardown and refuses a truncated event ledger. Both the corrected
runner and its successor composition passed independent CPU review. These are
qualification-harness fixes; passing simulated cases cannot replace the separate
native/IQ3_S acceptance gate.

Control-interface review also reproduced two defects before integration: a
historical Resume request could revive intent after a later Pause, and cancellation
before a connection handler's first instruction could abandon its stream. Reuse
the existing durable mailbox as command authority and retain accepted connection
cleanup independently of handler execution. Preserve both failures and qualify
the actual mailbox adapter before trusting fake-runtime component results.

For the original conservative UI path, use the existing local launch/control
and standard window facilities. Bind explicit intent to the project's exact owned window and one
authenticated runner/task. Remove only its own recent-input block; keep CPU,
memory, observation and native-ownership checks. Do not exempt a whole browser.
Fresh window/session verification is separate from task-lifetime intent, so a
long valid request does not silently lose priority to an unrelated short timer.
Closing the interface preserves the task and host. The implementation and live
window-switch/reopen checks remain required before claiming this experience.

Timing review also found that a static backend revision can retain speed
estimates across a replacement owner's different cache configuration. Reuse
the existing learner with a runtime context established before admission.
Capture the actual execution's learner after admission; an old completion must
not train the replacement. Preserve existing queued arrival/rank accounting
and distinguish its arrival prediction from the eventual execution context.
This is runtime bookkeeping, not a new statistical scheduling algorithm.

Required work:

- Maintain a trusted host demand record: direct user AI request, autonomous
  background task, delegated child, auxiliary request or protected tool.
- Distinguish typing a request into the AI interface from unrelated foreground
  work. The present conservative gate can block its own interactive request;
  fix that with explicit host intent, not a blanket process-name exemption or
  model-generated priority claim.
- Persist task lineage, class and resource profile across host/plugin restarts.
  Classification must not expand tool permissions.
- Store explicit user preferences and per-agent work profiles separately from
  learned timings. Start with foreground priority and a clear control for
  prioritizing the user's current AI task. Optional personalization stays local,
  inspectable and resettable; preferences cannot bypass feasibility or ownership.
- Keep deliberate waiting outside provider execution. Separate active-compute
  limits, admitted attempts, storage limits and any optional elapsed task budget.
  Long foreground activity must not lose a safely waiting task or reset its
  accounting.
- Restore a model only when actual demand exists. Add measured cooldown/minimum
  residency rules so brief quiet intervals do not cause repeated reloads.
- Invalidate or partition timing history when a native owner change alters the
  effective runtime or cache configuration. Fresh restoration must not inherit
  incompatible timing assumptions; richer calibration belongs to M8.
- Retain wait age/service accounting across immediate deferrals. Fairness applies
  when capacity is available; it cannot force work during unsafe contention.
- Expose Start, Status, Pause, Resume, Cancel and Stop through one understandable
  interface. Explain the current state and the next condition needed to proceed.
- Reconcile ownership on startup, isolate the supported profile, bound logs and
  task storage, and provide configuration/state migration and rollback.

Suggested user-facing states are **Working**, **Waiting while you use the
computer**, **Running a tool**, **Restoring the model**, **Needs verification**,
**Finished** and **Stopped**. Cancellation and failed outcomes must also remain
visible. An interface closing and the background service stopping are distinct,
explicit operations.

**Done means:** normal use requires no private receipt-file editing or manual
backend juggling. Closing/reopening the interface preserves the task; repeated
busy/quiet bursts do not reload an unused model; direct user AI requests do not
block themselves; cancellation reaches the intended task; shutdown releases only
owned resources. Missing model metadata cannot silently select a different
context or quality configuration.

### M3 — Protect actual desktop activity

**User result:** browsing, video playback, gaming and ordinary work coexist with
background progress within declared responsiveness budgets.

**First measured comparison:** after reference-alpha delivery, use the
[local video observation example](examples/validation/video_coexistence/README.md)
for a no-AI baseline, one matched adaptive IQ3_S inventory task, and a following
no-AI baseline. Keep the original 1080p60 clip, browser/display/power settings,
10-second warm-up and 180-second requested measurement window. Retain actual
elapsed times. The adaptive case keeps one Resume, one normal Stop, the original
900-second execution budget and 2,700-second outer limit. Require more than
60 seconds of passive foreground playback, correct task completion and exactly
one output write after ordinary handback.

Freeze these initial video targets before measurement: dropped frames at most
0.5%, adaptive regression at most 0.25 percentage points, and no independently
observed display stall of 250 ms or longer. A display-stall verdict requires
valid process/layer attribution and time alignment from the external capture;
otherwise that result is unknown. Browser callback gaps are not display stalls.
Observe admission closure against the proposed two-second onset target, drain,
actual release/restoration, sustained protection and useful task progress
separately. Passing the video page alone does not pass this comparison or M3.

The page and bounded parent/observer have passed component checks and independent
review, as recorded in the [evidence ledger](docs/evidence.md#video-coexistence-preparation).
The first physical no-AI baseline completed on 1 November: 59 of 10,800 frames
dropped over 180.001 seconds (0.546296%), exceeding the fixed 0.5% target.
Its valid, unchanged playback record remains a measured negative control, not a
qualified quality baseline. The subsequent [adaptive diagnostic and following
control](docs/evidence.md#first-adaptive-video-diagnostic) are now closed. The
unchanged inventory task passed all 19 terminal checks with three provider calls,
one correct physical write and owned cleanup. However, that write occurred before
video Start, not after handback. A delayed Start missed the capture window, and
the actual browser viewport differed from the original control after reboot.
During measured playback, sampled admission stayed closed; restoration overlapped
the final portion, but no provider request did. This is useful bounded evidence,
not the intended complete handoff comparison.

The adaptive browser dropped 26/10,799 frames (0.240763%); the planned following
no-AI control at the same smaller viewport dropped 21/10,799 (0.194462%). Both
meet the absolute drop target for their own observations. Their descriptive
difference is not a matched-regression acceptance or a causal performance claim.
The original failed control and unknown physical-stall attribution remain intact.

**Second sequence closed:** the [three-condition follow-up](docs/evidence.md#second-video-sequence)
kept the same actual 1536×730 playback viewport across its two controls and
adaptive run. Dropped frames were respectively 33/10,801 (0.305527%),
30/10,799 (0.277804%) and 33/10,800 (0.305556%). The original IQ3_S task again
passed all 19 terminal checks, with three provider calls, one correct physical
write after ordinary handback and normal owned cleanup. No provider request
overlapped measured video, although native restoration/release did. This does
not qualify the complete comparison:
bringing Chrome forward unexpectedly restored its smaller window, and repairing
that geometry delayed Start to 65.880 seconds after capture creation. The
unchanged capture ended before the measurement finished. Both timing failure
and unknown video-surface attribution remain explicit; good browser counters
do not override either.

**Inert operator rehearsal passed:** a fresh paused controller and unstarted
video page completed ordinary Alt+Tab switching without geometry repair. Both
returns to Chrome preserved its maximized 1536×816 whole-window bounds, full
video area and reachable Start. These are window bounds, not a new browser
viewport measurement. Independent closed-record review confirmed zero provider
calls, no native-engine launch and normal cleanup. The [record](provenance/video-coexistence/inert-focus-switch-2026-11-01.json)
separates operator observations from reviewed process records. No timing margin
or playback result was measured; keep the cold rehearsal task closed.

The procedure reuses Microsoft's [Alt+Tab task switching](https://support.microsoft.com/en-us/windows/experience/how-to-multitask-in-windows)
and distinction between [showing and restoring a window](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-showwindow).
Recheck actual geometry after setup changes, then use ordinary switching without
an activation/resize repair in the timed sequence. The 20-second capture lead,
quality, budgets, clip, post-handback write and acceptance thresholds remain.

**Next diagnostic:** establish whether an existing graphics trace can identify
the actual video presentation path before another coexistence comparison. The
retained PresentMon CSV cannot retrospectively prove that attribution. Reuse a
short no-inference [WPT/GPUView feasibility sample](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/using-gpuview)
and [Chrome player diagnostics](https://developer.chrome.com/docs/devtools/media-panel),
if their actual recording requirements can be met; require a demonstrated
video-to-presentation-to-monitor relationship. An overlay mode alone is
insufficient. Keep recording ownership explicit and never stop an unknown trace.
If attribution remains unavailable, report it as unknown. This does not repair
the previous incomplete capture or authorize replaying its consumed attempts.

Do not keep replaying the inventory task to chase green counters. Preserve this
closed sequence and its independent review. The separately scoped installed
application-restart trial in [PR #31](https://github.com/midhatn/adaptive-inference/pull/31)
has now passed at source `6ac601546daf32d96e38b6689a5818e4cc8dafa8`, after its
68 affected checks, complete 1,344-test suite, package verification and all
14 original hosted jobs/12 distribution checks. Its saved-read, original-budget,
single-write and read-only-result evidence is recorded in [M5](#m5--survive-application-and-computer-lifecycle-changes).
That scope merged in PR #31 after combined-source validation and all 14 original
head jobs/12 distribution checks passed. Do not re-stage or replay the consumed trial. M3 remains open;
lifecycle progress does not waive its capture or foreground-quality gates.
Broader daily-use qualification still depends on those gates and useful-tool work.

Do not change scheduling merely because restoration occurred during passive
video: useful background work within the foreground quality budget is the goal.
The existing research identifies optional status-only [Windows media-session
observation](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager)
and supported [GPU-engine counters](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/)
if a controlled comparison shows missing inputs. A media-control session does
not prove foreground-tab identity or available compute. Start such observation
without changing decisions; do not park
unconditionally for every playing media session. After M3's bounded comparison,
continue useful tool handoff and installed-agent restart recovery as planned.
Use existing task acceptance and lifecycle evidence for the terminal projection.
Add a passive-media signal only if this comparison demonstrates a missing input;
do not replace useful resource adaptation with unconditional parking during all
media playback. This bounded test is separate from the later autonomous H3 test.

Extend observation beyond the foreground PID's CPU counter and recent input.
Account for relevant renderer/helper processes, GPU utilization and contention,
memory pressure and, where useful, CPU load, disk I/O, battery and thermal state.
Free VRAM alone does not establish that the GPU has spare execution capacity.

Use stable process identities and supported platform signals. Shared or detached
helpers require conservative attribution. Observe activity and resource counters;
do not collect keystroke contents, browsing history or screenshots as background
telemetry.

Evaluate separate workloads: interactive browsing, GPU-heavy graphics, video
playback, CPU-heavy work, memory pressure and rapid switching between them.
Measure each with suitable latency, frame-time, dropped-frame or task-progress
metrics. Compare no-background-AI, uncontrolled-AI and controlled conditions
where appropriate, retaining identical model quality.

**Done means:** declared per-workload budgets pass, background work progresses
when sustained safe capacity returns, and release/recovery delays are reported.
The existing animation's 25-ms p95 budget is not automatically a gaming or
video-playback budget. Set applicable targets before each comparison, retain
failed results and revise targets explicitly rather than changing them to label
an existing run successful.

If finishing a full generation takes too long to meet a practical foreground
budget, acknowledged native cancellation or a safe suspension point becomes
functional work for the reference backend. A canceled HTTP connection does not
prove native cancellation. Preserve task/output ownership and do not repeat
emitted output or tool effects. Lowering model quality is not the remedy.

### M4 — Let the agent hand resources to useful tools

**User result:** an agent can compile code or run a supported GPU step, then
continue its original task automatically.

**Current bounded implementation:** the [compiler recipe](docs/compiler-tool-recipe.md)
connects authorized Hermes dispatch to the existing host tool grant,
owned compiler/test subtree and durable feedback. It reuses CMake/CTest and current
ownership APIs. The real compile/test, SDK integration and one unchanged IQ3_S
model task now have scoped evidence below. A joined compiler error is useful feedback;
uncertain process cleanup remains fenced. Work proceeds in an isolated source
checkout while the separately installed reboot candidate stays fixed. General terminal access is not
enabled through the accepted file-only worker contract.

The [actual compiler component](provenance/compiler/component-validation-2026-11-02.json)
now has a checked LLVM/CMake/CTest success and a separate checked compilation
failure, with retained children joined and empty owned jobs. Scripted foreground
and resource inputs keep that result below physical handoff qualification. The
isolated source now connects the bounded worker HTTP client to the selected
host's durable operation, interrupts the compiler before waiting for a worker
Stop acknowledgement, and checks compiler receipts at completion/reopening.
Duplicate native call IDs are refused before a new effect; historical receipt
deadlines are checked against their original operation history. Review also
found two integration blockers in the earlier file-task consumer: its provider
audit rejected the compiler tool, and its continuation effect-file comparison
omitted compiler receipts. Both paths now use the explicit compiler contract.
Continue releases its transition fence before worker readiness, and failed
handover cleanup retains compiler joins before closing the native host.

The complete local suite passed 1,499 tests, historical-source checks passed,
and the actual readonly host SDK reader passed with explicit dependencies and
an isolated initialization home. The [fixed-template native run](provenance/compiler/template-native-validation-2026-11-02.json)
produced exact `23 units`, passed CTest and released all owned processes.
These component results use scripted resource inputs and do not qualify a model
handoff. The [local package and installation](provenance/compiler/local-validation-2026-11-02.json)
and the [actual installed SDK workflow](provenance/compiler/installed-sdk-evidence-2026-11-02.json)
have now supplied the next evidence: real compiler failure reached the following
provider request, corrected source passed CTest, and the same task completed.
The provider replies remained scripted. The full harness failed its final file
comparison; an independent closed audit verified the workflow, and a disposable
copy reproduced the readonly SQLite reader creating WAL bookkeeping files.
Keep the original failure and the narrower acceptance separate. Future closed
audits must retain before/after inventories and respect SQLite's WAL state;
immutable reads are for verified closed copies, never live agent databases.
The [repository-contained compiler task](examples/tasks/compiler-stdout/README.md)
and optional ordinary setup input now have nine focused checks and an actual
setup-generation check against the unchanged installed runtime. Candidate
`414b767` in PR #35 passed its original 14 hosted jobs, 12 portable core-test
steps and 12 distribution checks.

The first [physical compiler task](provenance/compiler/physical-compiler-evidence-2026-11-02.json)
completed with two real IQ3_S requests and one successful compiler operation.
Native inference exited before the tool grant; configure/build/CTest produced
exact `23 units`, then a fresh native owner served the final model request.
Independent closed review verifies normal owned cleanup and the unchanged
900-second deadline. This is the first real-model compiler result, not complete M4.

**Plan adjustment from that attempt:** the full checker wrongly required
reboot-specific budget metadata for the ordinary CLI; a separate diagnosis
verified its same-boot fixed deadline. The strict foreground overlap check also
failed because the compound UI action's after-observation came after request 1
ended. The independent status observer failed during shutdown. Preserve these
outcomes. The [fresh second trial](provenance/compiler/physical-foreground-compiler-2026-11-02.json)
used one foreground input with immediate observations and a prospective
ordinary-budget audit, retaining the same onset predicate, runtime, model
quality and budgets. It passed 44 primary checks and 34 independent checks:
actual first-request overlap, foreground hold through parking, native release,
one successful compiler operation, durable feedback in request 2, restoration
and normal Stop. Its independent observer again failed during shutdown. Keep
both consumed tasks closed and preserve that failure. This qualifies the bounded
compiler/foreground workflow, not desktop performance or all M4 outcomes.

**Next useful-tool increment:** the [fixed GPU video recipe](docs/video-tool-recipe.md)
reuses the existing checked encode/probe/decode commands, FFmpeg's documented
frame-counting oracle and the current retained process owner. The
[actual-tool component gate](provenance/video-tool/native-component-2026-11-02.json)
passed with FFmpeg/FFprobe 8.1.1 and all owned processes joined; its native
adapter and resource observations were scripted. Source now connects the
explicit video task to the same authorization, feedback and completion path.
Review found and corrected the two ordinary saved-result/new-task gates that
still checked compiler capability only. Those gates now passed separately:
[1,541 core tests and package/install checks](provenance/video-tool/local-validation-2026-11-02.json),
[installed SDK dispatch with scripted replies](provenance/video-tool/installed-sdk-evidence-2026-11-02.json),
and a [real IQ3_S foreground/video task](provenance/video-tool/physical-foreground-video-2026-11-02.json)
with 47 passing primary checks. Its full action bracket and 87 matching activity
samples establish the bounded foreground hold through parking. Model resources
were released before video execution; the restored model consumed the saved
result. The observer's shutdown failure remains separate. The
[first video attempt](provenance/video-tool/physical-video-evidence-2026-11-02.json)
missed the foreground action; preserve it. The fresh trial changed observation
timing only, keeping runtime, quality, budgets and the onset predicate fixed.

**Installed safe-worker restart accepted:** the [separate SDK gate](provenance/video-tool/installed-worker-restart-2026-11-02.json)
completed one actual video operation, saved its receipt/native feedback, stopped
the first worker cooperatively and completed with a replacement worker. The
same task/session, original deadline and cumulative request accounting were
preserved; the video was not repeated. An independent 58-check review passed.
Provider replies and resource observations were scripted. This qualifies a
same-host safe checkpoint, not abrupt worker loss or an actual-model restart.

**Completed-feedback component accepted:** the existing explicit reconciliation
command now repairs an already completed compiler/video operation whose native
feedback is missing. Ten new tests and 49 related tests passed, followed by all
1,557 local core tests with no failures or skips. An independent source review
confirmed reuse of the original operation proof, artifact checks and native turn
lease. A repeated repair recognizes the exact existing result instead of
dispatching another tool operation. These tests use inert tools and simulated
native-lease methods; they do not establish installed worker-loss recovery.

**Installed SDK trial completed:** a fresh worker exited immediately after durable
tool completion and before native feedback. Ordinary reconciliation restored the
exact result and a replacement finished under the original task/deadline, with
one actual video and two scripted provider requests in total. Independent closed
review passed 99 checks with 74 original case files unchanged; the
[record](provenance/recipe-reconciliation/installed-worker-loss-2026-11-02.json)
preserves its scope and the first failed attempt. The first attempt failed in its
private checker: a raw SQL projection omitted a message identity that the pinned
Hermes reader derives. The successor reuses the existing read-only SDK reader;
it preserves the original failure, all task limits and all runtime sources.

**Next:** handle pending effects with exact retained
terminal receipts and qualify active-tool interruption and unchanged IQ3_S
recovery. Unknown effects or unconfirmed cleanup must remain unresolved. Keep
automatic host recovery separate until its integration is tested. The safe-restart task is
closed and must not be replayed. Keep one useful-tool family per
deployment in this first increment; cross-family switching remains a later
integration gate. Observer shutdown diagnosis and successful physical reboot
continuation retain their separate gates. This small recipe
does not replace the named model-bearing media test or its tuning/baseline gates.

The pending-effect implementation reuses the existing TaskStore
`reconcile_operation` and native-first repair sequence. A read-only host accessor
exposes an already terminal, joined tool result before the old binding is
retired. The reconciler must prove that result belongs to the original durable
operation, preserve its original deadline and append the exact missing journal
and conversation records once. The saved-evidence reader must recognize only an
exact `operation_reconciled` record with `resolution: completed`, alongside the
existing completed-operation form. No new HTTP endpoint, effect retry or task
allowance follows from this work. Component validation passed 104 distinct tests,
including 15 new tests, and independent source/evidence review. Two initial incorrect
test expectations were corrected without changing runtime behavior; that attempt is
retained. The [local validation record](provenance/pending-tool-recovery/local-validation-2026-11-02.json)
passed 24 source-preservation checks, all 1,578 local core tests in 709.750 seconds,
all 16 remaining workflow commands, 1,403-file/77-module package verification and
a fresh isolated installation. The [installed SDK pending-effect trial](provenance/pending-tool-recovery/installed-worker-loss-2026-11-02.json)
then completed: the first worker exited with code 86 after the host finished one
actual video operation and before recording completion in the task journal; the
coordinator exported `CompilerHost.terminal_receipt` after the worker joined and
before stopping the mailbox runtime or retiring the host binding, ran ordinary
reconciliation, and finished the task with a replacement worker under the original
900-second deadline. Independent closed review passed 99 checks with 74 original
case files unchanged. This increment's next gate was automatic desktop recovery
through the same verified host export and reconciliation path; the subsequent
automatic SDK and unchanged-IQ3_S results are recorded below. Interruption during
active tool execution remains a subsequent gate.

**Automatic desktop recovery result:** `DesktopComposition` now runs that verified
export, reconcile and replacement sequence itself, through a narrow recovered-state
lifecycle entry that keeps the task, session, original deadline, counters, reopen
context and durable budget. The first complete local suite found two test-double
errors (bare `object()` hosts without `lifecycle()`); tests were corrected, runtime
unchanged, and the failed run retained. The [local validation record](provenance/automatic-tool-recovery/local-validation-2026-11-08.json)
then passed 1,595 core tests and all 16 remaining workflow commands. The
[installed SDK trial](provenance/automatic-tool-recovery/installed-worker-loss-2026-11-08.json)
(21 closed-review checks) and the [physical IQ3_S foreground trial](provenance/automatic-tool-recovery/physical-foreground-recovery-2026-11-08.json)
(49 closed-audit checks, two earlier failed attempts retained) both completed with
automatic recovery after worker exit 86. Next: diagnose the retained observer
shutdown failure, then qualify interruption during an active tool. Host loss and
the M5 restart/reboot gates remain separate.

**Validation adjustment:** the [original video CI](provenance/video-tool/hosted-ci-timeout-2026-11-02.json)
closed with all 12 core-test steps passing, but two final distribution checks
were cancelled at the whole-job 15-minute limit. Preserve those failures. Give
all portable jobs the existing Windows allowance of 30 minutes and observe the
new commit's original runs. Do not change test assertions, task/recipe limits
or claim a pass for the two interrupted checks.

The named end-to-end media gate is the
[Adaptive-Hermes-Media-Autonomous Test](docs/adaptive-hermes-media-autonomous-test.md).
It preserves the autonomous Hermes supervisor/worker, IQ3_S, Turbo Q8_0 reference,
H3 Ref2VA Q8 video, verified cleanup and independent output-review requirements
from the retained media experiment. Its two-image/two-video/four-worker and
four-hour bounds are separate from the smaller M2 examples. This canonical
integration is planned, not passed. Preserve bounded self-correction, but do not
manually steer the agent through a running attempt to produce a success.

At that milestone's preflight, apply the newest stable supported version
requirement to the **entire participating software stack**: Adaptive Inference,
every engine and agent, orchestration/delegation plugins, custom nodes, tool
servers, runtimes and resolved dependencies, benchmark/quality tools, and the
supported host/driver environment. For active Linux/Colab runs, `ggml-org/llama.cpp`
`b13171` (`88405c1af`) is the verified minimum for native `qwen4exp`/PLE/`Q2_0` and
Router Mode parity (while historical Strata 0.2.6 remains only a minimum for
retained Windows/legacy Strata compositions); any engine or agent actually used
follows the same test-time freshness rule. Record official
sources, check dates, chosen and available versions, exact identities and any
compatibility exceptions. An older component cannot silently count as an
all-latest result. Freeze the resolved versions for comparable tuning and the
attempt while keeping the same IQ3_S, Turbo Q8_0 and H3 model assets. Recheck before
the final attempt and requalify affected checks if a newer release is adopted;
historical pinned replays remain explicitly labeled reproductions.
Compare ancestry first: retain and explicitly identify a verified newer upstream
revision when needed for required adapter capabilities, rather than silently
downgrading it to an older release tag.
Qualify each engine first, then co-optimize the **complete autonomous workflow
without Adaptive Inference** before freezing and qualifying its unattended
baseline. Introduce and tune the adaptive variant only afterward, with separate
development runs. Compare frozen variants under matched conditions and unchanged
quality, including a restored baseline control and independently reviewed results.
Neither Codex nor the user may coach, repair or manually hand resources between
engines during a measured attempt; intervention disqualifies an autonomous pass.
An absent or failed autonomous reference cannot support a comparative improvement
claim. Include separate checks of visual/audio realism and sound/video
synchronization. The named test documents the baseline, comparison, measurement
and rollback requirements. Assess Hermes's official
advanced-delegation provider for reusable profile routing instead of adding a
new router; every test route must retain the same local IQ3_S contract and the
existing resource, lifecycle and sequential-worker requirements.

Connect actual agent tool dispatch to the existing ownership and handoff
contract. The current supervisor-chosen video test is a starting point; the
agent-host integration must declare and request the tool's needs.

Begin with a small set of useful resource recipes:

| Recipe | Required acceptance |
| --- | --- |
| Compiler and tests | Bound CPU parallelism and RAM/commit demand; build a real artifact and verify its execution or test results. |
| Video encode/probe/decode | Bound GPU/VRAM demand; retain exact job/process identities and independently check the requested output. |
| Persistent application job | Track an exact job identifier, supported cancellation and completion through its documented API; do not treat an application process existing as job success. |
| Model-bearing media or secondary engine | Establish actual format, quality, lifecycle and device support before admitting a real model test. Until then retain a fixture/configuration-only label. |

Recipes declare requirements, preflight checks, interruption behavior, maximum
scope, effect type, artifact validation and recovery evidence. Add CPU/thread,
disk-space/I/O and device constraints when the workload needs them.

**Done means:** success, tool failure, cancellation, renewed foreground activity
and worker death produce truthful outcomes. All admitted descendants/jobs are
tracked, and inference does not resume over an unconfirmed tool owner. A tool
cannot hold the model's resource grant while waiting on that same model. Stale
telemetry or expired ownership does not authorize a new action.

Initial use can serialize heavy work. General parallel allocation is optional
until it has an explicit resource model and convincing benefit. The gateway
does not become an arbitrary shell-execution endpoint.

### M5 — Survive application and computer lifecycle changes

**Physical restart feedback — 2 November 2026:** the
[first normal Windows Restart attempt](provenance/installed-reopen/reboot-budget/physical-restart-expired-2026-11-02.json)
preserved the completed first task and the second task's confirmed read, but its
original allowance expired before postboot continuation. The installed reader
correctly refused the expired execution before app launch. This attempt does not
satisfy the successful-reboot gate and must not be replayed or given a renewed
deadline. A fresh attempt must include a concrete postboot return path within
the unchanged 900 seconds. Preserve the observer's separate three-timeout result;
add bounded error-stage/numeric diagnostics before another physical observation,
keeping timeout distinct from confirmed connection refusal. M4 compiler/tool
integration can continue independently while this physical gate remains open.

**Installed application path passed, 1 November 2026:** the [recorded IQ3_S
trial](provenance/installed-reopen/application-restart-2026-11-01.json) closed an
unfinished task after one confirmed read and reopened that same task through the
ordinary launcher. The new host started paused; one Resume completed the original
23-unit objective with one physical output write. The saved read was present in
the first resumed request, and the original 900-second deadline and consumed
counters were preserved. Completed-result viewing added no worker/provider call
and changed none of the eight checked canonical files. All three app parents
joined normally; bounded observer shutdown errors remain separately recorded.
This closes the first same-boot application path below, not the complete M5 gate.

**Next lifecycle work:** the current source extends that accepted path to tasks
created later through the running controller. It forwards the original recovery
context, retains the existing task-specific host lock and discovers the two
known plan locations. The meaningful predecessor regression failed at missing
recovery context; 49 affected component checks and 75 source-preservation checks
passed on the extension. See the [bounded record](provenance/installed-reopen/handover-tasks/README.md).
The complete combined suite passed 1,359 tests in 413.619 seconds. Package checks
passed for 1,244 source files/62 runtime modules; both original hosted runs
passed all 14 jobs and 12 distribution checks. The first installed attempt
closed normally after B's read, but its private checker used the wrong JSON
digest for admission records and failed before the remaining Stop gates.
Preserve that [unqualified attempt](provenance/installed-reopen/handover-tasks/first-installed-attempt-2026-11-01.json).
Separate corrected checker copies passed five focused checks and a read-only,
clock-independent diagnostic. A fresh second attempt exposed a product gap:
the SDK advertised four file tools while recovery handles only read/write.
Inventory B chose advertised search, was denied before any tool operation and
exited without a read or safe Stop. Output acceptance then masked that failure.
Preserve the [second failed attempt](provenance/installed-reopen/handover-tasks/second-installed-attempt-2026-11-01.json),
including its unresolved host admission state; neither failed trial may be
reopened or receive a renewed budget.

**Immediate adjustment:** use Hermes' existing public custom toolset API for
read/write, verify the final advertised definitions before conversation, and
apply the existing native success/lease gate before artifact acceptance. Prove
the capability boundary and original-error reporting in focused tests, then
check the real pinned SDK with scripted read/incorrect-write/corrected-write
responses. Keep model, quality, budgets, effect tracking and uncertainty checks
unchanged. The correction passed 35 behavior checks, 80 source checks and the
complete 1,369-test suite; a test-only mutation correction and the failed first
suite are retained in the [integration record](provenance/installed-reopen/tool-capabilities/integration-validation-2026-11-01.json).
**Later-task path accepted, 1 November:** corrected source `b35b631` passed
package verification, all 14 original hosted jobs/12 distribution checks, a
fresh installation and the [actual pinned SDK correction fixture](provenance/installed-reopen/tool-capabilities/installed-sdk-validation-2026-11-01.json).
The separate [IQ3_S application trial](provenance/installed-reopen/handover-tasks/installed-restart-2026-11-01.json)
then completed A and created B through ordinary New task. B's confirmed read
survived safe Stop; a fresh paused app continued the same task with its original
deadline and counters. Three provider calls total, two after reopening,
produced one correct 23-unit write. Completed-result viewing made no call or
write and changed none of the checked A/B/admission bytes. All three app
parents joined normally. Independent closed review accepted this same-boot
scope; both bounded observer shutdown errors and prior failures are retained.
The model, quality, prompt and budgets were unchanged. Do not replay this trial.

**Next lifecycle step:** PR #33 is merged at `3aad3146` with its exact reviewed
tree after all 14 original hosted jobs and 12 distribution checks passed. Implement
the original durable budget policy for changed Windows boots before a separate
actual reboot trial. Reuse existing persisted-expiration and owned transaction
patterns; keep original elapsed-time limits and consumed work across boots.
The [bounded implementation plan](docs/reboot-budget.md) reuses Temporal's fixed
execution-expiry policy and the existing owned TaskStore transaction. Keep the
worker's exact committed-deadline check and use a versioned boot transition;
same-boot reopening must never rebase a deadline.
Start with clean Stop and fresh paused Resume. Crash/uncertain-effect recovery
remains a separate case, and old tasks without expiry metadata stay unchanged.
The first integrated controlled-boot test preserves a confirmed read and finishes
with one write after fresh paused reopening. Explicit Continue must retain the
expired policy only in its sealed predecessor; its separately granted successor
remains outside this first reboot qualification. Complete source/package/installed
gates before a physical reboot. A test-only lock cleanup error was corrected;
the original failed affected-suite result remains retained. The combined
integration passed 123 behavior checks, 104 source-preservation checks and all
1,394 tests in the complete suite. Corrected source `260187a` subsequently passed
package verification of 1,280 source files/63 runtime modules, all 14 original
hosted jobs and 12 distribution checks. Fresh isolated installation and the
[actual pinned SDK fixture](provenance/installed-reopen/reboot-budget/installed-sdk-validation-2026-11-01.json)
passed independent review: four scripted calls retained validation feedback,
produced one correct report and preserved the initial budget across 33 history
rows. Startup consumed allowance before generation. This clears the software
and installation prerequisites for the separately coordinated IQ3_S reboot
trial; it does not qualify that physical transition. Preserve the existing
installed result and its source, and do not repeat these completed gates.
**Publication feedback:** the first PR #34 hosted candidate reached an older
explicit-Continue evidence reader that still hashed the current producer as its
historical version. The [bounded reader correction](provenance/installed-reopen/reboot-budget/harness-reader-correction.json)
uses the existing exact SHA/AST predecessor view; the historical producer pin,
runtime and qualification predicates remain unchanged. Its 52 harness checks
and all 90 provenance checks passed. Include local provenance discovery alongside
core discovery before the next package/publication gate, then require the
corrected head's original hosted checks (completed for `260187a`). The installed
wheel and corrected wheel have identical contents across all 74 members; source
archives and wheel container bytes remain distinct. Preserve the failed head
and private runner failure separately; neither changes earlier runtime results.
Research existing lifecycle/budget implementations first. Do not replay the
accepted application trial or silently reset a saved monotonic deadline. M3's
measured video comparison and M4 useful-tool/media gates remain open; this
result does not waive them.

**User result:** reopening the application or restarting the supported computer
recovers the same objective and completed work.

First integrate ordinary installed-agent startup and task discovery, then test
controller/agent crash, sleep/wake, hibernation and an actual OS reboot as separate
cases. A same-boot worker test is not a reboot test.

The first source increment is [ordinary saved-task reopening](docs/saved-task-reopening.md):
the launcher selects the existing task, creates fresh host/UI bindings and starts
paused with the original deadline, request counters and native history. Accepted
results open read-only without another model request. Reuse the current task
store, safe Stop, mailbox and worker claims; introduce no new recovery framework.
The recorded trial above qualifies this source path with unchanged installed
IQ3_S. Its acceptance required a confirmed read before ordinary Stop, actual
application joins, the same read in the first resumed request, correct remaining
work and exactly one physical output write. A task already
completed before Stop does not satisfy unfinished-task recovery.

Source preflight exposed an ordinary-path prerequisite: safe Stop during an
undispatched resource wait preserves `pending_request`, while the initial saved
selector refused it. The [bounded correction](provenance/installed-reopen/admission-wait-validation-2026-11-01.json)
reuses the existing admission-state, paused-task and fully-flushed-native-tool
checks. It preserves the request until the normal worker rebuild after fresh
Resume, without renewing the deadline or counters. The meaningful regression
first failed at the original selector; the corrected wait/Stop/reopen path and
unknown-dispatch refusal passed, followed by 68 affected component checks.
The corrected complete source suite passed 1,344 tests. Its first attempt used
an unsuitable Windows venv redirector and remains failed; the existing direct
interpreter prerequisite was restored without weakening process-identity checks.
The corrected package and all 14 original head jobs/12 distribution checks
passed before its isolated installation and actual IQ3_S application restart.
Integration with PR #32's fixture fixes passed 83 affected checks, all 1,352
local tests, complete package verification and all 14 original head jobs/12
distribution checks. PR #31 merged at `8396676dcc55ffbbf09e0ff640db9238519a07ea`
with the exact reviewed tree; all 62 runtime modules match the physically tested
source. The later-task extension and supported-tool correction have their own
installed qualification above; neither result broadens the earlier source claim.

This first increment requires a matching original boot/profile/package context
recorded when the task was created. Closed-app time consumes its saved budget;
an expired task cannot receive a fresh 900 seconds through reopening. Preserve
the original archives without backfilling this metadata. Keep reboot and the
other lifecycle cases below separate from this bounded application path.

Persist boot/session identity, trusted task lineage, profile/schema version and
budget policy. A saved monotonic timestamp cannot be reused across a reboot;
reconstruct permitted deadlines from durable policy without silently resetting
consumed attempts or extending a user's limit. Recheck executable, model,
configuration and resource ownership before resuming.

Recovery decisions are explicit:

| Recorded situation | Recovery action |
| --- | --- |
| Safe wait or completed checkpoint | Continue the original task after readiness and identity checks. |
| Uncertain generation | Require reconciliation by default. A host may explicitly enable retry only for a pure-generation callback, retaining consumed attempts and original intent. |
| Uncertain validation or tool effect | Inspect matching outcome evidence, such as its receipt, artifact or external job identifier; otherwise require reconciliation without automatic replay. |
| Changed artifact, foreign owner or incompatible state | Refuse unsafe continuation and present a specific recovery path. |

Support each tool's own reconciliation or idempotency mechanism. A database does
not make arbitrary external actions exactly once. Preserve completed results
through context compaction, and retain references needed to inspect the original
evidence. Corrections must still serve the original user objective.

**Done means:** actual app restart and actual supported OS reboot resume safe
tasks at the correct stage, do not repeat completed effects and expose ambiguous
ones clearly. Startup, stop, uninstall and rollback behavior are documented.
Physical power-loss, storage corruption and backup restoration remain separately
named tests; a normal reboot does not establish them.

### M6 — Qualify a reproducible daily-use release

**User result:** a supported installation can remain available through a normal
working day, with understandable limits and a reliable recovery path.

Combine the accepted M2–M5 capabilities into one product acceptance suite.
Include the named autonomous media test, then separately declared foreground
activity and restart variants of that workflow. A quiet successful render alone
does not demonstrate the combined always-on requirement.
Exercise backend/controller/agent death, stale sensors, lost admission proof,
port or process-identity changes, allocation failure, interrupted tool execution,
disk-full writes, changed artifacts and failed startup.

Use increasing observation windows: a short mixed development run, a proposed
four-hour run, a full-day run and then a proposed 72-hour soak. These durations
are planning targets, not results. Advance only when the previous stage is
stable; an issue may justify a different workload or longer observation.

**Done means:**

- Useful artifacts complete across repeated activity and resource changes.
- Every task is completed, explicitly failed/canceled, safely waiting or awaiting
  verification; no task silently disappears.
- Queues, memory, logs, database growth and owned process counts remain bounded.
- Declared responsiveness and feasible-work fairness budgets pass.
- Shutdown, next startup, state migration and rollback are checked.
- A fresh installation/fork can reproduce the documented supported workflow.
- The release names exact platform, engine, agent, model, configuration, receipts
  and remaining limits.

A useful narrower alpha may be released before M6, with its tested scope visible.
The label **daily-use always-on** requires this gate for the advertised platform.

### M7 — Generalize through capability-tested adapters

**User result:** other agents and engines can adopt the same controller without
duplicating its policy or relying on old PR conversations.

Keep five qualification levels separate: configuration recipe, actual SDK
transport, installed application, real accepted task, and native lifecycle/restart
qualification. A submitted or merged PR is a separate delivery state.

| Lane | Default progression and conditions |
| --- | --- |
| Reference compositions | Retain `0.4.0a1` Windows Strata + Hermes as the preserved historical contract and regression anchor; use `ggml-org/llama.cpp` (`b13171`+) + Hermes (`LlamaCppLinuxAdapter`, default `backend_kind="llamacpp"`) as the active Linux/Colab reference engine (verified `real_end_to_end` and `installed_agent` across dual 16 GB CUDA Linux, Colab T4, and Colab L4 in PRs #46–#47, #49–#53). |
| Next native engine | Evaluate a Windows native `llama.cpp` adapter and Ollama according to exact `IQ3_S`/`qwen4exp`/PLE/`Q2_0`, platform and lifecycle support. Prove each native adapter before expanding several at once. |
| Desktop server | Add LM Studio lifecycle support only through its verified interfaces and exact versions. |
| Higher-throughput servers | Evaluate SGLang and vLLM after deployment/model compatibility is established. The current single-active-request gateway may need capability-aware integration with native batching; do not assume its desktop policy is an efficient datacenter policy. |
| Apple-native execution | MLX-LM requires the actual supported Apple platform and compatible model representation; retain the current evidence level until available. |
| Next agent | Prefer OpenClaw or another host with suitable public durable-session/tool interfaces; qualify one complete continuation port before multiplying recipes. |
| Additional agents | Progress Aider, OpenHands, Continue, Cline, LangGraph and CrewAI by user value and exposed capabilities. Resolve concrete field-loss or tool/recovery gaps before claiming parity. |
| Legacy targets | Retain TGI, Roo Code and AutoGen recipes at their documented compatibility level; recheck upstream maintenance/submission status before new work. |

Every engine adapter advertises capabilities separately: status, drain,
acknowledged cancel, suspension, resource release, fresh capacity, restore,
cache controls and batching. Unsupported actions remain unavailable. Every
agent adapter proves task identity, classification, tool results and continuation.

**Done means for each port:** its applicable shared conformance checks plus its
own real task and native receipts at the claimed level, with preserved quality,
tools, credentials and context behavior. A quality field dropped by a client,
such as a declared reasoning budget, is a parity blocker rather than a cosmetic
difference.

Contract design, fixtures and a thin second adapter can start after M2 stabilizes.
Do not wait for every upstream merge to make the canonical implementation useful.
Do not promise native parity on all hardware or call all matrix targets tested.

### M8 — Improve policy and efficiency after measuring the bottleneck

**User result:** less waiting, fewer expensive reloads and better useful task
completion without sacrificing foreground responsiveness or model quality.

Keep a fast deterministic control loop for current feasibility and ownership.
A slower estimator or optional adviser may rank already-allowed actions. It
cannot grant permissions, waive memory requirements or override an uncertain
operation.

Compare changes incrementally:

1. Calibrate timing and uncertainty by relevant model/runtime/cache conditions;
   expire or partition observations after meaningful owner/configuration changes.
2. Account for total task cost: queueing, generation, tool work, waiting,
   unload/reload, retries and successful completion.
3. Compare demand-aware hysteresis, switching costs, weighted fairness and
   workload-change detection against the existing policy.
4. Where natively supported, evaluate lower-disruption actions such as reducing
   execution concurrency, thread shaping, partial cache relief or safe suspension
   before a full unload. Do not invent an unsupported backend control.
5. Evaluate statistical or contextual selection offline, then in shadow mode
   where proposed actions are logged but do not control resources.
6. Enable a policy only after repeated matched-quality comparisons demonstrate a
   useful benefit including overhead, failures and recovery cost. Keep rollback
   and the deterministic fallback.

The [research notes](docs/research.md), [bibliography](REFERENCES.bib) and
[preserved reference sources](third_party/reference-sources/README.md) already
cover queueing, Peak EWMA, adaptive concurrency, heterogeneous scheduling and
task-level work. Refresh primary sources before choosing a new mechanism.
Published speedups on another workload are not our results.

The [Papers with Code audit](docs/paperswithcode-assessment.md) adds a bounded
implementation path for workload-change detection. Reuse River's maintained
Page-Hinkley API in an optional offline experiment, outside the installed
controller. Compare unchanged eligible execution-time traces with the existing
Peak-EWMA/p90/expiry model. Separate runtime/request cohorts, preserve failures
and sparse-data outcomes, predeclare units and parameters, and evaluate stable,
shifted, recovered and held-out traces for false alarms and detection delay.
Only after that comparison may a separately reviewed shadow observer be added;
alarms must not control admission or invalidate durable task/effect authority.

The [optional offline example](examples/validation/latency_drift/README.md) now
has 22 passing synthetic CPU tests and two independent behavioral checks against
the pinned River 0.26.1 release and unchanged cost estimator. The release differs
from current upstream main; its source identity and BSD license are retained.
This completes the bounded implementation check only. Collect and evaluate
held-out traces with enough observations per cohort before selecting parameters
or proposing a shadow observer; the short IQ3_S lifecycle trial is insufficient.

The same audit retains FlowPrefill's separation of native interruption boundaries
and scheduling triggers as a later M3/M8 comparison. Establish backend support,
actual interruption latency, full state preservation and unchanged model quality
before comparing it with complete drain/unload. The inspected modified vLLM/NIXL
implementation does not establish native Windows/IQ3_S compatibility. These
research steps do not replace or delay the current M2 release and recovery gates.

Jev and Laya are optional research, not prerequisites or enabled dependencies.
The previous Laya experiment established no advantage over the guarded
deterministic baseline. New evaluations using another decision model or hosted
model service are outside the current IQ3_S-only test constraint.

The [cache-state assessment](docs/cache-state-research.md) adds a concrete
efficiency path from the user-supplied Gandalf and cross-model KV papers:

- First qualify same-model session save/restore through the active backend's
  native API (the retained Strata API on the historical Windows composition, or
  `llama-server` slot state save/restore on `ggml-org/llama.cpp`) after the
  current Continue saved task flow. Reuse the engine's native implementation;
  do not build another file format or recovery store.
- Keep optional native cache separate from durable task/effect authority.
  Bind complete hybrid state to one prefix and exact runtime/model identity;
  a missing or refused cache falls back to a clean re-prefill without replaying
  tools or resetting budgets. Saved bytes do not promise identical future tokens.
- Measure total resume cost, foreground delay and actual host/device writes
  before comparing RAM retention, whole-session files and type-aware admission.
  Gandalf informs placement criteria; no SSD-endurance multiplier is claimed here.
- Treat cross-model mapping as an unenabled research lane. Dense-model results
  do not validate the hybrid IQ3_S baseline. Reuse existing implementations only
  after a compatible, separately authorized model-pair evaluation; do not change
  the current model merely to demonstrate a speedup.
- Evaluate [AKV's agent-directed cache operations](docs/cache-state-research.md#akv-agent-directed-cache-operations)
  only through an explicitly capable backend. Preserve cache-operation history
  as well as conversation history, measure actual released memory and task
  quality, and retain the full-workflow baseline. Its current model support does
  not qualify our hybrid IQ3_S stack; no cache operation is enabled by this plan.

These are adopted requirements and acceptance steps, not enabled runtime
capabilities. They do not block M2 or weaken its recovery and cleanup gates.

The [precision assessment](docs/precision-research.md) identifies mixed precision
already present in the retained engine and the existing optional
`STRATA_PF_WMMA=1` expert-prompt path (applicable only to the retained Windows/legacy Strata precision lane). After continuation qualification, evaluate
it on the same IQ3_S assets using control, candidate and restored-control runs,
verified native-child configuration and actual kernel dispatch. Keep task
validators and reasoning/output allowances intact; measure complete task time,
foreground response and resource cost. The reported GPU unlock changes the
performance environment, so record that identity separately and do not infer
an application gain from dense matrix rates or compare old/new timings as a
scheduler-only change. No precision setting is enabled by this plan.

### M9 — Expand hardware only where it helps

**User result:** the same ownership and recovery principles can use additional
supported resources when there is a measured reason.

Investigate AVX-512 and other CPU capabilities through actual supported runtime
builds, then NPU support, additional GPUs, memory/storage tiers or multiple hosts
as separate opportunities. Hardware presence is not proof that a model or its
operators are supported.

For NPU or another accelerator, first establish runtime availability, model and
operator compatibility, precision/quality preservation, measurable overhead and
a fallback. For several hosts or devices, add explicit ownership/fencing,
network-partition handling and recovery; the present local lock is not a
distributed lease.

**Done means for an enabled feature:** an exact supported configuration, useful
measured improvement and intact resource/task guarantees. This lane does not
block a functional single-machine release, and it cannot change the model
baseline silently.

## Rules that apply to every milestone

- **Research before invention:** before solving each new problem, search current
  primary research, GitHub implementations/issues/PRs and official documentation
  for existing solutions. Reuse or adapt a suitable mechanism first. Record what
  was inspected, its revision/date, applicability and licensing; explain the gap
  before adding original work. Recheck relevant prior findings rather than
  repeating completed research or replacing a validated design for novelty.
- **Current model constraint:** all new actual inference qualification uses the
  user's existing IQ3_S model at the established quality baseline. Do not replace
  it with another model or quantization to make a port pass. A backend or
  model-bearing ComfyUI/H3 workflow that cannot meet that constraint stays at
  fixture/configuration evidence until the test scope is explicitly changed.
  Non-model compiler and encode/decode tests remain available.
- **User and task intent:** foreground protection, explicit user requests,
  background progress and tool needs are distinct facts. Do not infer privileges
  from prompt text, a public queue class or an untrusted adviser.
- **Continuity before certainty claims:** keep the original objective and
  acceptance feedback. Correctable output is expected; unknown external effects
  require evidence rather than an optimistic retry.
- **One shared design:** reuse the existing queue, TaskStore, handoff and
  capability contracts. Native/application-specific code is a thin adapter
  where possible.
- **Independent acceptance:** review the actual output and ownership receipts.
  Software tests, fixtures, model runs, foreground measurements and reboot
  tests remain distinct evidence levels.
- **Canonical attribution:** preserve authorship, exact revisions, relevant
  licensed source, notices and local explanations when work is actually used.
  Maintain the standalone reconstruction path; no contributor-review document
  is needed for unused work.
- **Operational boundaries:** do not disturb unrelated applications or silently
  take over an existing model server. Keep credentials and raw private histories
  out of published artifacts. CoS is not part of the execution plan.

## Measurements and stop conditions

Each acceptance plan records the workload and budget before execution.

| Question | Measurements or invariants |
| --- | --- |
| Is the person protected? | Application-appropriate p95/p99/worst-case latency, stalls/dropped frames and observed foreground coverage. |
| Does the task still finish? | Independent artifact acceptance, original objective, completed effects, correction count and end-to-end elapsed time. |
| Did resources actually move? | Exact owner exit/acknowledgement, fresh RAM/commit/VRAM and other relevant capacity, tool identity and resource-return evidence. |
| Is recovery reliable? | Same task/history, correct budget, no duplicate confirmed effect, explicit ambiguity and restart/reboot-specific evidence. |
| Is the policy useful? | Feasible-work wait age, release/resume delay, reload frequency, prediction error and controller overhead. |
| Can it remain installed? | Bounded memory/storage/process growth, clean lifecycle, reproducible install, migrations and rollback. |

Stop or hold an operation when identity, capacity freshness, cancellation outcome,
tool completion or durable state is unknown. If the user's activity consumes the
available budget, remain visibly waiting. If a capability or model format is
unsupported, hold that port without blocking the reference implementation.

A non-regression result is useful. Claim an improvement only against a suitable
comparison that actually exhibited the problem. Do not reduce quality, weaken
checks or hide unsuccessful trials to obtain a milestone pass.

## Release and upstream propagation

Every accepted milestone is independently releasable at its actual scope:

1. Finish the applicable acceptance and independent review. Recheck the final
   source after any fix that can affect the evidence.
2. Save sanitized, allowlisted receipts, failures, limitations and reproduction
   instructions in this repository. Keep private logs and model assets separate.
3. Update contracts, compatibility/evidence tables, changelog, citations and
   version. Verify fresh installation, applicable CI, complete source
   distribution and offline source reconstruction.
4. Publish the canonical commit/release before referring downstream users to it.
5. Refresh the [upstream delivery ledger](docs/upstream-delivery.md) and exact PR
   heads/states. Identify a specific change that belongs in each proposed target
   repository. The list of related PRs is an audit inventory, not a broadcast list.
6. Prepare the smallest mergeable adapter, host fix or scoped documentation
   change for that repository, and validate that actual PR revision with its
   applicable tests. Link only the canonical evidence relevant to that change;
   a canonical result alone does not qualify an unchanged upstream branch.
   Preserve maintainers' contribution requirements and merge control. Where an
   upstream contribution is unavailable, retain a supported canonical adapter
   when feasible; do not let that delay the core product.
7. Record resulting commits, tests, comment URLs and adoption status. Retire
   an overlay only after upstream replacement passes the same relevant contracts.

### Target-specific propagation gate

Propagate a result to an upstream PR only when all four conditions hold:

1. The behavior or fix is relevant to that repository and to the PR's scope.
2. The PR contains, or is updated with, a concrete change that can be reviewed
   and merged there. A link back to this repository is supporting context, not
   the implementation of a missing integration.
3. Validation covers that exact upstream base/head and the proposed integration.
   Keep fixture, real-model and native lifecycle results distinct; do not inherit
   unsupported claims from a different target or from the canonical composition.
4. The PR explains the target-specific problem, resulting behavior, relevant
   tests and remaining limitations, with a stable link to its canonical source
   and supporting evidence.

For example, a Hermes PR should receive a tested Hermes middleware, task-resume
or request-handling change and its Hermes validation. Strata-only memory results,
another engine's performance or a general Adaptive Inference milestone do not
belong in that PR merely because Hermes is listed in the integration matrix.
Likewise, a documentation-only PR must be validated and described as documentation;
it does not acquire a native-runtime claim from a linked example.

If there is no applicable mergeable change or its validation is incomplete,
keep the result in the canonical repository and hold that upstream update.
Do not send general progress announcements to every related PR. Do not reopen
closed historical PRs routinely or treat archived/policy-constrained targets as
promises of an eventual merge. Target-specific delivery remains traceable here.

## How the roadmap changes

This repository owns the plan and its rationale. This file defines the current
priorities and acceptance gates; [HANDOFF.md](HANDOFF.md) records the next action
and ownership; [research notes](docs/research.md) explain inspected approaches;
the [evidence ledger](docs/evidence.md) establishes validated results. Keep these
records consistent with the actual source and live work. Stale chat context, old
PRs and historical continuation paragraphs must not silently replace the current
plan. Current user direction applies; record resulting scope or priority changes
in the canonical plan and handoff before continuing affected work.

The always-on destination, original task intent and evidence standards remain
stable. Mechanisms, milestone order, implementation boundaries and estimates
can change when research, measurements, review or user priorities show a better
route. An unqualified mechanism can be replaced or dropped without dropping the
user outcome it was meant to provide. Resume the next incomplete work identified
by the current continuation and milestone dependencies. Do not restart completed
milestones from historical instructions.

Use this loop for each new problem or materially changed assumption:

1. **Frame the next useful outcome.** Inspect the current source and retained
   evidence. State the unresolved question, user-visible result and acceptance
   criteria. Prioritize a blocker in the working reference system.
2. **Research before implementation.** Search current primary research, official
   documentation and relevant GitHub implementations, issues and PRs. Recheck
   applicable earlier findings instead of repeating a completed search. Record
   source revision/date, applicability and license when reuse is proposed.
3. **Choose and revise the plan.** Compare suitable existing approaches against
   this workload and its constraints. Record whether to reuse, adapt, test,
   defer or reject an approach, and why. Explain the remaining gap before adding
   original work. Update affected dependencies and the next action before acting
   on a changed route. A research finding is a hypothesis, not qualification.
4. **Implement and validate a bounded increment.** Use the existing contracts
   and [agent engineering workflow](docs/multi-agent-collaboration.md#engineering-practices).
   Run the checks that answer the stated question, retaining exact inputs,
   failures and limitations. Use real end-to-end evidence for end-to-end claims.
5. **Feed the result back into the plan.** Compare it with the original criteria.
   Continue a supported approach, diagnose a failed one, or choose another
   researched route. Update status, rationale and next action before handing
   work over; follow that updated plan in the next increment.

Keep research proportionate to the decision. Once the evidence supports a
bounded implementation or experiment, proceed. An open question can be tested
without first solving every possible case. More elaborate research, agent
frameworks or optional optimization need a concrete benefit to the main goal.

Maintain a compact milestone record with: **ID, status, user outcome, dependency,
responsible owner, exact source, acceptance test, evidence, known limit and next
decision**. Use distinct states: planned, implementing, awaiting qualification,
qualified, released, or held with a concrete reason. Do not collapse local
implementation, release and upstream adoption into one checkmark.

Revisit the plan after a relevant research finding or upstream change, a
significant failure, an accepted milestone, review feedback or a changed user
priority. Record a short dated decision beside the affected milestone or in its
linked research record: **evidence → previous assumption → revised approach →
affected milestones → next validation → revisit condition**. Link that decision
from the current continuation; do not create a second competing roadmap.
Small corrections can use the existing issue/PR record and need no new document.

Preserve failed evidence and completed effects. A changed experiment needs its
own identity and prospective acceptance criteria; it does not repair an earlier
result, refund its budget or justify repeating accepted work without a reason.
Do not lower model quality, remove required user outcomes or weaken a success
criterion to obtain a pass. Reprioritize functional blockers ahead of optional
optimization. Keep the named autonomous media test's baseline and quality gates
when its stage is reached.

These milestones are an order of work, not calendar commitments. Estimate the
next small delivery after its dependencies and environment are known; update
that estimate when evidence changes. Do not publish a completion date or
percentage for the whole research-and-engineering program without a defensible
basis.

<a id="next-execution-packet"></a>

## Execution history and continuation notes

These dated entries preserve the decisions, failures and next steps recorded as
development progressed. Earlier instructions described as "next" are historical
when a later entry supersedes them. Use the dated current M2 gate above and the
latest applicable feedback below to choose the next work.

Preserve the published M1 source and evidence while developing its successor.
Require fresh distribution checks and CI for each changed submitted revision.
Keep the accepted native composition separate from any upstream target whose
proposed change has not been tested.

The active technical packet is M2:

**Current gate, 26 October:** **Continue saved task** passed the complete installed
Windows/Hermes/Strata IQ3_S trial and its independent 70-check terminal audit.
The original 900-second allowance expired naturally after a genuine Pause. One
Continue click in the same window selected a fresh execution and resumed the
original objective without a second Resume. The task completed with three
cumulative model requests and one physical report write; the sealed predecessor,
report and existing history stayed unchanged. One normal Stop joined the retained
workers, native engine and window and closed the service controls. See the
[continuation evidence](provenance/explicit-continuation/acceptance/README.md).
Preserve the earlier 46-check paused-expiry acceptance and both failed expiry
predecessors as separate historical results.

Publication feedback: Python 3.12 represents unchanged function syntax with an
additional empty field. Reuse the existing narrow source-preservation comparison
in standalone workflows, retain historical hashes, and check both supported
Python versions before publication; this repair does not change runtime behavior.
One hosted Windows fixture also exceeded its combined startup/work wait. Give
fixture imports their own bounded readiness handshake and register retained
cleanup before setup can fail; keep the existing work guard and product budgets.

**Next functional M2 gate:** accept a different user task in the same retained
host, with explicit task identity, isolated task/effect records and clear completed,
waiting and stopped states. The session research is now recorded in the
[task contract](docs/task-spec.md). Reuse TaskStore and the pinned Hermes adapter.
The first implementation slice removes the fixed orders objective: an explicit
TaskSpec supplies the prompt, pinned inputs, create-only outputs, checks and
supported budget. The ordinary desktop entry accepts this specification while
retaining the original example for compatibility. Contract and CPU fixture
checks do not qualify a new installed task or complete this milestone.

Next, wire durable new-task admission into the retained host, keeping each
task's records and completed effects separate. Reuse the existing private GUI
bootstrap for a fresh task view; do not weaken session identity to claim the
same window. Qualify two distinct useful tasks without restarting the host or
confusing old controls with the new objective. The examples must remain
qualification cases for the generic contract, not a hardcoded task menu.
Reboot recovery remains M5.

**Retained-host implementation feedback:** preserve a separate control binding
for each task and overlap the old and new windows until the new one is ready.
Retiring a task view must not invoke whole-service Stop or let a late old-window
callback revoke the new task's intent. Reuse the existing private bootstrap and
one shared cleanup owner for all retained task lifetimes. Keep preparation and
readiness waits outside the control-command serial section so Status and Stop
remain available. A Stop closes the host lifetime while leaving a known pending
task saved; it must not manufacture task cancellation.

The first admission review found a race when the continuation authority did not
yet exist: locking only an existing row allowed a first Continue authorization
to appear during handover. Lock the authority's deterministic identity before
checking for the row, followed by the selected execution lock. The original
failure and unchanged regression are retained; the corrected component passes
the review. A separate Windows Python 3.12 failure showed that a response timeout
can coincide with a completed operation failure. Recheck the retained operation
before returning a pending grant, without cancelling it or enlarging the timeout.
Neither repair changes the installed-evidence boundary. Next qualify ordinary
A-to-B tasks, continued-A-to-B, a late old-window close and Stop during preparation
with the same host/gateway identity, followed by the real IQ3_S two-task gate.

Independent review also found that exceptional cleanup could keep retrying an
old window's uncertain handle closure before requesting Stop for a later task.
Retain the failure case. Start each retained task's independent cleanup before
waiting for any one uncertain sibling, using the existing owned asynchronous
operations. Each task must progress through its own worker, window and endpoint
cleanup; an unresolved old handle must remain unresolved without preventing
other tasks from stopping. Require the unchanged reproducer to pass before the
candidate advances, and rerun the complete source checks after that repair.

Installation review found two additional imports used by the new task chooser.
Extend the existing child-source pins and import-origin checks to those modules
before the installed trial. A complete host package inventory does not replace
the GUI child's own launch checks. Preserve the accepted installation and test
the candidate in separate full interpreter copies with the same native profile.

**Installed preparation and first trial, 26 October:** both isolated installations
match the reviewed 60-module wheel. The installed SDK's three dispatch checks and
three shared-clock comparisons pass with the unchanged IQ3_S profile. The first
real GUI trial remained paused behind a Windows Security permission dialog.
No Resume or model request occurred. Its original 900-second worker allowance
expired with the task saved; the dialog also intercepted the attempted Stop input.
The runner and observer were then forcibly stopped, and the retained processes
were joined. This is an interrupted, unaccepted trial, not normal GUI shutdown
or two-task handover evidence. An independent interruption audit found no task
effects and verified that the accepted and isolated installation files remained
unchanged.

Before another trial, resolve the first-run OS dialog for the same isolated test
installation and confirm that its controls are usable. Reuse that installation
only after its existing identity checks, then start a fresh case with the original
budgets. Do not renew an expired execution, rewrite the interrupted result, or
infer public-network permission from successful local status requests. Microsoft's
[firewall rule guidance](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/rules)
describes the first-use prompt and the different consequences of allowing or
cancelling it. Handling the dialog is an installation prerequisite; it does not
change the model, task contract or acceptance gate.

**Verifier feedback from the fresh trial:** after the operator handled the OS
dialog, the same installed runtime completed the inventory worker's three model
requests and produced the expected 23-unit result. The qualification nevertheless
stopped before the second task because its prompt fingerprint comparison used
raw UTF-8 bytes, while the existing worker records the hash of a JSON-encoded
string. The worker's recorded value matches its existing serialization contract.
Python's [JSON documentation](https://docs.python.org/3/library/json.html) explains
the string encoding; the installed worker and retained source are authoritative
for the exact representation used here.

Correct the verifier to use that existing representation, retaining strict
prompt, metadata, session and quality comparisons. Add a regression against the
actual worker's formatter and reject the former raw-text fingerprint and changed
prompts. Preserve the original verifier and failed trial. A corrected replay can
explain this failure, but cannot turn it into a two-task success: the next case
must still perform both real tasks and normal GUI Stop. The runtime, model,
installation and time allowances do not need to change for this verifier repair.

The following fresh trial passed the inventory check and opened the second task,
but stopped before its Resume on another verifier assumption. The native Windows
folder picker returned the intended input directory with forward slashes; the
verifier expected backslashes. Independent inspection confirmed the same resolved
directory and filesystem identity, unchanged task file/hash and input contents,
and preserved task A. Task B made no model requests before failure cleanup.

Use the existing [pathlib path and filesystem identity semantics](https://docs.python.org/3.11/library/pathlib.html)
for this folder comparison. Preserve the exact selected source payload used by
the command, and retain exact task-file/hash checks. Exercise the actual picker
representation and reject a different directory, altered specification or changed
source fields. Share the source check between live qualification and terminal
replay. Preserve this failed attempt and require another complete real two-task
run; neither the correction nor successful preparation of B proves its completion.

The next actual IQ3_S attempt exposed the documented file-alias limitation. Its
first model response requested the correct inventory input using its absolute
Windows path. The adapter required the exact relative basename, refused the
read, and recorded no tool receipt or output. The task therefore failed its
completion check, and the unresolved native tool continuation prevented a clean
product Stop claim. Preserve this failed attempt; repeating it until the model
chooses a different spelling would not resolve the adapter mismatch.

Before the next installed trial, reuse the pinned
[Hermes file-tool path contract](https://github.com/NousResearch/hermes-agent/blob/14e1e43a23761b369641208e204365cd6cb9399d/tools/file_tools.py)
and Python's existing path resolution to recognize an allowed file consistently
across dispatch, validation, completion and recovery. Keep the exact original
tool arguments in native history and intent verification. A basename, relative
alias or absolute path may denote the same declared workspace file; a matching
basename outside that workspace must not authorize access. Test original-intent
preservation, write deduplication, completion and refusal boundaries through the
existing adapter before rebuilding and qualifying the changed installation.
The Stop and task-acceptance checks remain unchanged.

The documentation-only PR refresh also exposed an independent Windows CI
cleanup defect: three jobs printed a continuation-test error, then stalled in
asynchronous teardown before their original error tracebacks could be reported.
Eleven checks passed; the cancelled jobs remain incomplete evidence. A bounded
CPU-child reproduction shows that a test-side restore callback can wait forever
after an error before Resume when teardown does not fence admission. Fix the
fixture cleanup so the callback exits and retained resources are joined while
the original test error is still reported. Keep the existing CI time limit and
product Stop requirements. The original hosted error remains unknown until a
fresh run can report it; successful cleanup alone does not resolve that error.

The file-alias repair is now integrated at the source level. Independent checks
on Python 3.11 and 3.12 passed all 65 task-contract/recovery cases, including
real SQLite receipts, exact original intent, equivalent paths, deduplicated
writes and refusal of paths outside the declared workspace. The seven independent
regressions are included in the ordinary public test suite. The fixture cleanup
repair separately passed 30 relevant tests on each interpreter and independent
error-preservation checks: retained CPU children exit, logs close, and the
original injected error remains visible. These component results do not establish
installed task completion or resolve the unknown primary error in cancelled CI.
The integrated Windows Python 3.11.9 run passed all 1,110 source tests and 81
provenance tests with unchanged source hashes and no skips. Rebuild and check
the distribution, and obtain fresh exact-head CI. Then install and verify the changed package,
prepare fresh task identities, and repeat the complete two-task IQ3_S workflow
using the reviewed logical-write/physical-effect verifier. Preserve the original
failed trials and their source identities; normal Stop remains a required gate.

Fresh CI at `232519048fe81371c383840b7933482cae681931` completed with ten
successes and four Windows failures. All Windows jobs exposed an assumption in
the added native-path comparison: the runner's temporary directory used a short
Windows name while the adapter resolved the full name. Inspection confirmed that
the actual worker resolves its run directory before supplying the agent's working
directory; the test now uses that exact resolved working directory. An actual
Windows short-name reproduction produced the original six failures and four
errors on Python 3.11.9 and 3.12.9, then all seven corrected tests passed on each.
The product source and access rules remain unchanged. One Python 3.12 job also
reported failure to observe a continuation Resume
acknowledgement. That exception can mean a worker exit or an elapsed deadline;
the log alone cannot distinguish them. The cleanup correction let the original
traceback appear and the job finish, but does not resolve that underlying cause.
Retain the existing CPU fixture's child receipts in CI so the next occurrence
reports actual exit, join and forced-cleanup information. Reuse GitHub's pinned
[artifact upload action](https://github.com/actions/upload-artifact/blob/ea165f8d65b6e75b540449e92b4886f43607fa02/action.yml)
and documented [post-failure step condition](https://docs.github.com/en/actions/reference/workflows-and-actions/expressions#always),
without extending any product deadline, child watchdog or job time limit.
Three bounded local replays of the exact continuation test passed on Python
3.12.9, with six retained CPU children joined normally and no forced cleanup.
That does not explain the hosted error. Keep it open for diagnostic evidence
instead of changing the runtime or increasing waits without a reproduced cause.

The corrected-path head `c1044ed42158182382576597892dae6da3d9d8f9` then passed
13 hosted checks; the remaining Windows Python 3.12 job reproduced the same
continuation error. The new artifact records the original child exiting with
code 5 and the selected child with code 1, both joined without forced cleanup.
The selected child ran for roughly half a second, ruling out its 15-second
emergency watchdog in that occurrence. The merged child output was still removed
with the temporary fixture directory. The existing optional receipt hook now
retains up to 64 KiB of that output after the child is joined and its stream is
closed. Six diagnostic regressions and the unchanged affected child test passed
on Python 3.11 and 3.12; 13 source-preservation checks also passed on both.
Independent review confirmed the bounded capture and unchanged runtime. All
assertions and time limits remain in place. Keep the installed model trial on
hold until the remaining failure is understood.

A deterministic SQLite probe also found a separate actionable control race:
Resume can be recorded between the worker consuming Pause and reading its expiry
observation. The observation then raises `ControlBlocked`, leaving a legitimate
Resume pending. The diagnostic head `144a980d223d49bc5389a47d8ecec497d4ddeebd`
finished with 13 successes and one Windows Python 3.11 failure. Its complete
1,886-byte child traceback now shows that same `Controls.poll` →
`paused_execution_observation` → `_paused_execution` failure. Both children
joined normally, with exits 5 and 1; no watchdog or forced cleanup caused it.
The earlier c104 run still lacks its original exception text.
The repair now uses the existing control loop to recheck a validated pending
command, while keeping malformed state, ownership checks and atomic expiry
sealing strict. The design follows SQLite's
[snapshot isolation](https://www.sqlite.org/isolation.html) and the existing
wait-loop pattern described in Python's
[condition-variable guidance](https://docs.python.org/3.12/library/threading.html#condition-objects).
The 83 targeted tests pass on both Python 3.11 and 3.12. Independent review
repeated those tests and added two real-SQLite checks of the actual activity
callback: no false activity stamp and no progress with interrupted authority.
Both interpreters passed all 85 checks, with no skips. The two runtime modules
and three changed methods are isolated; strict sealing is unchanged. All 60
source-preservation checks also passed, with independent review. All 1,143
combined source tests and all 81 provenance tests then passed on Windows Python
3.11.9, with unchanged source bytes during both runs. Build and install a new
wheel before the fresh IQ3_S trial. The prior installed wheel does not contain
this repair.

The first public reproduction prerequisite is now implemented in the existing
distribution checker: `--output` writes a wheel-derived installed identity after
complete module/RECORD/name/version and existing source/license checks. Eight
archive/CLI regressions passed on Python 3.11 and 3.12, including the metadata
version mismatch found in independent review. The existing release wheel also
produced exactly the previously reviewed 60-module installation identity. This
closes identity generation for the public installed SDK command; it does not
complete the other deployment receipts or retroactively establish build-time
source stability. See [reproduction instructions](docs/reproducing.md#expected-identity-for-installed-checks).

**26 October ordinary-task trial feedback:** the repaired wheel passed isolated
installation checks, but the next real IQ3_S trial exhausted the original
900-second inventory budget before a second task could be selected. One model
request and one input read completed; no output was written. Foreground activity
kept the engine parked for most sampled observations. The worker then reported
an active control-wait deadline, which had no verified safe-expiry receipt in that
installed lifecycle. The host correctly refused to call that a cooperative product
stop, although the native owner independently confirmed release of all nine
retained processes. Preserve this failed run and its missing acknowledgement;
neither a clean OS process list nor intact saved state replaces the required
worker receipt. See the [bounded failure evidence](docs/evidence.md#ordinary-task-handover-development).

The [safe-wait repair](docs/admission-wait-recovery.md) is now implemented and
independently checked at the source/component boundary. It reuses the checkpoint,
resource-close and execution-seal mechanisms for a distinct expiry outcome. Two
deadline crossings before dispatch carry an explicit expiry type; failures after
an operation begins retain their reconciliation requirement. Explicit Continue
preserves the old pending request and records its supersession before the pinned
SDK rebuilds from saved conversation. Request and effect limits remain cumulative.

The assembled Windows source, provenance and package gates passed. Hosted
Linux/macOS checks then exposed a test-clock mismatch: the simulated expiry used
900 seconds while receipt verification read the host's unrelated performance
counter. The fixture now carries its simulated clock through verification;
the runtime still rejects future seals and nonfinite observations. The affected
34 tests pass on Python 3.11/3.12, including explicit invalid-clock cases.
The next hosted Windows run exposed an unreadable CPU-fixture readiness marker
in setup. The [bounded observation correction](provenance/task-handover/fixture-readiness/README.md)
handles transient missing/denied reads without changing the same-child identity,
startup deadline or work guard. Fifty focused Python 3.12 source/actual-child
checks passed. A subsequent hosted run caught an omitted historical test-reader
dependency; the explicit three-file support projection now preserves those
assertions too, and all 69 lineage/readiness checks pass. Exact-head hosted CI
remains a separate gate. Neither fixture
correction changes runtime modules, installed deadlines or previous results.

At `9308707`, 13 hosted jobs passed and one Windows Python 3.12 source check
failed while awaiting the selected worker's initial acknowledgement. Unlike the
earlier fixture corrections, this path uses the product's actual observation
lifetime. A successful read can arrive too late to be usable. A deterministic
CPU-worker/SQLite reproduction aged one valid read and reproduced the permanent
fault; the hosted log itself does not establish which timestamp check failed.
The [narrow acknowledgement-read correction](docs/admission-wait-recovery.md#delayed-acknowledgement-observations)
discards only expired valid reads within the same worker lifetime and execution
deadline. It preserves prior cache/intent without renewing either, and keeps
malformed records, changed identity, database failures, ordinary refresh and
post-write checks strict. This runtime change requires fresh source/package and
installation validation before the IQ3_S trial; the prior installed wheel cannot
serve as evidence for the correction.

The fresh isolated package installation has now passed both import audits,
the installed SDK dispatcher, shared-clock checks and resource-input audit;
all seven installation steps joined successfully and passed independent review.
The recovery harness also passed independent component review: 38 supplied and
three additional actual-SQLite cases. Keep these preparation results separate
from real IQ3_S task acceptance. Confirm the corrected hosted checks before the
fresh task trial, retaining the same model and quality.
**Next installed trial, 26 October:** all 14 hosted checks passed on
`5fd3d7a66590effa3b85d6bcf0d02c6b8f9b0c8c`; retain the earlier whole-job timeout
and its successful retry separately. The fresh IQ3_S trial completed its first
model request, then failed native release after real foreground activity closed
admission. Windows denied a termination call on a retained process handle. The
owner recorded six retained processes but only five confirmed exits, so the
adapter correctly refused release even though its final active-process list was
empty. The worker saved its pending request and acknowledged service Stop; it did
not produce the distinct safe-expiry outcome or complete the task. The host
remained in its terminal retention-failure loop. An explicit external emergency
termination ended that exact runner, and its original supervisor observed runner
exit 125.
This is emergency containment of a failed run, not normal Stop or installed
acceptance. Preserve
the failed case, its unchanged package/native sources and the separate external
termination receipt.

The next repair belongs in the existing native retained-handle termination path.
[Microsoft documents](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)
asynchronous termination and access denied for an already terminated process;
[CPython checks that same retained handle](https://github.com/python/cpython/blob/v3.11.9/Lib/multiprocessing/popen_spawn_win32.py)
before treating a denial as completed exit. Reuse the owner's existing bounded
exit wait, capped by its remaining cleanup deadline, only for this documented
denial. Require a positive exit signal and the normal collection pass to account
for every retained process. Preserve the original error on a live process,
timeout or failed wait; do not reopen a PID, broaden access rights, or weaken the
adapter's release/parking predicates. The failed receipt supports this race as
a diagnosis to test; it does not establish the exact kernel timing. Require a
deterministic predecessor-fails/successor-passes regression, negative cases and
independent review before a separately identified deployment and fresh trial.

The narrow source repair has now passed that component gate: 30 checks on each
of Python 3.11 and 3.12, two additional independent deadline/release-proof checks,
and an owned Windows CPU-child probe using actual retained handles and waits.
Only termination denial and release coordination were injected in that probe;
it does not reproduce a spontaneous kernel race. The original source fails the
same deterministic regression. The corrected source preserves six-of-six exit
accounting, while a live denial remains failed. The next step is a fresh sealed
native-owner package and relevant input/clock verification, retaining the
unchanged installed wheel and quality, followed by the complete IQ3_S scenario.
The failed case07 and the earlier qualified packages remain immutable.

The sealed v6 owner package has been built and its file identities independently
verified. The unchanged installed host/worker payloads and SDK remain separately
identified; a package check is not a model run. Hosted CI also exposed older
historical checks that still read the newer native helper. Their source-selection
correction preserves the original readers/assertions, validates both source
identities, and passes 104 relevant local tests on each Python version. Retain
that failure and require fresh hosted CI. After the restart, recheck actual
driver, input and clock evidence for the new owner profile before a fresh trial;
do not repeat the consumed failed case or relabel old SDK receipts as new runs.

**30 October feedback:** case08 completed the inventory correctly (three IQ3_S
requests, native read and one physical write, independently checked 23-unit
result) and released the v6 native owner normally. It did not enter safe expiry
or Continue, and no second task was admitted. Its parent/auditor failure and
whole-trial `clean_stop=false` remain failures; successful component cleanup is
reported separately in the [evidence ledger](docs/evidence.md).

The operator procedure depended on an unobservable live boundary: the current
GET/UI status cannot establish that the native file read has completed while
the next request remains undispatched. Do not infer this from a gateway count,
read actively replaced evidence to manufacture a timely signal, or repeat the
same timing race. Review a separately declared next scenario that starts genuine
foreground work during the first observed in-flight request. Reuse the existing
admission closure, active-request drain and durable request handling; then prove
the native read, completed progress and saved undispatched request from immutable
expiry evidence. Bind actual foreground input to same-instance GET observations
before and after it. An active request alone proves neither tool success nor GPU
progress. Keep the original 900/2,700-second and eight-request/32-admission limits,
actual safe expiry, explicit Continue, the inventory oracle, welcome's existing
format validation and complete release
requirements. Adding a new runtime status projection remains an alternative only
if these existing observation mechanisms cannot qualify the scenario.

**Later 30 October feedback:** case09 completed the same inventory task after
native release and restoration, with three IQ3_S requests and one physical
output write. Independent review confirmed the 23-unit result and both native
release records. The complete recovery scenario remains failed: the foreground
action missed the first-request interval, its latest pre-action observation
already had admission closed, and a JavaScript transfer rounded a 64-bit identity
field in the operator record. The earlier immutable capture retains the exact
identity. No expiry, Continue or second task occurred; do not revise those
outcomes or relabel component cleanup as a whole-trial pass.

Correct the operator procedure before another fresh case. Reuse the existing
append-only GET observer for a bounded, prompt cue, explicitly limit every UI
text field, and keep the fresh observe/inspect/action/refresh sequence. Transfer
full A/B window bindings through the existing
[Python JSON reader/writer](https://docs.python.org/3.11/library/json.html) without
passing 64-bit values through JavaScript numbers; retain the
[RFC8259 integer-range boundary](https://www.rfc-editor.org/rfc/rfc8259#section-6).
Keep the actual input, open
precondition, first-request overlap, saved native-read progress, immutable
predecessor and original two-task audit requirements unchanged. Do not add a
runtime poller, read actively replaced product state, manufacture input or alter
any execution budget. The [evidence ledger](docs/evidence.md) records the failed
scenario alongside its narrower completed-task and release results.

**Subsequent 30 October feedback:** case10 verified the first-request onset:
admission was open before actual document input, then closed for foreground
activity while the same first request remained active, followed by completion
and parking. Python preserved the complete A-window identity without integer
rounding. The inventory again completed with three actual IQ3_S requests, one
physical write and the 23-unit oracle. However, an actual action-coverage gap of
66.1093105 seconds exceeded the unchanged strict 60-second condition. The trace
also changed to the foreground recovery margin/dwell during that gap, although
admission stayed closed. No expiry, Continue or second task occurred; the whole
case and original audit remain failed.

Use the existing verified [QPC clock](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps)
for compact operator feedback. Target the next completed useful document action
within 30 seconds of the previous start, leaving margin under the unchanged
60-second acceptance condition. Preserve fresh observe/inspect/action/refresh
and timely notes; defer nonessential file serialization, trace interpretation
and coordinator work until outside the hold. This adds no automatic input,
poller, controller or execution allowance. Session input age remains a distinct
[Windows observation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getlastinputinfo);
the retained trace and terminal audit, not the displayed target, prove the hold.

Case10 also exposed a future proof-checker limitation: its real native read used
the exact absolute path of the bound input, while the supplemental lineage check
requires literal relative `inventory.csv`. The complete correct input was read,
but that later predicate was not established. Review the existing task/native
path-resolution rules before defining a fresh case. Any proposed equivalence
must identify the exact bound work file and preserve its input hash, complete
result and native intent; a matching basename or copied content is insufficient.
Do not modify case10 or retroactively claim the unchanged check passed.

**Latest installed feedback — case11:** the revised operator cadence retained
27 actual document actions with a maximum adjacent start-to-next-end interval of
38.4695074 seconds. The first-request foreground transition and native parking
were observed. However, Hermes's turn watchdog interrupted the resource wait
after 611.1 seconds; no expiry seal, continuation, output or second task resulted.
The original read and prepared next request remain saved. Native release and
failure containment are narrower results than the unconfirmed cooperative Stop.
The failed case is consumed and must not be patched or restarted.

The case11 activity guard reported an acknowledged user Pause but made no
activity stamp for an otherwise healthy admission wait. The source correction
reuses its serialized owner, live SDK lease, interruption checks and 15-second
cadence together with the existing coherent `Mailbox.admission_wait_observation`.
Only a verified,
operation-free wait before the original 900-second deadline may report activity.
An ordinary poll, blocked read, lost lease, pending unsafe control or committed
interruption must not keep the agent alive. This is truthful waiting activity,
not model progress, a resource grant or a deadline extension.

The pattern follows the inspected, merged [Hermes activity bridge fix](https://github.com/NousResearch/hermes-agent/pull/131916)
and the documented distinction between [turn activity and lease renewal](https://hermes-agent.nousresearch.com/docs/user-guide/configuration#turn-liveness-watchdog).
The adapter already uses Hermes's pinned private `_touch_activity` API; this
does not introduce a public SDK guarantee. Nineteen focused tests cover healthy
waiting beyond 600 seconds through the original 900-second expiry, cancellation,
Pause and authority-loss failures. Three optional checks also exercise the
actual pinned SDK activity writer, watchdog and interruption components with
controlled clocks: healthy waiting, effective silent-turn abortion and refusal
of a stale abort claim. These do not construct a full agent or prove durable SDK
heartbeat persistence. The complete source suite now passes 1,282 tests without
failures or skips, and the preservation suite passes 81 tests. The initial full
run's Windows virtual-environment launcher mismatch remains a retained failure;
the corrected run uses the full interpreter, identical dependencies and unchanged
assertions. Archive checks and an actual Git checkout verify the preserved source
bytes. Next validate a fresh isolated installation before another physical IQ3_S
qualification. Preserve all failed evidence, task budgets and acceptance gates.

**Validation follow-up:** consecutive documentation heads recorded Windows
CI jobs exceeding their cumulative 15-minute limit while equivalent source
passed on the other event. At `d3bc403`, 12 jobs passed and two were cancelled;
one cancelled job also logged an unresolved test `ERROR` without its traceback.
The same test passed in the other hosted run and in one focused local Python
3.12 control, neither of which explains that error. Retain every outcome.
Use standard [unittest fail-fast](https://docs.python.org/3.12/library/unittest.html#command-line-options)
for the core suite so a first failure/error can reach the final traceback after
the current test and cleanup return. A failing run remains failed and its
remaining tests are not executed; passing discovery and assertions are unchanged.
Keep sibling matrix jobs running, the 15-minute limit and always-run diagnostics.
This improves reporting; it neither guarantees a traceback before termination
nor fixes the cumulative duration. At `39d2d90`, 13 jobs passed and one failed;
fail-fast retained the actual disconnect-test assertion and traceback. The
matching hosted job passed; all four Windows jobs passed. A narrow fixture
correction now separates its event-held EOF from the shared 50-millisecond
timeout, asserts ownership before closing and guarantees event cleanup. The
dedicated timeout method is unchanged. Both affected tests passed once on each
local interpreter, with pinned aiohttp on Python 3.11 but an older installed
aiohttp on Python 3.12. These controls do not prove the hosted failure's cause
or that the server observed a TCP disconnect; retain those limits and require
fresh exact-head hosted CI. At `aec8d90`, all seven PR jobs passed, while both
push Windows jobs exceeded the cumulative limit: 12 successes and two cancellations
overall. Both affected tests passed in all 12 portable jobs. The duration issue
remains open, separate from the successful fixture correction. Exact runs and scope are in the
[evidence record](docs/evidence.md). After the live qualification,
use existing [Python profiling tools](https://docs.python.org/3.11/library/profile.html)
to measure selected expensive groups, then consider explicit
[job partitioning](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idtimeout-minutes)
if justified. Preserve all tests and source checks; a rerun alone does not resolve
the recurring duration problem, and no infrastructure-only cause is established.

Exercise ordinary-task waiting, truthful expiry, explicit continuation and Stop,
with separate original-task acceptance before a second task can be admitted.
Do not extend a budget silently, accept uncertain effects or reuse old installed
receipts for the new package. Preserve the failed run, earlier paused-expiry
acceptance and all source identities. Separately, M3 must qualify useful progress
during light foreground work; merely parking correctly does not establish
everyday coexistence.

**Next bounded efficiency experiment:** after publishing this accepted baseline,
evaluate the existing FP16 expert-prompt path using the
[precision comparison](docs/precision-research.md#reversible-qualification).
Use unchanged control, candidate and restored control on the same IQ3_S assets,
verify actual dispatch and compare correct completed tasks and resource use.
The reported GPU unlock is a changed environment, not a measured application
speedup. Keep one owner of heavy model experiments and retain an ineffective or
slower result. No precision setting has been enabled by the continuation trial.
The first instrumented startup failed before native launch; an OS permission
prompt also obstructed the later unprofiled control. The original worker expired
while paused and the unchanged outer diagnostic limit eventually terminated the
host. Both unsuccessful runs remain failures. No FP16 dispatch, quality or speed
claim follows from them. Resolve the capture environment and use a narrower
trace only after validating its existing stdin/cleanup contract; this optional
experiment does not displace functional M2 work.

The continuation implementation reuses the existing TaskStore, installed adapter
and retained lifecycle; it does not reopen the sealed execution or reset the
cumulative request allowance. The researched identity and transition references are
[Temporal Continue-As-New](https://docs.temporal.io/develop/python/workflows/continue-as-new)
and [LangGraph durable interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).
The implementation feedback below records why those existing transaction and
effect-identity mechanisms needed the final inherited-state and lifecycle checks.

**Continuation implementation feedback:** the current ownership lock protects a
single stored execution ID. Different executions of the same task would otherwise
have different locks while sharing one Hermes session and report destination.
Reuse a separate logical-task authority claim, then the selected execution claim,
with one documented lock order. Create and select the successor in one existing
SQLite write transaction. Read the sealed predecessor without claiming it:
claiming a pending task itself appends history. Preserve its complete state and
history, and return the original grant on a matching retry even while the new
worker owns the authority. Carry forward cumulative requests, attempts, admission
accounting and the verified prefix of the shared request ledger. A storage-only
prototype is an implementation step, not a usable continuation result.

The first private storage prototype passed its supplied tests, but independent
second-extension checks found that a new valid expiry seal could hide a changed
inherited request entry or a changed earlier deadline. Hold that prototype and
preserve the failing cases. Reuse one inherited-grant validator at both worker
claim and every later authorization: validate the original selected deadline,
creation record, preserved history/counters and request-ledger prefix. A valid
new seal does not replace these earlier obligations. Require the original cases
to fail against the predecessor and pass against the repair before integration.
The narrow repair passed the same two independent failure cases and supplied
storage tests, including legitimate second extensions and later request-ledger
growth. That component result preceded the worker, host and UI gates; the complete
installed qualification above now covers the first explicit continuation.

Keep the task, window and authenticated UI session stable, with a separate selected
execution ID and increasing execution generation. Delayed commands and status from
an earlier generation must not affect or replace the current one. Stop remains
available across that transition. One explicit **Continue saved task** click should
grant the new finite execution budget and request its Resume through the existing
fresh Pause/acknowledgement bootstrap; it should not require a second click in the
successful path. Retain the launch immediately, honor Stop or lost user intent at
every transition, and distinguish a selected grant from readiness or task
completion. The complete installed IQ3_S workflow above qualifies this one
continuation; keep the earlier expiry acceptance independently reproducible.

**Final integration feedback:** a late successful status read from the retired
execution must not replace the newly selected execution. Genuine read failures
still surface. Retain process waits by the actual child object, not a reusable
process number. The assembled source passed 954 tests; exact installed origins,
the actual SDK dispatcher and both interpreters' shared clock were checked before
the real run. The external status observer ended with three connection errors
after shutdown (1,147 valid observations of 1,150); direct task, retained-process
and resource evidence established completion and cleanup. Do not reinterpret
connection loss as successful shutdown or add overlapping test counts together.

**25 October live expiry feedback:** the first installed expiry trial failed after
the worker returned its distinct expiry outcome. The host correctly rejected a
seal timestamp that appeared to be in its future. Independent inspection found
the same saved deadline throughout, but the installed Python 3.11 host used
`GetTickCount64` for `monotonic()` while the Python 3.14 worker used
`QueryPerformanceCounter`; their readings differed by about eight seconds.
The report and native conversation survived, but there was no accepted expiry
display or manual Stop. Preserve that failed run and its original package identity.
Before another trial, use one explicit, documented same-machine clock for every
shared execution deadline and seal comparison, and check compatibility in the
actual installed interpreters. Python documents the system-wide
[performance counter](https://docs.python.org/3.11/library/time.html#time.perf_counter)
and its [newer implementation](https://docs.python.org/3.14/library/time.html#time.perf_counter).
Do not compensate with a tolerance, reinterpret an old checkpoint silently, or
weaken the future-timestamp check. The same run also exposed the pinned agent's
600-second inactivity watchdog during an intentional Pause; address that distinct
wait-versus-stall interaction using the existing SDK mechanism before accepting
the longer paused experience. Neither observation changes the original quality,
request budget or complete installed acceptance gate.

**Follow-up installed feedback:** the shared-clock source and installed interpreter
checks passed, but the next real-model trial stopped before writing its report.
The new wait guard incorrectly equated task ownership with the thread that
constructed the guard. The [pinned Hermes sequential tool path](https://github.com/NousResearch/hermes-agent/blob/14e1e43a23761b369641208e204365cd6cb9399d/agent/tool_executor.py)
dispatches through its existing worker pool, so a legitimate tool safe point arrived on another
thread. Preserve this second failed trial. Before repeating the full scenario,
exercise the actual pinned SDK dispatch path with the adapter's existing owned
task and serialized safe-point contract. Correct the ownership check without
adding an executor, allowing concurrent checkpoint mutation, or weakening lease
and interruption checks. A component fixture that calls the middleware only on
the constructor thread does not cover this integration boundary. Reuse the
adapter's existing `Recovery` lock and the SDK's context-preserving executor;
[Python futures](https://docs.python.org/3.14/library/concurrent.futures.html)
already provide the required result and exception handoff.

The actual pinned sequential dispatcher now reproduces the rejected-thread
failure with a real task-store claim before any tool effect. That regression
becomes the repair's positive gate: the same path must perform the allowed read
and write exactly once under the original logical owner. Research also found
that a tool timeout can return while its daemon callback is still running;
`Future.cancel()` is not a callback join. Honor Hermes's existing
[worker interruption signal](https://github.com/NousResearch/hermes-agent/blob/14e1e43a23761b369641208e204365cd6cb9399d/tools/interrupt.py)
even when the agent's own interruption flags remain false. Serialize safe-point
checks and final cleanup with the same existing lock, revoke late callbacks,
and refuse a successful seal while callback completion is unresolved. Require
an event-controlled timeout test and a concurrent-finalization test through the
real SDK dispatcher before another installed trial. These are component gates;
they do not replace the original full IQ3_S acceptance workflow.

The five-module correction has now passed focused source checks on Python 3.11
and 3.12, independent cleanup review, and the actual pinned SDK dispatcher checks
on the deployed Python 3.14 interpreter. The same
[reproducible dispatcher example](examples/validation/hermes_pause_dispatch/README.md)
is included here with explicit source and installed modes. The subsequent ordinary
package passed that dispatcher check with verified installed origins, then the
complete expiry trial passed the independent terminal audit recorded above. Fresh
clock observations and resource checks were taken after the computer restart;
previous absolute timer readings were not reused. This same-boot qualification
does not establish continuation across a reboot.

- Preserve the now-qualified installed host/GUI/backend composition and its
  unchanged IQ3_S quality as the reference. Continue in that implementation;
  do not create another runner or repeat completed source-promotion work. Its
  cross-platform fixture repairs and exact-head CI passed in PR #18; keep the
  historical runtime/evidence identities separate from each successor.
- Preserve the accepted [retained-command change](docs/desktop-control-intent.md):
  one locally waiting intent, serialized dispatch, stable request identities,
  fresh eligibility and truthful queued/recorded/unknown states. Its cold/full
  trials and deterministic status-ordering tests have passed separately. Keep
  those boundaries when adding new task outcomes; do not repeat completed input
  work or transfer its evidence to a changed implementation without validation.
- Preserve the accepted safe budget-expiry outcome at an already verified paused checkpoint.
  Preserve the pending task, effects, history and original deadline. Verify the
  applied Pause observed before the deadline and its complete request/acknowledgement
  prefix, seal that execution,
  release ownership and join the retained worker. Verify final native history
  after cleanup and queued writes; a normal cleanup return alone is insufficient.
  Keep ownership through that cleanup and verify the final conversation through
  the same pinned agent SDK after its original database closes. Reject unknown
  drain or a still-running writer; do not claim billing persistence from this
  task-history check. Serialize the execution seal and new control append using
  the existing [SQLite write transaction](https://www.sqlite.org/lang_transaction.html):
  check the full request/acknowledgement prefix in the seal transaction and
  recheck the seal in the append transaction. A host-only lock or earlier
  snapshot cannot fence another process. A command already committed remains
  visible; a new command refused before append receives a distinct known
  non-recorded outcome. Preserve truthful same-ID lookup and reject a sealed
  execution before worker claim or replacement launch.
  Reuse paused demand and ordinary idle release to park resources while keeping
  the service available; the whole-service Stop fence is unsuitable here.
  Unknown effects or exits remain failures. Reuse the distinction between
  [overall execution and attempt timeouts](https://docs.temporal.io/encyclopedia/detecting-activity-failures)
  and [durable interruption with protected effects](https://docs.langchain.com/oss/python/langgraph/interrupts).
  Expiry must not be mislabeled completion or attempt exhaustion. Qualify the
  installed IQ3_S report at a safe Pause through its original 900-second deadline,
  with no renewed budget or repeated write, then a genuine Stop. Fake-clock
  fixtures remain component evidence. Post-expiry new budgets and task mutations
  require their own explicit continuation contract.
- Design explicit continuation after expiry and acceptance of another task in
  the same host using the existing task store and identity contracts. Do not
  renew a spent execution budget silently. Preserve user intent and completed
  work, and keep resource waiting outside active provider requests.
- Qualify cold idle, demand arrival, cancellation, active-request boundaries,
  interrupted startup, longer service use and bounded storage. Broader pressure
  and foreign-application switching remain separate outstanding gates; the
  owned-window result does not establish those workloads. Reuse the native
  cache planner while distinguishing unknown data, insufficient capacity and
  unresolved ownership; a cache proposal is not a reservation.
- Independently review changes, run the relevant actual IQ3_S qualification,
  preserve failures and revise this packet from the observations. Publish only
  accepted scope, with exact-head CI and reproducible source/distribution checks.

Broader M3/M4 desktop and tool qualification follows the persistent composition; physical
restart recovery remains M5. The first release can be useful before every later
milestone is finished, with its established experience stated precisely.
