# The always-on agent vision

Adaptive Inference exists to make it practical to leave an AI agent running on a computer that its owner is actively using. The user should be able to launch the agent, give it an objective, and continue browsing, gaming, watching video or working without manually juggling model servers and resource settings.

The same controller should help the agent coordinate its own tools. A C++ compiler needs CPU and RAM; another language model may need memory currently held by the first; ComfyUI or a video model such as H3 may need most of the available GPU memory. The agent should be able to make room, run the tool, verify its result, and return to inference with its task intact.

This document defines the destination and acceptance criteria. It does not claim that every behavior below is already implemented.

## Two demands, one resource coordinator

**The user's activity has priority.** The controller needs to observe actual contention and foreground responsiveness, then reduce, defer or pause background work. It should recover gradually when the user's demand subsides instead of repeatedly competing for newly available capacity. A process name alone cannot establish whether the user is active or whether an application needs resources.

**The agent's workflow also changes demand.** Before a resource-intensive tool starts, the host should declare its requirements. The controller should coordinate the cooperating inference and tool owners, choose a supported way to release capacity, and confirm the release before allowing protected work. When a compiler or video job finishes, actual process completion and fresh observations should govern the return to inference.

Human demand and agent demand must be evaluated together. A tool grant must not make the agent ignore a game that starts afterward. Every participating engine needs an explicit capability contract for the adjustments it can safely perform. Unsupported operations must remain unavailable.

## What stays on

The lightweight agent/controller service remains available. Its task state retains the original objective, completed work, pending steps, tool results, and the evidence used to accept or reject a result. The large inference model may continue at reduced resource use, pause, park, or unload when necessary. Resume should be automatic when the state and capacity checks allow it.

A model unload does not itself preserve warm KV state. A backend may support a real snapshot; another may require rebuilding context from durable conversation and task state. Those are different capabilities with different costs. Neither path may silently change the model, reasoning allowance, output budget or task objective to appear successful. Changing a declared quality setting belongs to an explicit host/user policy.

The service also needs graceful recovery from a tool failure, unavailable model, canceled task or interrupted resource transition. It must not repeat a completed external action merely because inference resumed. Error correction should use the original objective and explicit outcome checks.

Closing the application or rebooting the computer must preserve the same continuity. Durable task state is separate from whether a window stays open or a model stays loaded. The implemented [task-survival foundation](task-survival.md) restores committed progress across process restarts and records interrupted operations for reconciliation. Wiring this into an installed agent's startup and tool execution remains an integration step; no physical reboot or power-cut qualification is claimed by its software tests.

The first bounded [automatic-handoff implementation](automatic-handoff.md) now
composes the portable queue, actual Windows foreground observations, verified
owner release/restoration and an installed-Hermes file-task recovery adapter.
The durable file-task adapter fills part of the integration step above; general
agent startup, arbitrary tools and operating-system reboot qualification remain.

## Example experience

1. Start Hermes with a model served by a supported inference engine (such as `ggml-org/llama.cpp` on Linux/Colab or the historical `Strata` reference on Windows) and give it a task. Adaptive Inference begins background work using the available capacity.
2. Start a game. The controller detects contention and reduces or pauses participating AI work. If necessary and supported, it parks or unloads the model while keeping the agent's task.
3. Return capacity to the agent. It resumes after fresh observations show sustained headroom.
4. The agent reaches a video-production step. It requests the needed resources, inference releases supported allocations, and the tool starts only after the cooperating owner confirms the transition and capacity is observed.
5. The video tool finishes. The agent checks the artifact, restores inference when it fits, and continues the original task. Foreground user activity remains a constraint throughout.

This sequence is a target scenario, not a report of a completed end-to-end test.

## Required capabilities and present evidence

| Capability | Present position | Required next proof |
| --- | --- | --- |
| Shared user/agent scheduling | Portable HTTP queue and timing feedback; checked Windows Hermes file task; headless Linux/Colab `ColabHost` with durable demand, `/v1` vs `/background/v1` strict priority, and authenticated loopback `/control/{status,new_task,pause,resume,cancel}` (`401` unauth, `200/201` Bearer) | Everyday Windows desktop UI/control operation and multi-hour interactive coexistence |
| Observe pressure and recover conservatively | Real Windows foreground identity/CPU/input-age observations (two bounded animation phases); Linux/Colab `LinuxActivityReader` (NVML + `/proc` + cgroup v2 PSI) verified with a 3-way A/B/C `libcuda.so.1` 512 MiB GPU + CPU 30 FPS benchmark (`1.09 s` park restoring `p95` from `24.48 ms` uncontrolled to `18.68 ms`, matching `18.88 ms` clean baseline) and stale-telemetry fail-closed (`activity_unavailable`) | Separate Windows browser, game, and video-playback qualification |
| Release inference resources | Exact-owner release and unchanged-quality restoration verified on Windows (`Strata` `controlled-11`) and across dual 16 GB CUDA Linux, Colab T4, and Colab L4 on default `ggml-org/llama.cpp b13171` (`88405c1af`, Tier-2 Router unload + PGID cleanup, fail-closed Tier-1 shrink, 3-cycle `SIGKILL` crash soak) | Native Windows `llama.cpp` adapter and multi-hour/full-day soak |
| Coordinate protected tools | Accepted Windows 90-frame NVENC handoff; live Linux/Colab `cpp17-stdout.v1` (including mid-tool foreground PGID interruption `[574398]` with durable feedback), `nvenc-testclip.v1` (T4), and `ComfyUI v0.47.4` `Turbo Q8_0` + 20-step 141f `MiniMax-H3` Ref2VA (L4, full INT8 & `+21.17 GiB` mixed GGUF CLIP RAM-relief) | Passing visual quality without frame-140 warping, independent human audio listening (`replaces_human_listening=false`), and live autonomous agent tool-calling media loops |
| Preserve and resume the agent task | Durable SQLite checkpoints; Windows same-boot close/reopen; live installed `NousResearch/hermes-agent v0.23.6` (`a6d60eda`) full `ColabHost` restart + zero-duplicate-effect `reconcile_colab_operation()` (`tool_exec_count=1`, WAL `history_len=1`), plus `v1.0.2` (`750c82d8`) WAL compatibility | Physical OS computer reboot, sleep/wake, power-cut recovery, and additional tool effect contracts |
| Support multiple engines and agents | Eight engine API profiles and ten client recipes; two native lifecycle adapters (`LlamaCppLinuxAdapter` default Linux/Colab + `StrataLinuxAdapter` legacy/Windows) and installed `Hermes` continuation adapter | Native resource/lifecycle adapters for Ollama, vLLM, SGLang, LM Studio, MLX-LM, and additional agent hosts |

The [Windows bounded result](../provenance/windows-handoff/controlled-11/README.md) and the [Linux/Colab `ggml-org/llama.cpp b13171` verification ledger](evidence.md#linuxcolab-ggml-orgllamacpp-b13171-verification--11-december-2026) both enforce explicit native ownership; an ordinary memory sample alone cannot authorize a resource transition. [Evidence](evidence.md), [integration scope](integrations.md) and the [development plan](../PLAN.md) distinguish verified native compositions from portable API support and still-open everyday operation.

## Acceptance: useful coexistence and completed work

Evaluate a supported composition against the same foreground workload without background AI, and with an uncontrolled background baseline where appropriate. Record exact hardware, engine/model revisions, quality settings, task, transition history and failures.

- **Foreground responsiveness:** measure relevant latency or frame-time/video-playback behavior against a declared acceptable budget. Report stalls and worst cases as well as averages.
- **Background progress:** show that the agent completes a meaningful artifact with an independent acceptance check, retaining its original objective through interruptions.
- **Resource handoff:** confirm actual release and acquisition for CPU/RAM and GPU/VRAM where the backend supports control. Requested settings, observed headroom, granted ownership and applied native allocations must be distinguished.
- **Recovery:** exercise tool failure, canceled pending work, missing/stale telemetry, model unload/reload, controller restart and resumed foreground activity. Preserve task state and avoid duplicate tool effects.
- **Quality and ownership:** retain declared generation settings and enforce one responsible owner for each transition. Do not report a tool as safe to start merely because an HTTP request or native process was asked to stop.
- **Long-running behavior:** complete a mixed-activity soak test with bounded queues, logs and state, then verify that owned processes and resources are released on shutdown.

Shared hardware cannot provide unlimited work with literally zero contention. The functional target is automatic, recoverable cooperation within measured responsiveness and resource budgets, with honest waiting when those budgets cannot be met. Performance tuning can follow once this complete loop works.

## Contribution direction

Headless Linux/Colab `ColabHost` + `ggml-org/llama.cpp b13171` now exercises durable demand, authenticated loopback controls, 3-way foreground responsiveness, mid-tool PGID interruption, stale-telemetry fail-closed gating, and installed `Hermes v0.23.6` restart reconciliation. The remaining milestones close physical OS reboot/power-cut qualification, everyday Windows desktop browser/game/video coexistence and multi-hour soak, native Windows `llama.cpp` support, passing visual/human-listened media quality, and additional engine/agent adapters.

[Research references](research.md), [REFERENCES.bib](../REFERENCES.bib) and [NOTICE](../NOTICE) preserve the sources behind the design and reused code. Attribution belongs with the mechanism that uses it.
