# Adaptive Inference

**Toward an always-on AI agent that adapts to you, your computer, and its own tools.**

[![CI](https://github.com/midhatn/adaptive-inference/actions/workflows/ci.yml/badge.svg)](https://github.com/midhatn/adaptive-inference/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0%20%2B%20MIT-blue)](LICENSE)

**Reference alpha: `0.4.0a1`.** Start the supported Windows/IQ3_S/Hermes
composition, choose a bounded file task, continue saved work and accept another
task in the same controller. Begin with the [ordinary workflow](docs/reference-workflow.md)
and [setup helper](examples/desktop/README.md). This is a prerelease toward the
always-on goal; application/reboot recovery and broad daily-use qualification
remain on the [roadmap](PLAN.md).

**Validated development update:** the ordinary launcher can now reopen a safely
stopped task on the same Windows boot, preserving its completed read, conversation
and original time limit. An installed IQ3_S trial completed the remaining work
with one output write, then opened the answer read-only without another model
call. See the [workflow and reproduction steps](docs/saved-task-reopening.md)
and [initial-task result](provenance/installed-reopen/application-restart-2026-11-01.json).
A separate installed trial now also qualifies a task created later through
**New task** in the running controller: the saved read survived shutdown,
two resumed model calls finished the correct 23-unit output, and reopening the
completed result repeated no work. See the [later-task result](provenance/installed-reopen/handover-tasks/installed-restart-2026-11-01.json).
This is a development-source increment beyond the released alpha above;
computer-reboot and broad daily-use qualification remain on the roadmap.

**Compiler development:** an installed IQ3_S/Hermes task has now yielded to a
real foreground action, released the model's native resources, built and tested
C++, restored inference and completed its original task. The program produced
exactly `23 units`. The [fresh physical result](provenance/compiler/physical-foreground-compiler-2026-11-02.json)
passed 44 primary checks and 34 independent review checks, including the timing
of foreground activity and normal owned cleanup. Its separate status observer
still failed during shutdown. The [earlier attempt](provenance/compiler/physical-compiler-evidence-2026-11-02.json)
retains its failed audit and missed foreground overlap. The separate
[SDK evidence](provenance/compiler/installed-sdk-evidence-2026-11-02.json)
qualifies compiler-error correction with scripted provider replies. Full
daily-use coexistence, real-model error correction and broad M4 remain open.
Try the [compiler task and setup example](examples/tasks/compiler-stdout/README.md)
and read the [compiler recipe and scope](docs/compiler-tool-recipe.md).

**Video-tool development:** a real IQ3_S/Hermes task now completes the same
foreground handoff with a GPU video tool. It yields to Explorer activity,
releases the model, encodes and checks a three-second clip, restores the model
and finishes using the saved tool result. The [fresh physical result](provenance/video-tool/physical-foreground-video-2026-11-02.json)
passed all 47 primary checks; the separate observer still failed during shutdown.
[Local validation](provenance/video-tool/local-validation-2026-11-02.json) passed
1,541 core tests, the remaining workflow checks, packaging and fresh installation.
The [agent task and setup](examples/tasks/video-testclip/README.md) explain reproduction.
The [first attempt](provenance/video-tool/physical-video-evidence-2026-11-02.json)
completed the video work but missed its planned foreground action. Both results
are retained. This silent calibration clip does not qualify H3 generation,
audio/video quality, sustained desktop performance or all M4 recovery cases.

**Colab T4 & L4 Linux development:** a standalone, headless Linux/Colab runtime
(`src/adaptive_inference/colab/`, `adaptive-inference colab ...`, and
[Colab runners](examples/colab/README.md)) adds `pidfd`/PGID ownership (with
managed tool-PGID exclusion and loopback-only `control_host`), Linux NVML
telemetry, `CLOCK_BOOTTIME` + `boot_id` durability with FUSE-safe atomic SQLite
snapshots, **`ggml-org/llama.cpp` (`b13171` / `88405c1af`, default
`backend_kind="llamacpp"`)** hybrid GPU/CPU/RAM/SSD offloading + CPU `mmproj`
vision + Router Mode/PGID Tier-2 park/restore for the locked `IQ3_S` baseline
(failing closed on unsupported Tier-1 elastic VRAM shrink), `Hermes v0.23.6`
persistence, and `ComfyUI v0.47.4` capacity/media validation. The `llama.cpp`
adapter passed hardware-partitioned `real_end_to_end` verification across a dual
16 GB CUDA Linux workstation (warm start, text & 2-image CPU `mmproj` vision,
`cpp17-stdout.v1` handoff, `/v1` vs `/background/v1` priority, and 3-cycle real
`SIGKILL` soak across 4 distinct owners with 0 MiB VRAM drift), live Google
Colab Tesla T4 (low-RAM `2.05 GiB` `-lm mmap -lzm on` + `LLAMA_MOE_CACHE_DIRECT_IO=1`,
3 distinct owners, external NVENC contention, `nvenc-testclip.v1` + `cpp17-stdout.v1`,
honest Q8 refusal), and live Google Colab NVIDIA L4 (all 8 phases: `IQ3_S` load,
Tier-2 park, `ComfyUI v0.47.4` `Turbo Q8_0` + 20-step 141-frame `MiniMax-H3 Ref2VA`,
one-shot zero-PSI `172.3 s` auto-restore, full-budget `max_tokens=10923` 2-image
CPU `mmproj` vision critique, MP4 validation, and `0`-PID shutdown). Legacy
`backend_kind="strata"` and historical hardware-partitioned live Colab T4 and L4
receipts (`Strata v0.2.28`/`v0.2.29` + `ComfyUI v0.47.0`/`v0.47.4`) plus
retained material limitations (official 8-bit `safetensors` for MiniMax-H3, L4
1.2 GiB min free RAM, frame-140 visual drift, and incomplete semantic audio
acceptance) remain preserved in the
[evidence ledger](docs/evidence.md#google-colab-t4-and-l4-verification--8-december-2026).

**Continuing this project with an AI or a team?** Start with
[AGENTS.md](AGENTS.md), the dated [continuation handoff](HANDOFF.md), and the
[multi-agent workflow](docs/multi-agent-collaboration.md). They preserve the goal,
current evidence, next work and coordination rules across tools and sessions.

## The goal: start your agent and leave it running

You should be able to start your AI agent and keep using your computer normally: browse the internet, play a game, watch a video, or do your own work. The agent should adapt to your activity, make progress when resources are available, and back off when you need them. You should not have to manage competing model servers or repeatedly stop and restart the agent yourself.

The same coordination should happen inside the agent's workflow. If it needs to compile C++, run another model, or generate a video with ComfyUI or H3, Adaptive Inference should make room for that work: reduce background activity, adjust supported caches, or park and unload an idle model to release CPU, RAM, GPU and VRAM resources. After the tool finishes and capacity is available, the agent should restore what it needs and continue toward the original task.

**Always on means continuity of the agent and its work.** Its largest model does not have to remain fully loaded at every moment. Tasks, progress and tool results should survive resource changes, while the user's foreground experience takes priority. Resource transitions should be automatic, observable and recoverable.

That continuity must also survive closing the application or restarting the computer. On returning, the agent should recover its original objective and saved progress, verify any interrupted action, and continue without losing completed work or blindly repeating a tool action. The [durable task foundation](docs/task-survival.md) and a bounded [installed-Hermes recovery adapter](examples/validation/windows_handoff/hermes/README.md) implement process continuation. Operating-system startup and physical reboot qualification remain part of the goal.

This is the long-term goal across engines such as llama.cpp and Strata, and agents such as Hermes and OpenClaw. Shared hardware has limits; the project aims to minimize interference through measured adaptation, rather than promise unlimited simultaneous work. See the [always-on vision and acceptance criteria](docs/always-on-controller.md).

**Accepted reference workflow:** one complete Windows workflow passes independent acceptance using the existing IQ3_S model, an explicitly owned Strata backend and installed Hermes. It detects real foreground interaction, releases and restores its backend, makes room for a checked GPU video encode, and finishes the agent's saved task after a worker restart. The [source-bound result](provenance/windows-handoff/controlled-11/README.md) includes the complete shutdown checks and retained unsuccessful attempts. This is a bounded qualification; persistent everyday operation, games and video playback, and computer-restart recovery are later milestones. The [automatic handoff controller](docs/automatic-handoff.md), [resource waiting](docs/resource-waiting.md) and [durable demand](docs/durable-demand.md) build on the existing request queue, execution-time feedback and independently checked task results. Model weights and quality settings remain unchanged.

The [task-control component](docs/task-controls.md) saves Pause, Resume and Cancel requests, and a cooperating task owner acknowledges them at a safe checkpoint. It retains pending requests across owner replacement. The [installed Windows profile](docs/installed-desktop.md) connects these controls to the existing host, retained GUI and bounded Hermes report worker. It starts paused and uses explicit local interpreter, SDK and native-owner configuration. Its IQ3_S orders-report workflow has passed separate installed qualification. The [retained-command interface](docs/desktop-control-intent.md) retains one eligible user command during a background status check; its [source-bound successor result](provenance/desktop-control-intent/acceptance/README.md) includes actual GUI controls, task completion, worker replacement and normal shutdown.

The [paused-budget expiry result](provenance/paused-budget-expiry/acceptance/README.md) adds one verified behavior: a safely paused task can reach its original time limit while preserving its report and conversation. In the installed IQ3_S trial, the model was parked, the task remained pending, and the same window displayed that saved work was preserved before one Stop produced normal shutdown. The later [Continue saved task result](provenance/explicit-continuation/acceptance/README.md) verifies one explicit continuation in the same window: two requests before expiry, one afterward, the original report written once, task acceptance and normal shutdown after one Continue and one Stop. The independent terminal audit passed 70 checks. The [feature guide](docs/explicit-continuation.md) explains the separate execution budgets and cumulative task allowance. Broader foreground use and reboot recovery remain development work.

The [desktop control library](docs/desktop-control-core.md) provides the shared
authenticated transport, serialized listener, mailbox adapter and window-intent
and progress contracts for that integration. Importing the library starts no
GUI, agent or engine. The explicit `desktop` command composes those lifecycles
using the [installed profile](docs/installed-desktop.md).

**Accepted continuity result:** the installed IQ3_S service completed a task
after real foreground activity, safe resource-wait expiry and explicit
continuation, then accepted and completed a separate task without restarting
the controller. One normal Stop released its owned resources. The original
99-check handover audit and separate foreground audit both passed in
[case17](docs/evidence.md#case17-complete-foreground-continuation-and-two-task-handover).
The inventory result was independently checked; the welcome task had format-only
validation. The [accepted result and replay](provenance/task-handover/acceptance/README.md)
and [fresh qualification workflow](examples/validation/task_handover/README.md)
are preserved in this repository. The fresh workflow still requires actual
installation records and external model assets. The
[supported setup helper](examples/desktop/README.md) now creates the deployment
profile and Start launcher from installed components. Its separate
[startup/Stop check](docs/evidence.md#supported-desktop-setup-helper) now passes
on the retained installation without loading the model. The
[task contracts](docs/task-spec.md), [roadmap](PLAN.md) and
[handoff](HANDOFF.md) explain the supported scope and remaining work.

For the ordinary controls and one-time prerequisites, start with
[Use the Windows reference workflow](docs/reference-workflow.md).

This repository is the **canonical source of truth** for the implementation, contracts, documentation, tests and evidence. The portable package works independently of Strata or Hermes. Optional native integrations preserve pinned source baselines, patches and licenses locally; reproducing their source does not depend on an old PR or upstream repository remaining available. See the [source preservation contract](docs/source-of-truth.md).

Upstream PRs are delivery and discussion records. New shared development happens here, then focused adapters and fixes can be offered to engine and agent projects.

The [integration delivery plan](docs/upstream-delivery.md) tracks all eight engine
and ten agent targets, the concrete integration for each, its test evidence and
any upstream requirement still outstanding. The optional [Hermes plugin](plugins/hermes/README.md)
and [OpenClaw configuration composer](examples/agents/openclaw-config.md) use public
host interfaces to classify background work while preserving model settings.

The standalone [releases](https://github.com/midhatn/adaptive-inference/releases)
provide the complete source archive, installable runtime, checksums and validation
receipts. The `0.4.0a1` reference alpha adds the supported desktop workflow and
task/setup helpers to the generalized integration foundation released in 0.3.0.
Use the archive and wheel from the same identified release. Packaging checks,
task-authoring checks and the original installed model/desktop results retain
their separate evidence scopes. Integrations follow the shared
[agent/engine contract](docs/integration-contract.md).

## Start in five minutes

Python 3.11 or later; no GPU or model is required for the reproducible demo.

```bash
git clone https://github.com/midhatn/adaptive-inference.git
cd adaptive-inference
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell instead: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
adaptive-inference demo
```

The demo uses an explicitly simulated model server over real HTTP. It checks queue ordering, learned timing feedback and correction after a failed acceptance check. It is a reproducible software check, not an LLM benchmark.

To use an already running model server:

```bash
adaptive-inference doctor --config examples/engines/llamacpp.json
adaptive-inference serve --config examples/engines/llamacpp.json
```

Point a compatible client at `http://127.0.0.1:18100/v1`. For background agent work, use `http://127.0.0.1:18100/background/v1`. Both routes share the same queue and backend. Use a model name actually returned by that backend's `/v1/models`; examples deliberately do not select or download a model for you.

See [reproduction instructions](docs/reproducing.md), [engine and agent setup](docs/integrations.md), and the [development plan](PLAN.md). For a complete preserved copy, use a Git clone or the full source distribution; the runtime wheel contains the installable portable package.

To verify the preserved references and reconstruct both optional integrations without network access:

```text
python third_party/reference-sources/verify.py
python provenance/offline_acceptance.py --output ../adaptive-source-proof-01
```

The second command requires Git and a new output directory. It restores and verifies source only. The original bundled baselines occupy about 146 MB. Current development also includes a 48 MB source delta for the exact newer Hermes SDK used by the plugin and real task; its [separate offline restoration command](integrations/hermes/current-source/README.md) reconstructs all 20,897 tracked files. Model weights and compiler/Python prerequisites remain separate. See the [native source guide](docs/legacy-reproduction.md) for individual integration commands and build instructions.

## What works

For a new bounded file task, [prepare-task](docs/task-spec.md#prepare-your-own-task)
takes an objective and explicitly selected files, copies the inputs and creates
the task configuration automatically. The existing desktop and **New task**
controls consume it. This authoring command does not start inference; the
[ordinary reference guide](docs/reference-workflow.md) explains setup and use.
The [desktop setup helper](examples/desktop/README.md) calculates deployment
hashes and provides a reusable launcher with a task picker and fresh run folder.

| Capability | Implementation |
| --- | --- |
| User/background scheduling | Bounded pending queue; stable arrival-offset ordering; one active upstream HTTP request |
| Online timing feedback | Context-separated Peak EWMA plus empirical p90, three-sample minimum, expiry and failure invalidation |
| OpenAI-compatible serving | Chat, text completion and embeddings where the selected backend advertises them; model listing; SSE forwarding |
| Conservative admission | Optional observed RAM/Windows-commit floor and sustained-recovery policy, bounded queue/response/time limits |
| Explicit context planning | Preserve the host's output ceiling; report whether prompt compaction is needed and give an exact target under the selected margin policy |
| Outcome-based correction | `run_with_feedback`: retain the original prompt, use caller-provided acceptance feedback, stop on success or attempt limit |
| Durable task continuation | SQLite checkpoints, one cooperating local owner, saved output/feedback and explicit reconciliation of interrupted actions; reproducible process-restart demo |
| Foreground and tool handoff | Optional Windows host with observed activity, acknowledged native release, fresh capacity checks and same-quality restoration; one complete IQ3_S workflow accepted |
| Installed-agent continuation | Pinned Hermes public middleware and native history; resource waiting outside generation and one verified worker restart without repeating the completed report write |
| Durable demand | Trusted demand survives worker replacement; the bounded installed composition includes verified safe paused expiry and one explicit same-window continuation without resetting the task allowance |
| Linux/Colab `llama.cpp` runtime | Headless `ColabHost` with `LlamaCppLinuxAdapter` (default `backend_kind="llamacpp"`, `ggml-org/llama.cpp` `b13171`), hybrid GPU/CPU/RAM/SSD `IQ3_S` + CPU `mmproj`, Router Mode + PGID Tier-2 park/restore, `pidfd`/NVML telemetry, `CLOCK_BOOTTIME` + atomic SQLite snapshots, and Linux C++/NVENC/ComfyUI recipes; legacy `backend_kind="strata"` preserved |
| Historical Windows/legacy native integration | Pinned Strata memory/parking/lease patches and Hermes intent-tagging patches, with reconstruction verification |

Engine profiles cover **llama.cpp, Strata, vLLM, SGLang, Ollama, LM Studio, MLX-LM and TGI**. Client recipes cover **Hermes, OpenClaw, Aider, OpenHands, Continue, Cline, Roo Code, LangGraph, AutoGen and CrewAI**. The [compatibility matrix](docs/integrations.md) distinguishes protocol contracts, documented configuration and actual application/native evidence. A profile is not a native GPU-memory plugin.

## Architecture

```mermaid
flowchart LR
    U[User applications] --> G[Adaptive gateway]
    A[Agent applications] --> G
    G --> Q[Bounded queue and admission]
    Q --> B[Backend adapter]
    B --> E[Existing model server]
    E --> L[Completed timing observations]
    L --> Q
    E --> V[Application acceptance check]
    V -->|Correction feedback| A
```

The gateway never retries a generation on its own. Queued disconnected clients are removed; active disconnected requests are drained before another request is dispatched. If upstream completion becomes uncertain, the gateway stops dispatching and reports the state. It does not assume that closing an HTTP connection freed GPU memory.

Generic profiles do not resize a backend's cache, move KV state or preempt native generation. These require explicit backend capabilities and native verification. On Linux and Colab, `LlamaCppLinuxAdapter` provides verified Router Mode + POSIX PGID Tier-2 park/restore and hybrid GPU/CPU/RAM/SSD placement for `ggml-org/llama.cpp` (failing closed on unsupported Tier-1 elastic VRAM shrink); Strata's historical Windows/legacy elastic VRAM and parking controls remain preserved in its integration, with separate evidence. See [architecture](docs/architecture.md) and [evidence](docs/evidence.md).

## Evidence and lineage

The latest Linux/Colab backend verification (`evidence_tier="real_end_to_end"`, PRs #46–#50, `main` `fb00583`) exercised **`ggml-org/llama.cpp` `b13171` (`88405c1af`, CUDA 12.8 prebuilt)** through `ColabHost` and `LlamaCppLinuxAdapter` using the unchanged locked `IQ3_S` + CPU `mmproj` baseline (`65,536` context, `q8_0` KV, `max_tokens=10923`, `reasoning_effort="high"`, `reasoning-budget=8192` in INI) across three hardware tiers:
- **Dual 16 GB CUDA Linux workstation:** `3.97 s` warm start, fail-closed Tier-1 shrink refusal, HTTP `200` text (`8.18 s`, `~18.3 tok/s`) & 2-image CPU `mmproj` vision (`5.86 s`, `~20.7 tok/s`), `cpp17-stdout.v1` Tier-2 park/build/distinct-owner restore (`4.00 s`), live `/v1` vs `/background/v1` priority ordering, and a **3-cycle real `SIGKILL` fault-injected soak** across 4 distinct verified owners with `0 MiB` VRAM drift, atomic `TaskStore` snapshot restore, and `0`-PID shutdown.
- **Live Google Colab Tesla T4 (`15 GiB` VRAM / `11.53 GiB` free RAM):** `-lm mmap -lzm on` + `LLAMA_MOE_CACHE_DIRECT_IO=1` cold load (`348.61 s`, `2.05 GiB` RAM used), HTTP `200` `finish_reason="stop"` (`0.529 tok/s`), external `h264_nvenc` + CPU contention → Tier-2 park → auto-resume across 3 distinct owners, honest Q8 MiniMax-H3 refusal, `nvenc-testclip.v1` (`h264_nvenc` `1280×720` `90` frames) + `cpp17-stdout.v1` verified under `ColabHost`, and `14,912.7 MiB` free VRAM clean close.
- **Live Google Colab NVIDIA L4 (`22.6 GiB` VRAM / `51.23 GiB` free RAM):** All 8 phases passed (`2,614.93 s`, exit 0) using PR #50's auto direct-IO lazy mmap (`-lm mmap -lzm on`, `LLAMA_MOE_CACHE_DIRECT_IO=1`, `--moe-cache-mib 12288`): `167.56 s` `IQ3_S` + CPU `mmproj` load (`49.61 GiB` free RAM) → `5.03 s` Tier-2 park (`22,563 MiB` free VRAM) → `ComfyUI v0.47.4` `Turbo Q8_0` `1024×576` (`68.39 s`) → 20-step `MiniMax-H3 Ref2VA` 141-frame (`1,113.71 s`, min `1.169 GiB` RAM) → **one-shot zero-PSI auto-restore (`172.26 s`, distinct owner)** → full-budget (`max_tokens=10923`) 2-image CPU `mmproj` vision critique HTTP `200` (`434.05 s`, `2,261` completion tokens) → MP4 + technical audio validation (`960×544`, `141` frames, `24 fps`, `5.875 s`, `-19.19 dBFS` RMS, `0.0417 s` A/V onset delta; semantic audio honestly left `incomplete`) → clean `0`-PID shutdown. Earlier retained incomplete T4/L4 runs and root-cause analyses are documented in [evidence](docs/evidence.md).

The latest [complete handoff qualification](provenance/windows-handoff/controlled-11/README.md) used **IQ3_S through the Windows Strata/Hermes composition**, retaining context 65,536, output allowance 10,923 and high/8,192 reasoning settings. Both independently checked arithmetic tasks succeeded on their first attempts. Two 45-second foreground animation windows met the declared 25-ms p95 paint-interval budget, a GPU encode produced 90 checked frames, and Hermes resumed its original task after a safe worker restart with one report write. These are measured paint-submission intervals, not physical input latency. Earlier baseline runs use different runtime/native revisions, so this result makes no comparative performance-improvement claim.

An earlier [IQ3_S parent/child file task](provenance/hermes-iq3-s/README.md) separately completed six model requests and five native file operations through the released gateway and optional routing plugin. The host-created child independently checked the parent report. Its exact source, cleanup and reproduction limits remain preserved; it is a distinct composition from the handoff qualification.

Version 0.3.0 added general client routing and protected identity settings, with **110 core tests, 17 source-preservation checks and 12 task-boundary checks** at that revision. An earlier handoff revision recorded **174 core, 64 native-owner/host, 20 harness, 11 foreground, 17 preservation and 12 task-boundary tests** locally, plus the historical evidence-filter suites. These are historical counts, not an aggregate for the current revision. Installed SDK fixtures, native host-schema checks and subsequent validation are recorded separately in the [integration evidence](docs/evidence.md#generalized-client-and-host-integrations). These software tests run no inference model; the source-bound IQ3_S receipts supply the distinct hardware evidence.

The v0.2.0 durable-task foundation passed **95 software tests** across Windows, Linux and macOS on Python 3.11 and 3.12. Its runnable demonstration kills and restarts real worker processes, retains the original task and corrective feedback, and refuses automatic replay of an uncertain external action. These use deterministic generation/tool fixtures; installed-agent boot recovery remains future integration work.

The earlier portable-gateway release also passed a fresh wheel installation and eight real Strata model requests. Both request classes engaged learned timing feedback, all eight integer answers matched exactly, and the separately operated backend shut down cleanly. This is functional evidence for that exact composition, not a speed claim or qualification of every listed application.

The [evidence ledger](docs/evidence.md) links exact CI and model receipts, retains the failed idle-reload attempt, and separates predecessor results from the new gateway. The [upstream PR index](docs/upstream-prs.md) records earlier work, including closed and superseded PRs.

## Research and contributions

Research references and reuse decisions live in [docs/research.md](docs/research.md) and [REFERENCES.bib](REFERENCES.bib). [NOTICE](NOTICE) and `third_party/` preserve source attribution and licenses. [CITATION.cff](CITATION.cff) describes how to cite this project.

The [Papers with Code assessment](docs/paperswithcode-assessment.md) records
implementation audits and their practical fit: an optional offline timing-drift
experiment, deferred native prefill interruption, and explicit limits on what
catalog links or external benchmarks establish.

See [portable policy setup](docs/portable-policies.md) for the optional memory gate and context-budget command, and [task survival](docs/task-survival.md) for durable continuation. Citations remain beside each reused mechanism, with licensed source references preserved locally. The [changelog](CHANGELOG.md) distinguishes release contents and acceptance boundaries.

Contributions should start here, pass the common contract tests, and then be offered upstream as narrowly scoped adapters or fixes. See [CONTRIBUTING.md](CONTRIBUTING.md). The goal is useful task completion with feedback and recoverable mistakes; optimizations follow measured need.
