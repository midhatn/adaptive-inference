# Continue Adaptive Inference

This is the shared continuation entry point for a new human or AI contributor.
Read [AGENTS.md](AGENTS.md) first. The repository, its retained evidence and current
Git state are authoritative; no previous conversation or particular AI provider
is required to understand the intended work.

**Snapshot date: 11 December 2026 (`main` post-PR #53 `10f6a18`, incorporating PRs #45–#47 and #49–#53 on `ggml-org/llama.cpp b13171`).** Recheck branch heads, PRs, task ownership and
the actual machine before acting. This file does not reserve hardware or assert
that a previously recorded process is still running.

## The outcome we are building

A person starts an agent and continues using their computer for browsing, games,
video and ordinary work. The agent yields CPU, RAM, GPU and VRAM when the person
needs them. It also makes room for its own compiler, media tools or another
supported engine, then continues the original task. Completed work and task
intent survive interruptions and eventually application and computer restarts.
The large model may unload while the lightweight controller and durable task
state remain available. Shared hardware still has finite capacity.

Build a functional reference system first, then improve speed and expand
supported engines and agents. Research existing implementations before inventing
a new mechanism. Preserve the user's original objective, IQ3_S quality baseline,
citations and unsuccessful evidence. The full milestone sequence is in
[PLAN.md](PLAN.md); acceptance standards are not reduced when an experiment fails.

The roadmap is a [research-first implementation plan](PLAN.md#how-the-roadmap-changes).
Use new research to revise an approach before implementing it, then use the
actual result to decide the next step. Record material changes and their evidence
in the repository so the next contributor follows the revised plan. Resume the
next incomplete work identified by the current continuation and dependencies;
do not restart completed milestones from historical instructions.

## Read only what the next decision needs

| Question | Authoritative starting point |
| --- | --- |
| What is the goal and milestone order? | [Roadmap](PLAN.md), [always-on vision](docs/always-on-controller.md) |
| What implementation is actually available? | [README](README.md), current checkout and [architecture](docs/architecture.md) |
| What has been demonstrated, and at what scope? | [Evidence ledger](docs/evidence.md) and its source-bound receipts |
| What is portable versus native or application-specific? | [Integration contract](docs/integration-contract.md), [compatibility matrix](docs/integrations.md) |
| How can sources and tests be reproduced? | [Reproduction guide](docs/reproducing.md), [source preservation](docs/source-of-truth.md) |
| Which earlier ideas were inspected or reused? | [Research](docs/research.md), [bibliography](REFERENCES.bib), [NOTICE](NOTICE) |
| What belongs in a particular upstream PR? | [Delivery ledger](docs/upstream-delivery.md), [PR index](docs/upstream-prs.md) |
| How should multiple contributors share the work? | [Collaboration workflow](docs/multi-agent-collaboration.md), [task template](.github/ISSUE_TEMPLATE/agent_task.md) |

## Current continuation state

**`ggml-org/llama.cpp` (`b13171`) migration, 4-pillar always-on controller acceptance, and Colab T4/L4 verification — 11 December 2026 (merged PRs #45–#47, #49–#53; PR #48 closed unmerged, superseded by PR #49):**
- **Merged engineering increments (all 77 predecessor runtime modules preserved untouched; `tests/ast_preservation.py` untouched; `0.4.0a1` tag untouched):**
  - *PR #45 (`690ec54`):* Engine-agnostic managed tool-child PGID exclusion (`ColabCapacityController.owned_pgids`), loopback `control_host` enforcement, operational vs. fresh-install disk floors, and fail-closed T4/L4 suite pass gates.
  - *PR #46 (`7e8e8f3`) & PR #47 (`c1b6fea`):* Implemented `LlamaCppLinuxAdapter` (`ggml-org/llama.cpp b13171`, `88405c1af`, MIT, Router Mode + hybrid GPU/CPU/RAM/SSD offloading) as default `backend_kind="llamacpp"` while preserving legacy `StrataLinuxAdapter`, and migrated README/PLAN/Colab guides.
  - *PR #49 (`83185f1`) & PR #50 (`fb00583`):* Prevented self-induced cold-mmap `psi_mem_some` from aborting active adapter restores when `MemAvailable` is abundant and zero external contenders exist; auto-enabled `-lm mmap -lzm on` + `LLAMA_MOE_CACHE_DIRECT_IO=1` when model GGUF >= 80% of host RAM; added sanitized `build_linux_nvenc_env()`; normalized Python 3.13+ `ast.dump(..., show_empty=True)` in `tests/colab_linux_lineage.py`.
  - *PR #51 (`3a4c517`):* Recorded real end-to-end `ggml-org/llama.cpp b13171` evidence across dual 16 GB CUDA Linux (`/v1` vs `/background/v1` priority + 3-cycle `SIGKILL` soak), Colab T4 (low-RAM hybrid + `cpp17-stdout.v1` + `nvenc-testclip.v1`), and Colab L4 (`ComfyUI v0.47.4` `Turbo Q8_0` + 20-step 141f `MiniMax-H3` + `172.26 s` one-shot restore + full-budget CPU `mmproj` critique).
  - *PR #52 (`3ca3fb7`) & PR #53 (`10f6a18`):* Independently reviewed & wired explicit opt-in `--h3-unet`, `--h3-clip`, `--h3-cfg`, `--video-prompt-extra` (serialized into `detailed_description`), independent UNet/CLIP GGUF vs safetensors loader selection, `--run-audio-classifier` (`MIT/ast-finetuned-audioset-10-10-0.4593` + 5 negative controls, fail-closed calibration), and `restoring_active_fn` in `examples/colab/live_colab_e2e.py`.
- **Newly verified receipts (11 December 2026, detailed in [docs/evidence.md](docs/evidence.md)):**
  - *Dual 16 GB CUDA Linux 4-pillar `docs/always-on-controller.md` acceptance (`passed: true`, exit 0, [sanitized receipt](provenance/llamacpp-linux/dual16gb_always_on_acceptance_20261211.json)):* (1) 3-way A/B/C `libcuda.so.1` 512 MiB GPU + CPU 30 FPS benchmark (uncontrolled `llama-server` degraded `p95` by `+29.7%`, `18.88 -> 24.48 ms`; Adaptive Inference parked in `1.09 s`, restored `p95=18.68 ms`, then auto-resumed distinct `owner2`); (2) mid-tool foreground interruption killing active `g++` PGID `[574398]` with `owned_processes_exited=true` and durable feedback; (3) installed `NousResearch/hermes-agent v0.23.6` (`a6d60eda`) + full `ColabHost #1 -> snapshot -> ColabHost #2` restart + zero-duplicate-effect `reconcile_colab_operation()` (`tool_exec_count=1`, `resolution="completed"`, `retry_permitted=false`, WAL `history_len=1`, HTTP `200` `HERMES_RECONCILED_OK`); (4) authenticated loopback `/control/*` (`401` unauth, `200/201` Bearer) + stale telemetry fail-closed (`activity_unavailable`) + `0`-PID teardown.
  - *Hermes Agent `v1.0.2` (`750c82d8`) compatibility check:* Live `HermesSessionAdapter.open()` (WAL SQLite, turn-lease fencing, `append_tool_message`, read-only history) passed on both pinned `v0.23.6` and `v1.0.2`.
  - *Colab L4 MiniMax-H3 mixed-loader RAM-relief evaluation ([sanitized summary](provenance/colab-l4/l4_llamacpp_mixed_gguf_clip_ram_relief_20261211.json)):* Confirmed `unsloth/MiniMax-H3-GGUF`'s `qwen3vl_32b_minimax_h3-Q4_K_M.gguf` is rejected by `molbal/ComfyUI-GGUF` (`81f36548bbe8`, `loader.py:178`), while pairing official `Comfy-Org/MiniMax-H3` `minimax_h3_ref2va_pruned_int8_convrot.safetensors` (`UNETLoader`) with `nif0/Qwen3-VL-32B-Instruct-MiniMax-H3-GGUF` (`e3f56c201c0f`, `L0-49-Q4_K_M.gguf` + `mmproj-BF16.gguf`, `CLIPLoaderGGUF`) succeeded twice reproducibly (`1,133.24 s` and `1,116.97 s`) and raised minimum free host RAM from `1.169 GiB` to **`22.342–22.344 GiB` (`+21.17 GiB`)**; Phase 6 `540 s` restore timeout on those runs is retained honestly as an open investigation (HF cache directory isolation + GCE I/O throttling).
- **2026-12-11 Software Freshness delta:** `ggml-org/llama.cpp b13171` (`88405c1af`, active default); `NousResearch/hermes-agent v1.0.2` (`750c82d8`, WAL-verified alongside pinned `v0.23.6`); `Comfy-Org/ComfyUI v0.48.0` (audited, active pin remains `v0.47.4`); `molbal/ComfyUI-GGUF` (`81f36548bbe8`, evaluated for mixed GGUF CLIP); `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` remains explicitly rejected (locked baseline unchanged: `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` `IQ3_S`).
- **Remaining open gates (not yet claimed):** (1) physical OS reboot & power-cut recovery; (2) real Windows desktop browser/game/video everyday qualification & multi-hour/full-day soak; (3) native Windows `llama.cpp` adapter; (4) Colab L4 mixed-loader Phase 6 restore completion (with isolated `local_dir` downloads avoiding `~/.cache/huggingface/hub` multi-model scan) + visual defect resolution + independent human listening verification (`replaces_human_listening=false`); (5) additional native engines (Ollama, vLLM, SGLang, LM Studio, MLX-LM) and additional agents.

**Colab T4 & L4 always-on verification — 8 December 2026 (`feat/colab-t4-l4-always-on`):**
The standalone Linux/Colab runtime (`src/adaptive_inference/colab/` and
`examples/colab/`) completes M1–M6 contract implementation and hardware-partitioned
live verification against the user-directed checkpoint
[`ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`)](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/main/IQ3_S),
initially verified on `Niko1221/Strata v0.2.28` + `ComfyUI v0.47.0` and
subsequently upgraded (user-approved) and re-verified live on
[`Niko1221/Strata v0.2.29`](https://github.com/Niko1221/Strata/releases/tag/v0.2.29)
(`3f72fa282604`, `strata-control 0.1.77` commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`,
`strata-engine 0.1.73` from `v0.2.29` `strata-feed.json`) and
[`Comfy-Org/ComfyUI v0.47.4`](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.47.4)
(`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`), with pinned `hermes-agent v0.23.6`
(`a6d60eda2aa6d0bf59189a79647ca8e35600a141`), `ComfyUI-GGUF` (`6ea2651`), and
Python `3.14.8`. The user explicitly rejected switching to
`ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` (logged in freshness audit only; zero
switch/download performed). Historical
[`Niko1221/Strata#1493`](https://github.com/Niko1221/Strata/pull/1493) is
retained in history/research only (no upstream PR modification without target
validation). All 11 `v0.2.28`/`v0.47.0` receipts remain preserved alongside the
5 `v0.2.29`/`v0.47.4` receipts:

- **Tesla T4 receipts (`provenance/colab-t4/`):**
  - *`v0.2.29` (`t4_v0229_suite_result.json`, `t4_v0229_e2e_result.json`):*
    `IQ3_S --mmap-experts` live load (`90.8 s`, `7.349 GiB` avail RAM), Tier-1
    `shrink_vram(1400)` -> `1,929.8 MiB` & `restore_vram(0)` -> `703.8 MiB`,
    live `T4_V0229_OK` (`213.87 s`, `0.4 tok/s`, `61.0%` hit), external PGID
    `h264_nvenc` + CPU Tier-2 park (`14,912.7 MiB` free VRAM, descendant PGID
    `169381` exited, `port_free=true`), `recovery_s=5.0` hysteresis resume
    (`new_owner_id: strata-b463bb6fa0254add94804a11cac81f49`,
    `distinct_owner=true`), interrupted+passed `cpp17-stdout` (`23 units`) +
    live `h264_nvenc` (`90` frames, `LD_LIBRARY_PATH=/usr/lib64-nvidia`,
    `job_memory_mib=None`), snapshot restore & `Hermes v0.23.6 SessionDB`.
  - *Preserved `v0.2.28` (`t4_suite_result.json`, `t4_live_e2e_result.json`, `t4_soak_result.json`):*
    initial `--mmap-experts` E2E (`180.07 s`, `~0.5 tok/s`), crash orphan
    cleanup (`rc=-15`), honest T4 media refusal without quant downgrade, and
    3-cycle fault-injected soak.
- **NVIDIA L4 receipts (`provenance/colab-l4/`):**
  - *`v0.2.29` + `v0.47.4` (`l4_v0229_v0474_e2e_result.json`, `l4_v0229_v0474_autonomous_full.json`, `l4_v0229_v0474_suite_result.json`):*
    `72/72` Linux non-lineage unit tests (`9.109 s OK`), `IQ3_S --resident-experts --vision`
    load (`89.42 s`, `43.729 GiB` avail RAM), Tier-1 `2048 MiB` shrink/restore
    (`2,171.125 / 1,989.125 MiB` free), `acquire_tool(COLAB_COMFY_VIDEO_REQUIREMENTS)`
    Tier-2 park (`24.24 s`, `51.123 GiB` avail RAM, `22,563.125 MiB` free VRAM),
    `ComfyUI v0.47.4` `Turbo Q8_0` (`steps=8`, 2-car prompt, `111.31 s`,
    `34.598 GiB` min RAM) -> **full 20-step `MiniMax-H3 Ref2VA 8-bit` 141-frame
    MP4** (`1,164.46 s`, `min_available_ram_gib=1.218`,
    `peak_vram_used_mib=22,750.88`), clean ComfyUI stop -> `complete_tool`
    auto-restore of `Strata v0.2.29` (`174.8 s`, `distinct_owner=true`), live
    `IQ3_S + CPU strata-vision` multimodal review (`304.03 s`, `6.4 tok/s`,
    `90.3%` hit — confirming both cars present, generally good front/angled
    identity and plausible motion, with honest frame-140 side-view checkered
    texture drift), and `validate_media_output` passed (`960x544, 141 frames,
    24.0 fps, 5.875 s, 0.0 s start/duration delta, 0.0417 s A/V onset delta,
    -14.00 dBFS RMS`).
  - *Preserved `v0.2.28` + `v0.47.0` (`l4_resident_smoke_result.json`, `l4_media_step2_baseline.json`, `l4_media_step3_adaptive.json`, `l4_vision_review.json`, `l4_autonomous_runner_full.json`, `l4_suite_result.json`, `l4_turbo_124f_result.json`, `l4_minimax_124f_result.json`):*
    co-optimized 141f baseline vs adaptive comparison, 124f tuning, and
    earlier 8-step video critique (`l4_vision_review.json`).
- **Material Colab limits preserved (visual realism & semantic audio NOT unconditionally passed):**
  `unsloth/MiniMax-H3-GGUF` lacked `minimax` arch support in `city96/ComfyUI-GGUF`,
  so L4 media used official `Comfy-Org/MiniMax-H3` 8-bit `safetensors` +
  `Comfy-Org/Qwen-Image-2.1` BF16 VAE. Windows `2 * bundle_bytes + 7 GiB`
  (`103.3 GiB`) refuses on L4 (`52.96 GiB` RAM, 0 swap); with Strata Tier-2
  parked and `--cache-none`, `MiniMax-H3` 141f completes with `1.196–1.218 GiB`
  min free RAM (`< 7 GiB`) and `22,750.88–23,006.88 MiB` peak VRAM (`~27–283 MiB`
  below L4 ceiling), documented with `--revalidated-ram-floor-gib 48.0`.
  Upgrading to `ComfyUI v0.47.4` 20-step improved identity/motion over the
  earlier 8-step run (`l4_vision_review.json`), but frame-140 side-view
  checkered texture artifacting remains honestly noted and
  `semantic_audio_acceptance` remains `incomplete`
  (`vision_cannot_substitute_for_audio=True`).
- **Offline calibrated audio-classifier & real-MP4 sync validation (`2026-12-08`, zero GPU spend):**
  Added optional `examples/colab/audio_review.py` (`MIT/ast-finetuned-audioset-10-10-0.4593`,
  `BSD-3-Clause`, `f826b80d2822`, predeclared sigmoid thresholds) and reproducible
  `examples/colab/live_colab_e2e.py` (exact verified ComfyUI `v0.47.4` `Turbo Q8_0` +
  `MiniMax-H3 Ref2VA` 20-step 141f workflow graphs, 6-frame contact sheet extraction,
  `max_tokens=10923` vision payload default). On CPU (`l4_audio_classifier_eval.json`),
  AST rejected **5/5** synthetic negative controls (`0` false positives) and passed
  `124f`, `step3_141f`, and **`v0474_20step_141f`** (`Vehicle 0.4523`, `Car 0.4258`,
  `Car passing by 0.1356`, `Accelerating, revving, vroom 0.1045`, `Race car 0.0888`,
  `Tire squeal 0.0800`, `Music 0.0166`, `Speech 0.0236`, sustained `1.0`), while
  honestly retaining **`step2_141f` FAIL** (`Car 0.1651 < 0.20`, `Car passing by 0.0982 < 0.10`).
  Real `ffmpeg`-derived faulty MP4s (`l4_real_mp4_sync_probe.json`) confirmed
  `validate_media_output()` detects both `+0.50 s` timestamp offset and `+1.50 s`
  content-delayed audio with matching `0.0 s / 5.875 s` timestamps. Note:
  `replaces_human_listening: false` — independent human listening and full visual
  realism remain separate from automated AudioSet classification.
- **PR #43 merge & follow-up live Colab T4 / CPU verification (`2026-12-08`):**
  - **[PR #43](https://github.com/midhatn/adaptive-inference/pull/43)** merged `7604e08c60956070f0252871c7180c621d4593af` into `main` at **`e1ef49786faa5bbae3d4195d8c68be8c8400a8b5`** (identical tree `3d28ab41d2f25d0550ac57fd48f5a86af12e5555`) after **14/14** hosted CI jobs passed (`push` `48041876741` and `pull_request` `48041887553`). Post-merge `main` push run `48047069625` passed `6/7` on attempt 1 with an intermittent pre-existing timeout in `portable (windows-latest, 3.12)` (`test_continuation_host.py:319`, `30 s` budget untouched; retained in [`hosted-ci-48047069625-attempt1.json`](provenance/colab-linux-runtime/hosted-ci-48047069625-attempt1.json)), and passed **`7/7`** on attempt 2 (job `147429081015`, `29m09s`).
  - **T4 Standard (`7604e08`, [`t4_std_7604e08_daemon_e2e.json`](provenance/colab-t4/t4_std_7604e08_daemon_e2e.json)):** `88/88` `test_colab_*` passed on Linux Python `3.12.3` (`68.596 s`; `82/82` non-lineage on Python `3.13.16`, `4/6` lineage AST tests differed solely due to Python 3.13 `ast.dump()` format while 100% of byte SHA-256 hashes matched), real Linux `/proc/mounts` `..` + symlink FUSE refusals passed, live `Strata v0.2.29` (`IQ3_S --mmap-experts --ple-io direct --vram-elastic`, `max_tokens=10923`, `owned_pgids=[13285, 13311]`, zero false `external_gpu_contention`) returned exact `T4_CLI_7604E08_OK` (`252.122 s`, `0.4 tok/s` decode, `61.8%` GPU hit), real POSIX `cpp17-stdout.v1` unexpected `SIGKILL` (`rc=-9`) pending-effect recovery succeeded with **exact 1 compiler execution** (`177.241 s` remaining before `CLOCK_BOOTTIME` deadline), and changed-`boot_id` budget enforcement refused unclean reopen and monotonically tightened clean reopen (`600 s` → `599.75 s` → `479.74 s`).
  - **T4 HighMem (`7604e08`, `50.99 GiB` RAM, [`t4_highmem_7604e08_e2e.json`](provenance/colab-t4/t4_highmem_7604e08_e2e.json)):** Completed Experiments A–E live on real `Strata v0.2.29` + `IQ3_S` (`simulated_mock_adapter=false`, `scripted_llm_replies=false`, `cos_used=false`). (A) `strata-engine 0.1.73` fell back from pinned `--resident-experts` to OS page-cache `--mmap-experts` because Colab's `/proc/self/cgroup` returns `/../../jupyter-children`, yet 44.5 GiB page cache reached `1.3 tok/s` cold / `2.3 tok/s` warm / **`6.0 tok/s` avg sustained (`15.1×` T4 Std) / `8.9 tok/s` peak (`22.25×` T4 Std)** (`99%` EWMA page-cache hit), and `shrink_vram(3000)` freed `+1,414 MiB` (`3,599 → 2,870` slots) then restored cleanly. (B) Full-budget `max_tokens=10923` untruncated (`finish_reason="stop"`, `3,674` completion tokens = `2,257` reasoning + `1,417` final answer, `735.896 s`) critique of `turbo_q8_v0474.png` + 6-frame `contact_sheet_3x2.png` (`[0, 28, 56, 84, 112, 140]`) reported **Presence PASS, Identity PARTIAL/DEGRADED, Artifacts FAIL, Motion PARTIAL (`visual_quality_passed_cleanly=false`)** due to progressive warping/wing detachment peaking at frame 140. (C) Live 3-way M3 coexistence (`ffmpeg h264_nvenc` + 2-worker CPU pulse): `no_ai_control` `1.2557 s` NVENC / `9.4299 s` CPU; `uncontrolled_ai` `1.5501 s` (`+23.4%`) / `10.9276 s` (`+15.9%`); `adaptive_controlled` steady yielded (parked at `t=3.838 s` via clean `SIGTERM`) **`1.2699 s` (`+1.1%`) / `9.5246 s` (`+1.0%`)**; immediate `/background/v1` deferred with HTTP `503` in `1.9 ms` while `/v1` finished HTTP `200 stop`; `5.042 s` recovery dwell restored a distinct owner. (D) Live-`Strata v0.2.29` 2-cycle M6 soak showed zero leaks (`0.0 MiB` VRAM delta, `+0.003 GiB` RAM delta, `open_fds` `26 → 24 → 26 → 24 → 26`, `sqlite_bytes=[20480, 20480]`, distinct owners, SHA-256 verified snapshots). (E) Unscripted `IQ3_S` `cpp17-stdout.v1` tool handoff generated valid C++17, Tier-2 parked Strata, ran CMake/g++/CTest (`11.761 s`, `23 units\n`, `stdout_sha256=0ea4bc14bc88...`), restored a distinct owner (`84.769 s`), and accurately summarized the verified stdout and hash prefix.
  - **Six runtime fixes caught on T4 & live-verified on Colab CPU ([`colab_cpu_pr44_fixes_live_verify.json`](provenance/colab-linux-runtime/colab_cpu_pr44_fixes_live_verify.json)):** Patched `cli.py` (prefer bundled `control/python/bin/python3`; cold unparked `colab start` + `--startup-timeout`), `linux_activity.py` (`/datalab/` supervisor prefix match without excluding `colab_kernel_launcher`; per-PID ~1.0 s rolling CPU window + single-jiffy `USER_HZ` guard), `hermes_bridge.py` (real `Hermes v0.23.6` `persistence_assembly` `profile_scope` / `open_persistence` / `@contextmanager open_persistence_reader` repository protocol, preserving fail-closed refusal when turn-lease fencing is absent), `boot_state.py` (exclude transient `control.token`, `control-state.json`, `host.lock`, `runtime-owner.json` from snapshots), and `setup_colab.py` (complete verified `Strata v0.2.29` `serve.server` keys/flags + `--resident-experts`). Live CPU check passed `103/103` `test_colab_*.py` on Python `3.12.3`, bundled `import serve.server` (`rc=0`), `0` false idle resets in `100` × `0.15 s` samples with immediate external burst detection, all-4 transient exclusions on `sync-state`, and real `Hermes v0.23.6` `persistence_assembly` read-write + read-only roundtrip with zero `DeprecationWarning`s.
  - **L4 GGUF `Q4_K_M` retry status ([`l4_gguf_q4km_provisioning_unavailable.json`](provenance/colab-l4/l4_gguf_q4km_provisioning_unavailable.json)):** `7` provisioning attempts for `L4 / SHAPE_STANDARD` across `2`, `1`, and `0` active GPUs (`SUBSCRIPTION_TIER_PRO_PLUS`) returned `FAILED_PRECONDITION: Precondition check failed.` No alternate GPU tier was silently substituted.
  - **Clean stop & next open work (paused `2026-12-10`):** Zero Colab runtimes remain running. Remaining open items for a future contributor: (1) re-run the L4 `MiniMax-H3` GGUF `Q4_K_M` text-encoder test (`molbal/ComfyUI-GGUF` `35da9968d8ee` or merged upstream `city96/ComfyUI-GGUF` PRs `#481`/`#492`/`#493`) once L4 capacity returns; (2) address visual quality defects in `MiniMax-H3` 141-frame output and perform independent human listening (`replaces_human_listening: false`); (3) note caller wiring of active tool grant child PGIDs in `owned_pgids_fn` when combining `LinuxActivityReader` with `run_linux_cpp_recipe` (retained Exp E attempt 1 self-interruption `3eade3d8dd5443b1a82df21e07a5bf0d`) and live GPU smoke of the post-PR #43 CLI startup path; (4) track upstream `strata-engine` cgroup path handling for `/../../jupyter-children` in Colab containers and evaluate Windows/reboot continuation items from 9 November 2026 below.
- **Software Freshness Audit (`2026-12-08`, preserved alongside tested receipts):**
  `Niko1221/Strata` tested `v0.2.28` (`engine 0.1.73`) and then user-approved
  upgrade `v0.2.29` (`3f72fa282604`, `strata-control 0.1.77` commit
  `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`, `strata-engine 0.1.73` from
  `v0.2.29` `strata-feed.json`, published `2026-12-08T06:29:11Z`);
  `NousResearch/hermes-agent` tested `v0.23.6` (`a6d60eda2aa6d0bf59189a79647ca8e35600a141`,
  latest GitHub release `2026-12-02`; `main HEAD` `c4d08937bdf2` on `2026-12-08`);
  `Comfy-Org/ComfyUI` tested `v0.47.0` and then user-approved upgrade `v0.47.4`
  (`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`, `2026-12-08T06:33:09Z`);
  `city96/ComfyUI-GGUF` remains at `6ea2651e7df6` (`2026-01-12`);
  `unsloth/Qwen-Image-2.1-Turbo-GGUF` (`bd53e520a644...`, `2026-11-11`),
  `Comfy-Org/Qwen-Image-2.1` (`aacf31a6d48e...`, `2026-10-29`), and
  `Comfy-Org/MiniMax-H3` (`4b53a3519143...`, `2026-11-15`) are at latest
  upstream revisions; `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF`
  (`44ffdcf79f095f919c39039aec829d7591813fe9`, `lastModified 2026-12-07T16:57:45Z`)
  was logged as an optional newer candidate and explicitly rejected by the user
  (zero switch/download; verified baseline remains
  `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` `IQ3_S`).
- **Hosted CI preservation (`70f4ae6`, run `48032469586`):** Original push
  [CI run 48032469586](https://github.com/midhatn/adaptive-inference/actions/runs/48032469586)
  passed `offline-source`, `ubuntu-latest` (`3.11`/`3.12`), and `windows-latest`
  (`3.12`), failed both `macos-latest` jobs (`test_colab_cli.py:498`, missing
  `/proc/mounts` fallback), and cancelled `windows-latest` (`3.11`) at the
  30-minute whole-job limit mid-`python -m build` after all test/verification
  steps passed. Retained unchanged in
  [`hosted-ci-48032469586.json`](provenance/colab-linux-runtime/hosted-ci-48032469586.json);
  corrected in successor commit with `darwin-local` default-`/proc/mounts`
  handling (Linux and explicit missing `proc_mounts_path` stay strictly
  fail-closed) and `.github/workflows/ci.yml` `portable` `timeout-minutes: 45`.

**Integrated development source — 9 November 2026:** PRs #34–#39 merged in
dependency order into `main` at `f362ed0ed8c0f9f6552bd71c9c3ba9e8a847aa3a`.
Its tree `7d17387075e4ac11be05384c5c1b109eaa76f149` exactly matches reviewed
automatic-recovery head `08053a00d92c065b88bda3ce14f80a7cfe078f0f`.
This integrates the bounded compiler/video recipes, known-result reconciliation,
automatic worker replacement and durable reboot-budget foundation. Saved-task
application reopening was already on main. The [Unreleased notes](CHANGELOG.md#unreleased--development-after-040a1)
describe these development capabilities; published `0.4.0a1` artifacts retain
their original scope. [PLAN.md](PLAN.md) is the authoritative goal, milestone
order and next-work plan. M3–M5 and daily-use qualification remain incomplete.

The active goal also requires the [agent engineering practices](docs/multi-agent-collaboration.md#engineering-practices).
The follow-up [Windows CI fixture correction](docs/evidence.md#follow-up-windows-ci-fixture-correction)
retains two original hosted failures and twelve passing targeted checks, including
negative expiry checks. Production deadlines and runtime source are unchanged.
Its historical-reader follow-up retains a separate failed hosted pair and an
incomplete local sweep (118 passes, 27 unfinished at the original outer guard).
The next hosted run exposed two untested aliased helper callers; a shared
module-level guard fixes that dependency, with twelve focused successor checks
passing across direct/aliased callers and historical-source assertions.
Use the exact current PR checks before integrating; historical or local passes
do not override a failed required check. Main branch protection is enabled.

[PR #40](https://github.com/midhatn/adaptive-inference/pull/40) has now merged
at `d33c979e1047f9c125ab94788fcbb2b3d8ef6c12` with its exact reviewed tree.
All 14 original hosted jobs passed, including 12 full-core and 12 distribution
checks; the [canonical record](provenance/ci-fixtures/2026-11-09/record.json)
retains those outcomes without changing earlier failures or qualification scope.

**Latest bounded M4 gate — 9 November 2026:** the
[installed active-compiler interruption case](provenance/compiler/installed-active-tool-interruption-2026-11-09.json)
passed 61 independent closed-evidence checks. One actual Hermes SDK worker
interrupted a running CTest operation, durably retained its feedback and completed
a distinct successful compiler call: three provider requests, two effects and the
same original task/deadline. Provider replies, foreground/resource observations
and inference-owner actions were scripted. The
[observer shutdown correction](provenance/video-coexistence/observer-shutdown/record.json)
has source/component and owned-loopback evidence; it does not relabel earlier
physical observer failures.

**Preceding accepted M4 increment:** automatic desktop recovery of a pending
compiler/video operation after worker loss. `DesktopComposition` now detects
a non-zero worker exit with one pending effect whose exact terminal result is
held by the live tool host, exports `CompilerHost.terminal_receipt`, runs the
ordinary `reconcile` command and launches one replacement worker that keeps the
task, session, original deadline, counters, reopen context and durable budget.
It passed the complete [1,595-test local core suite](provenance/automatic-tool-recovery/local-validation-2026-11-08.json)
and all 16 remaining workflow commands after a tests-only correction (the
failed first run is retained). The [installed SDK trial](provenance/automatic-tool-recovery/installed-worker-loss-2026-11-08.json)
passed 21 closed-review checks, and the [physical IQ3_S foreground trial](provenance/automatic-tool-recovery/physical-foreground-recovery-2026-11-08.json)
passed 49 closed-audit checks: Explorer F5 parked inference, NVENC ran, the
first worker exited with code 86, and the host recovered automatically. The
separate observer failed during shutdown; the accepted task/cleanup audit does
not erase that failure. Recovery requires the live host's exact completed result
and does not qualify interruption of an active tool or loss of that host.

**Next bounded work:** qualify active-tool interruption with actual IQ3_S and
physical foreground activity using the reviewed observer correction. Reuse
existing cancellation and ownership mechanisms and research any missing behavior
before implementation. Worker loss during an active tool, whole-host loss, successful
OS-reboot continuation and broad desktop/media qualification remain open under
the roadmap. Preserve unchanged IQ3_S quality and the closed accepted/failed
cases; a new experiment needs a fresh case, not a renewed historical budget.

## Preceding evidence and integration history

The following dated sources explain how the integrated result was reached.
Their historical tests and installation identities remain separate; they are
not instructions to replay accepted cases or rebuild the released alpha.

**Preceding increment (PR #38):** recover a pending compiler/video operation when
the tool host has retained its exact terminal result but the worker disappeared
before recording completion. Reuse the existing explicit reconciliation path,
native lease and task journal; unknown outcomes remain unresolved. This new
pending-effect branch passed 104 distinct component tests (including 15 new tests),
independent source/evidence review, 24 source-preservation checks, and the complete
[1,578-test local core suite](provenance/pending-tool-recovery/local-validation-2026-11-02.json)
plus all 16 remaining workflow commands, 1,403-file/77-module package verification
and a fresh isolated host/worker installation. The first component attempt
found two incorrect test expectations; their corrections changed tests only and
the unsuccessful attempt is retained. The fresh
[installed SDK pending-effect worker-loss trial](provenance/pending-tool-recovery/installed-worker-loss-2026-11-02.json)
now completed: a worker exited with code 86 after the host finished one actual
video effect and before recording completion in the task journal; the coordinator
exported `CompilerHost.terminal_receipt`, retired the old binding, ran ordinary
reconciliation to repair both the effect journal and missing native feedback,
and completed the same task with a replacement worker within its original 900-second
deadline. Provider replies and resource observations were scripted. Independent
closed review passed 99 checks with 74 original case files unchanged. Automatic
desktop recovery and unchanged-IQ3_S recovery were separate gates for this
increment; the later bounded result above now supplies that evidence.

The preceding [completed-feedback increment](https://github.com/midhatn/adaptive-inference/pull/37)
was published in draft at `93eba3ce4eee9609283f360fb7ca51b6c136e8bb` and merged
with the validated video fixture correction at `3a07a7776ed41fc811aa92ef2f8ee0b9639d13f9`,
stacked on [the video recipe](https://github.com/midhatn/adaptive-inference/pull/36).
Both original hosted workflows at `93eba3c`, `e62a291`, and merged ancestor `3a07a77`
passed all 14 jobs, 12 core suites and 12 distribution checks. The completed-feedback work extends the validated
[agent-requested GPU video recipe](docs/video-tool-recipe.md) from a safe
installed-worker restart to a specific unexpected-worker-loss boundary.
The completed-result feedback repair is now implemented through the existing
explicit reconciliation command. It passed ten new component tests, 49 related
tests, source-preservation checks and the complete 1,557-test local core suite.
The fresh installed SDK worker-loss trial now completed: a worker exited after
one actual video effect, ordinary reconciliation restored its missing feedback,
and a replacement completed the same task within its original deadline. Provider
replies and resource observations were scripted. Independent closed review
passed 99 checks with 74 original case files unchanged. Unchanged-IQ3_S recovery and automatic desktop
recovery were separate gates for that increment, subsequently covered at the
narrow boundary above. The first trial stopped on a private checker
projection error and remains recorded as failed.
The [safe-restart gate](provenance/video-tool/installed-worker-restart-2026-11-02.json)
preserved one completed video operation across two workers in the same task and
original time allowance. Provider replies and resource observations were scripted;
the installed SDK and video execution were real. Its separate fresh
IQ3_S trial passed 47 primary checks, 34 independent functional checks and a
separate 17-check foreground review. The earlier [compiler recipe](docs/compiler-tool-recipe.md)
also passed its bounded foreground/task gate. The reboot candidate at `84ef4d2`
has passed all 14 original hosted jobs/12 distribution checks. Its first actual
Windows Restart preserved saved work but expired before continuation; the
[attempt record](provenance/installed-reopen/reboot-budget/physical-restart-expired-2026-11-02.json)
retains that failure and the separate observer timeouts. The installed reader
refused the expired task before another app/worker launch. Successful reboot
continuation remains open after integration of PR #34's source. Never replay or renew this
consumed attempt. Its documentation update at `f94e11b` also passed its original
14 hosted jobs and 12 distribution checks, independently verified on attempt 1;
PR #34 records both runs. That source integration does not change the fixed
installation or qualify successful physical reboot. The inert
[M3 focus-switch rehearsal](provenance/video-coexistence/inert-focus-switch-2026-11-01.json)
passed at the earlier installed source with no inference or playback measurement.
Its task is closed. Video-surface attribution and a complete measured comparison
remain open; whole-window dimensions are not browser viewport measurements.

The isolated compiler source now connects explicit task opt-in, the Hermes
plugin tool, selected-worker HTTP binding, fixed compiler recipe, Stop ordering
and read-only saved-result evidence. Review found and corrected the old
file-only request audit and continuation effect-log comparison. Focused checks
cover these paths. The [local validation](provenance/compiler/local-validation-2026-11-02.json)
passed all 1,499 core tests, all 90 provenance checks across complementary runs,
the remaining workflow gates, a 73-module package and fresh host/worker installation.
Historical-source preservation, the actual readonly Hermes SDK reader, and the
[fixed-template LLVM/CMake/CTest run](provenance/compiler/template-native-validation-2026-11-02.json)
also passed at their recorded scope. The template produced exactly `23 units`
and released all owned compiler processes.

The [installed SDK evidence](provenance/compiler/installed-sdk-evidence-2026-11-02.json)
now verifies actual Hermes dispatch, compiler-error feedback, corrected source and
completion in one original task. Three provider answers and resource observations
were scripted; the compiler, SDK, HTTP route and durable history were real.
The original full harness still failed its final file-preservation comparison.
An independent 54-check audit verified the completed workflow using copied
databases, without repeating effects or changing original files. A copied-reader
diagnosis reproduced SQLite sidecar creation; the original historical file delta
was not retained. Preserve that limitation and all earlier failed attempts.
The [public task/setup path](examples/tasks/compiler-stdout/README.md) passed nine
focused checks and actual setup generation with the same installed runtime.
PR #35 published the compiler candidate at `414b767`. Across both original hosted
runs, all 14 jobs, 12 portable core-test steps and 12 distribution checks passed.
The first [physical IQ3_S compiler task](provenance/compiler/physical-compiler-evidence-2026-11-02.json)
then completed: two actual model requests, one successful compiler operation,
exact `23 units`, native release before the tool grant, restoration before the
second request, and normal application/worker/compiler cleanup. The original
900-second allowance remained unchanged. Thirty-one completed audit checks and
a separate 26-check functional review support this narrow result.

The original full audit failed because it required reboot-specific metadata
from an ordinary same-boot CLI run. A separate copied-state diagnosis verified
the fixed deadline; it did not change that failed result. The unchanged foreground
onset predicate also failed: the composite action finished after request 1, so
no post-action sample proved overlap. The separate observer exited 1 after
three connection errors. Preserve all three limits, the failed projection
diagnostic, and the original files. Do not replay the completed task.

The [fresh second trial](provenance/compiler/physical-foreground-compiler-2026-11-02.json)
at documentation head `c72e265` now passes the bounded compiler/foreground gate:
44 primary checks and 34 independent review checks. One complete Explorer F5
and refresh was bracketed between first-request-active observations; 82 matching
activity samples covered the hold through parking. The first native owner
confirmed 8/8 exits before the compiler grant; one build/test produced exact
`23 units`; a distinct owner served request 2 and confirmed 9/9 final exits.
Normal Stop, the original allowance and all 73 runtime modules were preserved.
Only the prospective checker budget block and observation procedure changed;
the strict onset predicate and production runtime stayed fixed. Both actual
tasks remain closed. The second observer also exited 1; retain that independent
shutdown failure even though the task and foreground checks passed.

The fixed [GPU video recipe](docs/video-tool-recipe.md) now reuses the earlier
checked encode/probe/decode commands and existing compiler process owner.
Its [actual-tool component run](provenance/video-tool/native-component-2026-11-02.json)
passed using pinned FFmpeg/FFprobe 8.1.1: three stages and retained children
exited zero, final job accounting was empty, and the exact 90-frame clip matched
the earlier artifact hash. Native inference and resource observations were
scripted; this is not installed-agent or real-model video acceptance.

The source connects explicit v3 task opt-in, pinned video settings, the existing
host/worker operation owner, exact video feedback and saved completion. A small
two-recipe selector preserves compiler wire/receipt contracts; each deployment
selects compiler or video for now. Review also corrected the saved-task verifier
and later-task admission check to recognize video. The [local gates](provenance/video-tool/local-validation-2026-11-02.json)
passed 1,541 core tests, 16 remaining workflow commands, package verification and
a fresh host/worker installation. The [installed SDK gate](provenance/video-tool/installed-sdk-evidence-2026-11-02.json)
passed with scripted provider replies and real video execution. The
[first real task](provenance/video-tool/physical-video-evidence-2026-11-02.json)
completed the useful work but missed its foreground action. The
[fresh second task](provenance/video-tool/physical-foreground-video-2026-11-02.json)
passed the unchanged onset predicate and complete task audit: 47 primary,
34 independent functional and 17 separate onset-review checks. These overlapping
counts are not added together. It retained the entire F5 action bracket,
87 matching foreground samples, native release before video, durable feedback,
model restoration and normal Stop. Both observer shutdowns still failed.
The runtime, IQ3_S settings and original 900/90-second limits stayed fixed.
Keep both consumed tasks closed. A subsequent [installed safe-worker restart](provenance/video-tool/installed-worker-restart-2026-11-02.json)
passed an independent 58-check review. The first worker saved one actual video
result and stopped cooperatively; a replacement worker used that exact feedback
and completed without dispatching the video again. The original task, session,
deadline and two-request accounting were preserved. This headless SDK gate used
scripted provider replies and resource observations; it does not qualify an
abrupt crash, actual-model restart, application restart or computer restart.

The original CI for `66deb339` is closed: 12 of 14 jobs passed, and both
Ubuntu/Python 3.12 jobs hit their 15-minute whole-job limit during distribution
verification. All 12 core-test steps passed. The [timeout record](provenance/video-tool/hosted-ci-timeout-2026-11-02.json)
preserves both interrupted checks. The portable job allowance is now 30 minutes,
with commands, assertions and product limits unchanged; the successor head needs
its own original hosted CI result.

The new [completed-result repair](docs/video-tool-recipe.md#completed-result-feedback-repair)
and [pending-operation terminal-receipt repair](docs/video-tool-recipe.md#pending-operation-with-a-verified-host-result)
handle unexpected worker loss both after durable tool completion and earlier after
the host finishes a tool operation before the worker records completion. Both
routes use the existing native turn lease, task journal and artifact checks, while
keeping unknown effects fenced. Both the [completed-result SDK evidence](provenance/recipe-reconciliation/installed-worker-loss-2026-11-02.json)
and [pending-effect SDK evidence](provenance/pending-tool-recovery/installed-worker-loss-2026-11-02.json)
are complete. Next integrate automatic desktop recovery through the same verified
reconciliation path and qualify active-tool interruption and unchanged-IQ3_S recovery.
Successful reboot continuation, observer shutdown diagnosis and the autonomous media workflow retain separate
gates. This single foreground episode is not sustained desktop-performance evidence.

**Installed application-restart result:** the ordinary IQ3_S task has now passed
same-boot close/reopen at installed source `6ac601546daf32d96e38b6689a5818e4cc8dafa8`.
A confirmed input read survived Stop, the first resumed request used it, and the
correct 23-unit output was written once within the original deadline. A third
launch displayed the completed result without a worker/model call or changes to
the eight checked canonical files. See the [record](provenance/installed-reopen/application-restart-2026-11-01.json)
and [evidence/limits](docs/evidence.md#installed-application-restart).
Physical work and independent review are complete; do not replay the trial.
PR #31 merged at `8396676dcc55ffbbf09e0ff640db9238519a07ea` with the exact reviewed
`c6f2062` tree after all 14 original hosted jobs and 12 distribution checks passed.

PR #32 merged at `3400501bb8ae47802aa87616b55b123db4fc46a5`, with exactly the
reviewed `4c4ef74d257122f0a56b9b9ca4bdeb00061f04b1` tree, after all 14 original
hosted jobs and 12 distribution checks passed. Its original post-merge run also
passed seven jobs and six distribution checks. Its fixture fixes are
integrated into PR #31 without changing the physically tested runtime. Both
branches' source evidence remains intact. The combined source passed 83 affected
checks and all 1,352 local tests. Exact-head package verification passed for
1,233 source files/62 runtime modules; all committed bytes matched its input.
The original post-merge run is tracked separately from these completed gates.

**Earlier source increment:** later tasks created through the open controller
now receive the same recovery context and host lock, and appear in the bounded
saved-task selector. Its 49 affected component checks and 75 source-preservation
checks passed; the predecessor regression failed at the missing context as
expected. The [source-bound record](provenance/installed-reopen/handover-tasks/README.md)
separates these checks from the accepted initial-task physical trial. The complete
combined suite passed 1,359 tests in 413.619 seconds. Package checks passed for
1,244 source files/62 runtime modules; the original hosted runs passed all 14
jobs and 12 distribution checks on `50232cf`. These are predecessor checks. The first
installed A-to-B attempt stopped normally but failed its closed checker because
of an admission JSON digest mismatch in that checker. The
[failed attempt](provenance/installed-reopen/handover-tasks/first-installed-attempt-2026-11-01.json)
is retained without reopening or a renewed budget. Corrected checker copies
passed five focused checks and a separate clock-independent closed diagnostic.
The fresh second attempt then exposed a runtime capability mismatch: Hermes
advertised search and patch alongside read/write, while recovery supports only
read/write. Inventory B chose search, was refused before a tool operation, and
exited before a read or normal Stop. A later missing-output check hid the primary
failure. See the [second attempt](provenance/installed-reopen/handover-tasks/second-installed-attempt-2026-11-01.json).
The correction uses Hermes' existing custom toolset API, verifies the advertised
capabilities, and checks native failure before output acceptance. It passed 35
behavior checks, 80 source checks and the [complete 1,369-test suite](provenance/installed-reopen/tool-capabilities/integration-validation-2026-11-01.json).
The first full-suite mutation-fixture failure and its two-check correction remain
retained. The corrected source `b35b631aca9ec37da9955903b87463201a6b3630`
subsequently passed package verification, all 14 original hosted jobs and 12
distribution checks, fresh installation, and the [actual pinned SDK fixture](provenance/installed-reopen/tool-capabilities/installed-sdk-validation-2026-11-01.json).
The fresh [later-task IQ3_S trial](provenance/installed-reopen/handover-tasks/installed-restart-2026-11-01.json)
also passed independent review: A completed, ordinary New task created B, one
confirmed B read survived safe Stop, and a new paused application resumed that
same B within its original 900-second deadline. Three model calls total, two
after reopening, produced one correct 23-unit write. A third launch viewed the
result without work or changes to the eight B files, eight A files or admission
database. All three app parents joined normally; both observers' bounded
post-shutdown connection-error exits remain recorded. Earlier attempts remain
closed and failed. Do not replay the accepted third trial.
PR #33 merged at `3aad3146a5902ad564f830cbe3d6e046a2261a8d` with exactly the
reviewed `c7d6493` tree, after all 14 original hosted jobs and 12 distribution
checks passed. The publication preserved all 62 qualified runtime modules.
Its original post-merge run also passed all seven jobs and six distribution
checks: [run 41344255013](https://github.com/midhatn/adaptive-inference/actions/runs/41344255013).

The next bounded change is [durable allowance across Windows boots](docs/reboot-budget.md).
It reuses fixed expiration and existing owned checkpoint transactions. The
working integration preserves a confirmed read through a controlled changed-boot
Stop/reopen/resume test and one output write. This is source-level evidence;
123 combined behavior checks, 104 source-preservation checks and the complete
1,394-test suite passed. See the [source-bound validation record](provenance/installed-reopen/reboot-budget/validation-2026-11-01.json).
Corrected source `260187a` passed package verification of 1,280 source files and
63 runtime modules, all 14 original hosted jobs and 12 distribution checks.
Fresh isolated installation and the [actual pinned SDK fixture](provenance/installed-reopen/reboot-budget/installed-sdk-validation-2026-11-01.json)
also passed independent review. Its scripted responses exercised a rejected
write, durable feedback and one correct 17-unit/4,350-cent report. The original
900-second allowance included startup time; the initial budget was committed
before generation and stayed unchanged through 33 history rows. This is SDK
and initial-budget evidence; physical IQ3_S/Windows reboot remains pending.
The first PR #34 hosted candidate exposed an older explicit-Continue harness
reader that compared the changed producer directly with its historical hash.
The [reader correction](provenance/installed-reopen/reboot-budget/harness-reader-correction.json)
reuses the existing exact source projection and preserves that historical hash.
All 52 harness checks and all 90 provenance checks passed after the correction;
runtime and core-test bytes are unchanged. Run the provenance discovery gate
locally before packaging future source changes. The original failed hosted
candidate remains failed; the corrected head passed its separate hosted gate.
The actual installed wheel predates that reader correction; all 74 wheel member
contents and all 63 runtime modules match the corrected package. This equivalence
does not equate the source archives or relabel the failed hosted attempt.
Explicit Continue preserves the old budget in its sealed predecessor and does
not copy that execution-specific allowance into its successor. Existing tasks
must not receive invented expiry metadata or renewed budgets.
M3's capture timing/video attribution, broader useful tools, computer reboot and
daily-use qualification remain open.

| Item | Dated state and verification boundary |
| --- | --- |
| Integrated main starting point | Commit `f362ed0ed8c0f9f6552bd71c9c3ba9e8a847aa3a`, including PRs #34–#39, has the exact reviewed `08053a0` tree. Verify current `main`; this is the 9 November anchor, not a claim that it will remain HEAD. |
| Released reference and active work | [v0.4.0a1](https://github.com/midhatn/adaptive-inference/releases/tag/v0.4.0a1) is published at tested source `57f673f8e934e275bc2bd51e85d434dc7025bc9a`; PR #28's merged tree matches it exactly. PR #29's measurement preparation merged after its exact-head checks. The first adaptive diagnostic and following control are closed; their scoped results and unmet comparison gates are recorded in the [evidence ledger](docs/evidence.md#first-adaptive-video-diagnostic). |
| Installed source and evidence | The latest automatic-recovery [physical receipt](provenance/automatic-tool-recovery/physical-foreground-recovery-2026-11-08.json) binds its actual installation. Earlier later-task M5 used `b35b631aca9ec37da9955903b87463201a6b3630`; initial-task M5 used `6ac601546daf32d96e38b6689a5818e4cc8dafa8`; M3 video used `7306a53085ddc31d53d2ba50e91975c80cfc0014`. All preserved IQ3_S and quality. A source merge does not update those installations. |
| Current work | Compiler/video handoffs, known-result reconciliation and automatic desktop worker recovery are integrated. The latest physical trial passed 49 closed-audit checks at the completed-tool/surviving-host boundary. Active compiler interruption now passes the scripted-provider installed SDK gate; the observer has a component correction. Their fresh physical gate and loss during an active tool or of the whole host remain open. PR #34's expired physical restart attempt does not qualify successful reboot continuation. All consumed trials stay closed. |
| Preserved M5 same-boot result | The installed same-boot application restart preserved one input read, the task/native session and original deadline; three calls total completed the correct 23-unit answer with one physical write. A third launch viewed the result without additional calls or changes to the eight canonical files. All three app parents joined normally; bounded observer shutdown errors remain retained. See the source-bound M5 record above. |
| Preserved M2 recovery result | Case17 passed both original audits: 99 primary recovery/handover checks plus the foreground/lineage supplement. Its correct inventory result survived safe expiry and one Continue; a separate welcome task completed before one normal Stop. Six calls produced two physical writes. Welcome has format-only acceptance. Full M2 is broader than that run. |
| Preserved limits and failures | Original quality, 900-second execution budgets, 2,700-second outer bound and task accounting remain unchanged. Cases14/15/16 keep their original failed outcomes. Case17 retains the rejected file-picker input and 30-second operating-target misses; neither repeated a task control nor violated the strict foreground gate. |
| Foreground evidence | Case17 retained 25 real document actions, 24 wholly preseal, maximum adjacent interval 54.680872 seconds and preseal tail 37.453106 seconds. The original supplement passed onset, continuous hold and saved-read lineage; the postseal action is excluded from coverage. This is not a desktop-performance or GPU-preemption measurement. |
| Next bounded work | Qualify active compiler interruption with actual IQ3_S and physical foreground activity, using the reviewed observer and existing journal/owner while preserving task budget and feedback. Loss during an active tool and whole-host loss remain separate. A future M5 attempt needs fresh identity, prompt postboot return and unchanged allowance. M3's bounded diagnostic remains video-surface attribution without inference. Follow PLAN.md before starting any fresh case. |
| Latest release validation | Corrected source `57f673f` passed all 14 original hosted jobs, final archive/runtime verification and merge-tree verification. All five uploaded assets and the tag were verified at publication. The 48-check watchdog and 21-check refusal corrections retain their own local scope; earlier failed runs remain failed. |
| M3 publication | [PR #29](https://github.com/midhatn/adaptive-inference/pull/29) merged at `f6c0da1` with the tested `3136e35` tree. Its original 14 head jobs and seven post-merge jobs passed, including portable archive checks. Earlier archive/fixture failures remain retained; these preparation checks do not requalify the installed runtime. |
| Diagnostic publication and test correction | [PR #30](https://github.com/midhatn/adaptive-inference/pull/30) merged at `c348398` with the tested `72ac717` tree after 14 head jobs and seven post-merge jobs passed. Its original `fd4d483` pair retains 13 passes and one Windows SQLite concurrency-fixture failure. The [bounded correction](docs/evidence.md#sqlite-concurrency-fixture-ownership) keeps test threads in a retained child and joins before cleanup; 18 focused checks passed. Runtime, models and physical records are unchanged. |
| Follow-up fixture correction | PR #32's original `81fd7a2` checks ended with 13 passes and one Windows cleanup failure. The [bounded correction](docs/evidence.md#continuation-fixture-verification-and-cleanup) joins retained Stop verification, exposes nested cleanup errors and explicitly closes two fixture SQLite connections. It passed 36 affected checks, 60 source-history checks and the complete 1,332-test local suite. Package/hosted checks belong to the corrected head; original failures and physical observations remain unchanged. |
| Accepted application-restart source | [Merged PR #31](https://github.com/midhatn/adaptive-inference/pull/31), corrected source `6ac601546daf32d96e38b6689a5818e4cc8dafa8`, adds New/Open saved task at startup. The initial selector refused a pending request preserved by ordinary safe Stop during undispatched admission wait. Its bounded correction passed 68 affected checks, independent review, the complete 1,344-test local suite and package verification of 1,217 source files/62 modules. All 14 original corrected-head hosted jobs and 12 distribution checks passed. The later installed same-boot IQ3_S application path passed; computer reboot remains separate. The earlier redirector-environment failure and predecessor validation remain retained. Same-boot reopening is not computer-reboot recovery. |
| Process state at diagnostic closure | The actual task parent and capture parents joined with exit 0. The observer joined with exit 1 after three post-shutdown connection errors; both page servers were intentionally interrupted after terminal saves, retaining shell exit 1. The terminal audit and independent review checked owned worker/GUI/native/transport cleanup. Selected owned processes/listeners were absent. Recheck live state before launching anything; this dated result is not a hardware reservation. |
| Publication boundary | The [case17 replay](provenance/task-handover/acceptance/README.md) includes a public result and fixed 33-input selection; actual and relocated replay produced identical output. The [fresh-run workflow](examples/validation/task_handover/README.md) preserves the harness, predicates and explicit local templates. New physical trials still need actual installation/deployment records and model assets; a public clone does not include private replay inputs or an automatic installer. No complete M2, reboot, gaming/media or speedup claim is made. |

The [delivery evidence ledger](docs/evidence.md#reference-delivery-checks)
preserves the earlier continuation, snapshot, authority-entry and whole-job
timeout outcomes with their separate corrections. They are historical results,
not pending experiments to repeat. The corrected alpha passed all 14 original
hosted jobs, its final archive matched 1,191 source files and 61 runtime modules,
and all five uploaded release files matched their checked sizes and SHA-256
digests before publication. The public tag points to the tested source. This
does not silently upgrade the separately recorded physical installation.

Local PLAN.md and docs/evidence.md describe the selected checkout. For unmerged
M2 work, verify the active PR's development revision before reading that revision's
**Current M2 gate**. Earlier entries saying
"next" are historical when a newer source-bound result supersedes them; verify
the current work item before choosing or repeating an action.

**Preserved delivery history:** corrected source `6be2629` passed its original 14
jobs and PR #25 merged at `e0b46e5`. Alpha `d5837f9` passed its original seven
push jobs; [release PR #28](https://github.com/midhatn/adaptive-inference/pull/28)
then exposed a selected CPU-child watchdog failure. The prospective correction
changes only that test child's emergency allowance and its source-view comment;
48 affected checks passed with retained child joins. Original outcomes, exact
exit/cleanup assertions and product settings stayed intact. That original
candidate remains failed; the final released successor has its own complete
hosted and package evidence above.

The next alpha head `70dc1cd` exposed a separate macOS listener-test assumption:
the deliberately refused unread TCP connection reset instead of returning empty
EOF. The [bounded correction](docs/evidence.md#refused-tcp-connection-fixture-on-macos)
accepts that specific reset only for the refusal, while retaining all ownership,
subsequent-request, timeout and cleanup assertions. Its 21 existing listener
tests passed locally with completed fixture cleanup, followed by the final
successor's 14 hosted jobs. The original `70dc1cd` result remains failed.

PR #26 merged at `46ecac6` after all 14 fresh jobs passed for its reviewed head
`aaabfd8`. Its five documentation/data/manifest files are integrated into this
candidate without changing runtime or tests. The [NPU qualification guide](docs/npu-qualification.md)
supports optional M9 research; it enables no backend and establishes no agent
speedup. Continue real foreground coexistence,
useful tool handoff and restart recovery.

Cases12 and13 also remain failed, for their recorded checker/observation issues.
The corrected UTF-8 receipt checker passed its 47 focused tests and was used by
case14; this does not requalify earlier cases. Existing successful source and
installation suites should not be replayed just to manufacture a fresh status.

Task authoring no longer requires manual JSON/hash editing; its focused source
tests do not transfer physical acceptance to a changed installed package. The
setup helper also leaves the runtime wheel unchanged. The next delivery is
ordinary use of the released reference and real desktop coexistence. Its launcher creates a
new run; application/reboot recovery must not be inferred from a reusable launcher.
The `0.4.0a1` reference passed fresh isolated wheel identity and installed
task preparation, including all 61 module hashes and unchanged task budgets.
The package version is the only runtime-source change from its immediate
development predecessor. Its combined source/archive and exact-head CI checks
passed before publication; retain the original physical installation identities.
The later gates remain: real desktop coexistence; agent-driven tool/media handoff;
installed startup, sleep/wake and actual reboot recovery; daily-use fault/soak qualification; then
broader native adapters and measured optimization. The autonomous media test
requires the latest supported participating software stack, the same specified
models, individual engine optimization and a co-optimized nonadaptive autonomous
baseline before comparison. Read the [pinned media test specification](https://github.com/midhatn/adaptive-inference/blob/4d2f5a767d58b4fadaab539438f9bfe9211d6615/docs/adaptive-hermes-media-autonomous-test.md)
before scheduling it; this small M2 run does not satisfy that test.

## First actions for a fresh contributor

The [second M3 sequence](docs/evidence.md#second-video-sequence) is closed;
do not replay its cases. Verify an ordinary foreground-switch round trip before
any new timed comparison, and continue the isolated application-restart candidate
described above. Neither step waives the open M3 gate.
Its local video page and separate adaptive parent/observer passed focused
component checks and independent review; see [preparation evidence](docs/evidence.md#video-coexistence-preparation).
The original single-task terminal projection passed six synthetic checks; its
corrected observation join then passed ten focused checks. These component
results do not establish foreground resource or task acceptance. The
[first real no-AI control](docs/evidence.md#first-no-ai-video-control) completed
but failed the fixed frame-drop target; independent display attribution remains
unknown. The [first adaptive diagnostic and following control](docs/evidence.md#first-adaptive-video-diagnostic)
are also closed: task correctness and owned cleanup passed, while capture timing,
original viewport matching and post-handback output timing did not. Preserve all
of those outcomes along with the second sequence's capture failure. Correct the
measurement sequence before a fresh comparison, with all thresholds and budgets
unchanged. Root remains the physical experiment
owner for this work item; another contributor must check ownership and fresh
machine state before starting a run. No runtime change is inferred from these
measurement failures alone.

1. Inspect local changes and branch/revision identities. Read current open work
   before claiming a task; do not overwrite another contributor's files or
   treat an old issue assignment as a live process handle.
2. Resolve the intended lane: stable main, the active M2 branch, or a separate
   target-specific adapter. Check the current PR head and base before using it.
   Follow linked evidence to the exact source that produced a claim.
3. Choose one bounded contribution that advances the next acceptance gate.
   Reuse relevant prior research, refresh primary sources for the new problem,
   and record the proposed acceptance before implementation.
4. Record its coordinator, file scope, resources and reviewer using the
   [collaboration workflow](docs/multi-agent-collaboration.md). Parallel research
   and read-only reviews are useful; physical test ownership remains exclusive.
5. Validate the changed contract, preserve failures, request independent review
   at the appropriate scope, then leave a complete handoff and update this file
   if the next decision changed.

## If you only have a public clone

Start with portable source, fixture, documentation or integration work you can
actually reproduce. Private raw model traces, local installations, the user's
model assets and machine-specific ownership records are intentionally not in
Git. Their hashes identify retained evidence but do not make it available to a
new contributor. Missing private inputs are an explicit limitation, not an
invitation to invent them, use a different model or claim the same hardware run.

If a later change requires a fresh physical M2 case, an operator on the authorized
qualification host must recover the local continuation packet, verify its exact
source and unused output paths, observe live resource availability and retain actual process
ownership. Without those inputs, continue independent portable work or prepare
the public reproduction package; do not improvise a replacement hardware result.
Preserve the entire goal while reporting which evidence is still unavailable.

## Keep this handoff useful

The integration owner updates this snapshot after an accepted result, a material
failure, a plan change, a publication or an ownership transfer. Record the date,
exact source/evidence, next action and any live-work boundary. Put detailed
measurements in the evidence ledger and research rationale beside the mechanism;
link them here. Keep historical outcomes intact and make stale state explicit.
The collaboration guide contains the reusable work-item and return templates.
