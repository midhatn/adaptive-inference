# Research, reuse and attribution

Adaptive Inference combines a portable HTTP gateway, bounded pending-request scheduling and a small online execution-cost model. Research informs these choices; citing a system does not mean that its implementation or published performance has been reproduced here. Optional source overlays preserve the earlier Strata/Hermes integration. Its accepted Windows-owner/model results are historical evidence for that predecessor, whose owner is not shipped in these overlays. The gateway's own checks are recorded separately in the [evidence ledger](evidence.md). Comparative performance and richer task-level adaptation remain separate work.

Links and project identities below were checked against their primary repositories, official documentation or paper pages on 24 October 2026. Pinned revisions denote the source actually inspected. The machine-readable bibliography is [REFERENCES.bib](../REFERENCES.bib); component PRs and historical feedback are indexed in [upstream-prs.md](upstream-prs.md). The [preserved source index](../third_party/reference-sources/README.md) contains exact licensed originals for the mechanisms actually used here, with offline hash verification. The implementation and design explanations in this checkout remain usable when an external link is unavailable.

The [cache-state assessment](cache-state-research.md), added 25 October 2026,
evaluates Gandalf and cross-model KV transfer against the actual reference
stack. It adopts a same-model cache qualification path and write measurements,
keeps approximate cross-model transfer unenabled, and records existing native
and LMCache mechanisms to reuse. This is design integration, not a new runtime
benchmark or a reproduced paper result.

The 26 October [AKV assessment](cache-state-research.md#akv-agent-directed-cache-operations)
adds agent-directed cache relief as a later capability-gated option. It records
the inspected implementation, current hybrid-model compatibility gap and the
need to preserve cache-operation history. No AKV runtime integration is enabled.

The same day's [Papers with Code assessment](paperswithcode-assessment.md)
uses the supplied catalog to find implementations, then checks their primary
sources. It selects River's existing Page-Hinkley API for an isolated offline
timing-drift comparison, defers FlowPrefill behind native compatibility gates,
and records one mismatched catalog implementation link that was rejected.
These decisions preserve the current controller and model baseline.

The [precision assessment](precision-research.md), added 26 October 2026,
identifies the mixed precision already present in the retained IQ3_S engine
and an existing optional FP16 expert-prompt path to evaluate after the current
continuation milestone. It separates the user-reported GPU environment change
and dense matrix measurements from unmeasured application performance.

## Durable contributor and AI collaboration

On 30 October 2026, the [collaboration workflow](multi-agent-collaboration.md)
adopted the [AGENTS.md entry-point convention](https://agents.md/),
[Git worktree isolation](https://git-scm.com/docs/git-worktree) for source edits,
and [existing GitHub issue/PR assignment](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/assigning-issues-and-pull-requests-to-other-github-users)
for human ownership. [Long-running agent harness research](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)
informs bounded incremental tasks, explicit acceptance and durable handoffs.
These are documented coordination practices; no upstream code or new orchestration
runtime was copied. The guide explains them locally and includes reusable task
and return records, so an external link is not required to follow the workflow.
Separate source trees do not reserve shared hardware. Instructions are context,
not enforcement or a promise of automatic loading by every AI client. Sources
and the exact scope of reuse are recorded in REFERENCES.bib.

The [heterogeneous-inference qualification guide](npu-qualification.md), added
28 October 2026, uses public Gufo and Phoenix counterevidence to define
arithmetic, real-model and complete-task gates for future accelerator work.
It records exact source and license boundaries and a pending shared-expert
memory hypothesis. Its 30 October update preserves the measured 26.44–27.03
teacher-forced continuation steps/s from a standalone BF16 LFM2.5-230M Phoenix
drafter, with a sanitized timing record and explicit quality/acceptance limits.
This is not DeepSeek accepted-token throughput. The guide enables no NPU path
or backend resource control.

## Direct implementation lineage

| Source | Use here | Attribution and boundary |
| --- | --- | --- |
| [Strata](https://github.com/Niko1221/Strata), including [medking82's live-cache work #726](https://github.com/Niko1221/Strata/pull/726) | Native inference, memory acknowledgements, memory policy, FIFO/lifecycle and optional resource leases underlie the predecessor. Selected native/runtime changes are preserved as optional source overlays; the generic gateway does not acquire those controls by forwarding HTTP. | Strata and its contributors retain authorship and licenses. The downstream scheduling and historical standalone-controller composition is distinct from the upstream PR head. [#1093](https://github.com/Niko1221/Strata/pull/1093) informed honest unloaded/busy reporting. |
| [Twitter Finagle Peak EWMA](https://github.com/twitter/finagle/blob/9cc08d15216497bb03a1cafda96b7266cfbbcff1/finagle-core/src/main/scala/com/twitter/finagle/loadbalancer/PeakEwma.scala) | The spike-sensitive update equation is adapted into the execution-cost model: a new peak takes effect immediately, while lower observations recover gradually. | Copyright 2017 Twitter Inc.; Apache-2.0. Preserve the distributed Finagle NOTICE and LICENSE with any copy of the derived module. Pin: `9cc08d15216497bb03a1cafda96b7266cfbbcff1`; source blob `2179c6b1db996984020ca4347f292e5aecb1e372`. |
| [NVIDIA Dynamo queue source](https://github.com/ai-dynamo/dynamo/blob/868de572ad9e10e2effb16bb0cff57f3973ca1e8/lib/kv-router/src/scheduling/policy_queue.rs) | Informed independently implemented arrival-time offsets, a stable tie-break, and a rank frozen at enqueue. | Inspected Apache-2.0 source at `868de572ad9e10e2effb16bb0cff57f3973ca1e8`, blob `93ab24f7ca13a9667f9a332b98ade59e9d9f8e32`. This is not a port of Dynamo's router, DRR policy or backend preemption. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | Optional host-origin request tagging and bounded parent/child integration use Hermes' existing provider and delegation paths. | Hermes and its contributors retain authorship and licenses. Public metadata allows background self-demotion; it does not authorize arbitrary priority escalation or tool access. |
| [medking82's Strata #726](https://github.com/Niko1221/Strata/pull/726) | Fresh, advancing observation and recovery rules adapted into the portable optional headroom gate. | MIT; `15a59d4785f492b4df3fb78862373a5383696450`. The new gate controls admission only; it does not port native cache resizing or process-name detection. |
| [medking82's Strata #3684](https://github.com/Niko1221/Strata/pull/3684) | Small-context safety margin adapted into an explicit context planner. | MIT; `f273ef65e8f4548125f3e72833cd61019b82080f`. Our feasibility/compaction decisions preserve the caller's output ceiling instead of importing the original clamp. |
| [medking82's Strata #1136](https://github.com/Niko1221/Strata/pull/1136) | Per-operation SQLite transactions and optimistic revision checks adapted into durable task checkpoints. | MIT; `64d119cd602ddc439c311dedf61fda460f2785ef`, `serve/chat_archive.py`. OS runner ownership, operation receipts and feedback continuation are new; saved conversation history alone is not execution recovery. |

The already-merged [learned-profile fix by medking82](https://github.com/midhatn/Strata/pull/1) is retained in the pinned Strata overlay. [Policy setup](portable-policies.md) explains the new opt-in behavior. Exact source pins and tests distinguish adapted mechanisms from code retained only in that overlay.

The Finagle adaptation adds bounded context groups, empirical p90, three-observation minimum, expiry, failure invalidation and cold fallback. Predictions are read without decaying long-running work toward zero merely because it is idle. Endpoint selection, network retries and Finagle's pending-request multiplier were not copied. RNG seed is excluded only from the copied latency-population identity; actual sampling and replay retain their exact seeds.

The pending queue freezes a bounded class/cost offset at arrival. Unknown cost receives the conservative maximum offset, so cold work does not receive a free short-job bonus. Ownership and feasibility remain authoritative. Reordering waiting work does not preempt an active generation.

## Primary research considered

| Reference | Useful idea | Decision and scope |
| --- | --- | --- |
| [MARS: Efficient, Adaptive Co-Scheduling for Heterogeneous Agentic Systems](https://arxiv.org/abs/2604.26963v2) | Joint GPU/KV and CPU/tool observations; separate admission and execution; hysteresis. | Architectural reference for inference/tool loops. The [preview](https://github.com/Afterglow231/MARS_preview/tree/7e649f33f40ceb5d977ea4b7c07538effdad88d7) uses modified vLLM and targets datacenter GPUs. It is not this Windows implementation. |
| [JITServe: SLO-aware LLM Serving with Imprecise Request Information](https://www.usenix.org/conference/nsdi26/presentation/zhang-wei), [paper v2](https://arxiv.org/html/2504.20068v2) | Streaming user latency, complete-response deadlines and compound-task goals differ; uncertain cost should be treated conservatively. | Preserve request/quality context before learning. Our peak/p90 heuristic is not JITServe's quantile-forest predictor or GMAX algorithm. Inspected [artifact pin](https://github.com/UIUC-MLSys/JITServe/tree/84584a119b892cf90c65e2b3f5bac67250d39d27); its trained assets and transport were not imported. |
| [Agentix](https://www.usenix.org/conference/nsdi26/presentation/luo) | Programs and attained service across multiple calls are better units than isolated requests. | Motivates later task-level state. Normal/background tags alone do not implement program scheduling. |
| [FastServe](https://www.usenix.org/conference/nsdi26/presentation/wu-bingyang), [implementation](https://github.com/LLMServe/FastServe) | Iteration-level preemption, feedback queues and proactive KV movement. | Requires native resumability and memory ownership. No FastServe code or token-preemption claim. |
| [PolicyCache](https://www.usenix.org/conference/nsdi26/presentation/tian), [paper](https://www.usenix.org/system/files/nsdi26-tian.pdf) | Local online learning and switching can reduce dependence on cross-environment generalization. | Supports expiring context-local observations. Its congestion-control tree and exploration policy are not copied. |
| [Deep Reinforcement Learning for HPC Job Scheduling: A Statistical Evaluation](https://arxiv.org/abs/2610.21008) | Compare learned policies with feasible masked-random controls and repeated seeds, not just weak heuristics. | Evaluation guidance; no DRL scheduler enabled. |
| [ATSInfer](https://arxiv.org/abs/2607.10183v2) | Measured tensor-granularity hybrid CPU/GPU placement and load-aware transfer. | Earlier routing research context. No claim that this pending-request scheduler implements its tensor allocator. |
| [ConServe](https://arxiv.org/abs/2410.01228v2) | Online/offline co-serving with fine-grained yielding and incremental KV management. | Background/foreground distinction is relevant; its preemption and KV mechanisms are not imported. |
| [Agentic CPU-GPU Scheduling for Heterogeneous AI Workloads](https://arxiv.org/abs/2607.22242) | A runtime monitor can expose measured contention and feasible device choices to a slower adviser. | Research lead for later advisory selection. The model must never grant ownership or override capacity. |

These papers' hardware, workloads, objective functions and reported speedups differ from this project's. Their results are not our benchmark results.

## Existing systems considered before adding mechanisms

- [Dynamo priority scheduling](https://docs.nvidia.com/dynamo/agents/priority-scheduling) separates router and backend priority. [Versioned DRR documentation](https://docs.dynamo.nvidia.com/dynamo/v1.3.0/components/router/deficit-round-robin-queue-scheduling) provides a future weighted-service comparison; the [development admission architecture](https://docs.dynamo.nvidia.com/dynamo/dev/knowledge-base/concepts/fault-tolerance/admission-control-architecture) separates capacity, queueing and routing. DRR is not silently substituted for the tested bounded-offset policy.
- [Envoy adaptive concurrency](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter) and [Netflix concurrency-limits](https://github.com/Netflix/concurrency-limits) inform fast backoff and slower recovery. Native single-owner capacity is still a hard constraint; network retry semantics are inappropriate for effects such as tool execution.
- [StarPU](https://starpu.gitlabpages.inria.fr/features.html) demonstrates measured heterogeneous task costs. [Apache TVM MetaSchedule](https://tvm.apache.org/docs/deep_dive/tensor_ir/tutorials/meta_schedule.html) separates bounded tuning search from reuse of measured records. Neither runtime is installed by this project.
- [MABWiser](https://github.com/fidelity/mabwiser), with its [LinUCB/LinTS API](https://fidelity.github.io/mabwiser/api.html), was considered for shadow/offline selection. It is not a dependency or enabled policy. Any future exploration must be restricted to already feasible, quality-preserving actions.

## Research-first response to startup failure

A fresh Windows qualification on 24 October 2026 failed before generation with
an access-denied error during native-owner startup. A later cleanup error hid
the operation that originally failed. A bounded diagnostic using the unchanged
process tracker and 15 short-lived helper processes did not reproduce it. This
is a diagnostic gap, not evidence that permissions should be relaxed or that
the failed process can be assumed to have exited.

The next correction uses established API and runtime behavior rather than a
new process-management mechanism. Microsoft's [GetLastError contract](https://learn.microsoft.com/en-us/windows/win32/api/errhandlingapi/nf-errhandlingapi-getlasterror)
requires capturing the error immediately. Python's [exception notes](https://docs.python.org/3.11/library/exceptions.html#BaseException.add_note)
allow operation and process context to accompany the original traceback.
Microsoft's [process-handle contract](https://learn.microsoft.com/en-us/windows/win32/procthread/process-handles-and-identifiers)
and Python's [Popen lifecycle](https://docs.python.org/3.11/library/subprocess.html#subprocess.Popen.poll)
support retaining the launched process object rather than rediscovering an
owner by PID alone. These are API/design references; no external implementation
is copied by the diagnostic change.

The process tracker also adapts psutil's [specific missing-process classification](https://github.com/giampaolo/psutil/blob/a1e3067965a075c40b79971cfda51501e80da685/psutil/arch/windows/proc_utils.c#L84-L108):
only an `OpenProcess` invalid-parameter error is a missing-PID candidate. The
local implementation additionally requires independent absence. Access denial
and failures of metadata or job-membership checks remain errors. The exact
BSD-3-Clause source and license are retained in the [source archive](../third_party/reference-sources/README.md).

The implementation must retain primary and cleanup errors separately, keep
unknown cleanup unsuccessful, and bind a failed launch to the attempt identity
created before readiness. Neither access denial nor an empty listener is a
normal release receipt. The diagnostic successor subsequently identified
`QueryFullProcessImageNameW` as the denied operation, after opening the handle
and reading creation time.

A bounded owned-child experiment then reproduced the exact error-5 window:
image metadata was unavailable while the retained process handle was still
nonsignaled, followed about 1.3-1.6 milliseconds later by error 31 and a signaled
handle. Microsoft's [process termination contract](https://learn.microsoft.com/en-us/windows/win32/procthread/terminating-a-process)
and [wait outcomes](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject),
plus CPython's [retained-handle error confirmation](https://github.com/python/cpython/blob/v3.11.9/Lib/multiprocessing/popen_spawn_win32.py),
inform the correction. These are API/design references; their implementation is
not copied. The exact historical child's exit state was not recorded at the
failure, so the experiment establishes the mechanism rather than retrospective
proof of that child's lifecycle.

On failed image capture, preserve the original error and wait at most 50 ms on
that exact open handle. Only positive signaling permits skipping the already
exited capture. A timeout or failed wait retains the failure. Record capture
exit observations separately from verified job membership and owned-process
exit totals; they grant no release authority. The 50-ms bound matches the
existing lifecycle polling interval and is not a measured worst-case guarantee.
Four real child checks exercised the new handling, including two naturally
observed error-5 transitions; 64 lifecycle tests and independent review passed.
The full model/agent workflow still requires its own acceptance.

## Bounded correction after an independently rejected answer

A full handoff attempt produced correct item amounts with an incorrect grand
total. It remains failed. The successor qualification reuses this repository's
existing `run_with_feedback` implementation for at most three attempts on each
of two arithmetic tasks. It keeps the original prompt and rejected outputs,
gives actionable validator feedback without the expected answers, and retains
every request and response. Model quality and the exact acceptance result do
not change. Transport failures or unknown completion outcomes stop rather than
becoming blind retries.

[Self-Refine](https://arxiv.org/abs/2303.17651v2) provides the feedback/revision
design context; [intrinsic self-correction limitations](https://arxiv.org/abs/2310.01798v2)
support keeping acceptance outside model confidence. The more recent
[AMTFV](https://arxiv.org/abs/2607.29549v1) separates mathematical verification
from execution. Its tool-agent machinery is unnecessary for this fixed integer
task, whose exact expected result already exists. [LLM-as-a-Verifier](https://arxiv.org/abs/2607.05391v2)
was also inspected; probabilistic scoring is not adopted where an exact check
is available. These are design references, not copied implementations or
evidence of improvement on the local model. The reused executable loop is the
existing project module, now included in the qualification's runtime hashes.

Logical task duration includes rejected attempts and waiting. Individual HTTP
completion times must be retained separately when checking resource release;
a release can correctly follow a rejected request before a later correction.
CPU fixtures verify this correction contract, while a real run must separately
establish task completion. A run requiring no correction cannot demonstrate
successful real-model self-correction merely because the loop was available.

## Optional typed-decision advisers

[TypeSafe Jev](https://docs.typesafe.ai/introduction) is a hosted structured-decision service. Its [independent evaluation](https://arxiv.org/abs/2609.37647) is useful background on task-dependent calibration, not evidence for hardware-resource decisions. No Jev service call was used in this project's evaluation.

[Receptron's Laya runtime](https://github.com/receptron/laya/tree/60d5ee6ef8e731646e8ca9ac0139d25fcf4fa295) is a Node/TypeScript ONNX wrapper for Convai Innovations' decision model. The wrapper is MIT; model weights are separately Apache-2.0. The evaluated [English export](https://huggingface.co/receptron/laya-onnx/tree/d42786bdff8a7550316339c5fbf8f46caa83ea1b) is pinned to `d42786bdff8a7550316339c5fbf8f46caa83ea1b`. The [typed-decisions checkpoint](https://huggingface.co/convaiinnovations/laya-typed-decisions) is a distinct trained model, not the evaluated bundle.

A bounded two-thread CPU experiment produced 22/32 raw fixture-policy matches, with only 6/16 paired decisions agreeing across option order. The guard accepted six correct choices; deterministic fallback made the full guarded set 48/48, exactly matching the already-correct arithmetic baseline. Warm nearest-rank p50/p95 were about 1.256/1.363 seconds, with roughly 1.8 GiB additional peak process-tree resident memory. This did not establish benefit. The adviser remains disabled and is not required by the engine.

## Context-preservation research

Separate offline compaction work inspected [Hermes #136671](https://github.com/NousResearch/hermes-agent/pull/136671) at `6fc8f700ed9876d4009ec9141d52950cc1a35432`, [#117462](https://github.com/NousResearch/hermes-agent/pull/117462) at `cd3e50f0d67d22a99efead563070b819125365b2`, and [#137349](https://github.com/NousResearch/hermes-agent/pull/137349) at `1ca8ee5f1d29088d7d678871c78323f44f6b0a31`. Their MIT-licensed contributions informed selected tool-result lineage, tool-argument reference harvesting and carrying exact historical references across rewrites. Individual authors and original PRs are retained in the registry.

These were narrow mechanism adaptations in a separate offline prototype, not whole-PR merges or components shipped by the gateway's Hermes overlay. Restored evidence remains quoted data; it cannot authorize a tool, supersede current instructions or bypass secret redaction. Exact-budget overflow refuses rather than truncating references. Saved-response replay and synthetic carry checks do not establish durable natural multi-generation agent continuation, and are not requirements for the gateway's scheduling contract.
## Storage and shutdown follow-ups

### Runtime identity and timing feedback

The optional timing mode adapts the endpoint-bound metric lifecycle in the
preserved [Finagle Peak EWMA source](../third_party/reference-sources/finagle/9cc08d15216497bb03a1cafda96b7266cfbbcff1/finagle-core/src/main/scala/com/twitter/finagle/loadbalancer/PeakEwma.scala).
A verified replacement owner receives a fresh existing learner; each dispatched
request retains that learner through completion. This prevents delayed work from
training a later runtime while preserving queued arrival and ordering metadata.
The arithmetic, sample minimum, expiry and empirical p90 are unchanged.
[aiohttp lifecycle guidance](https://docs.aiohttp.org/en/stable/web_advanced.html#background-tasks)
supports activating on the owning event loop after startup. This reuses an
existing lifecycle pattern, not a new statistical algorithm or speed claim.
See the [runtime timing contract](runtime-timing.md) and its component evidence.

### Task-store verification

Concurrent status/control integration led to inspection of SQLite's
[immutable URI promise](https://www.sqlite.org/uri.html),
[raw-close lock hazard](https://www.sqlite.org/howtocorrupt.html#posix_advisory_locks_canceled_by_a_separate_thread_doing_close_),
[rollback algorithm](https://www.sqlite.org/lockingv3.html) and
[WAL shared-memory rules](https://www.sqlite.org/wal.html). The chosen correction
reuses the existing stable operation lock, ordinary read transactions and SQLite's
own recovery. A copied hot journal is checked for the upstream super-journal
suffix before SQLite may inspect it; possible external references are refused.
The exact public-domain pager source at `189e44dfecdc7868bb860dfb5d98eab371318c37`
is preserved in the reference archive. No new database or recovery parser is used.
See the [implementation and upgrade boundaries](task-store-verification.md).
This is a correctness correction, not a measured scheduling or throughput gain.

### Coherent task-control reads

The [mailbox snapshot](task-controls.md#reading-a-coherent-snapshot) reuses the
existing TaskStore gate and explicit SQLite read transaction to read a task,
its requests, acknowledgements and demand together. SQLite's
[transaction documentation](https://www.sqlite.org/lang_transaction.html),
Python 3.11's [transaction control](https://docs.python.org/3.11/library/sqlite3.html#transaction-control)
and the [CPython 3.11.9 connection implementation](https://github.com/python/cpython/blob/v3.11.9/Modules/_sqlite/connection.c)
confirm the relevant distinction: entering a connection context is not itself
an explicit read transaction. The existing store already issues `BEGIN`, so
the addition uses that connection for both records and introduces no nested
transaction or lock. The detached snapshot is observation, not admission or
ownership. Five existing SQLite fixtures are promoted with canonical imports;
[source lineage](../provenance/control-mailbox/snapshot-lineage.json) retains the
reused implementation and selected test classes. No upstream code was copied.

### Shutdown and evidence accounting

The [desktop control library](desktop-control-core.md) promotes the existing
authenticated transport, serialized listener, mailbox adapter, window-intent
and progress components with qualified package imports. Python's
[shielded task retention](https://docs.python.org/3.11/library/asyncio-task.html#shielding-from-cancellation)
and [stream closure](https://docs.python.org/3.11/library/asyncio-stream.html#asyncio.StreamWriter.wait_closed)
remain the lifecycle mechanisms: a cancelled observer does not erase accepted
work, and a returned handler alone is not confirmed connection cleanup.
PyPA's [source-layout guidance](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)
motivates validating the regular installed wheel outside the checkout. The
initial library promotion introduced no launcher or native policy. The next
[installed composition](installed-desktop.md) reuses the same full host, GUI,
native owner and bounded report worker with explicit deployment configuration.
It promotes the existing foreground policy rather than creating another policy.
The ordinary persistent host keeps its existing unlimited host lifetime; the
report's finite task budget and a qualification's emergency bound remain
separate. Unknown cleanup still retains its actual obligations.

Installed identity uses Python's
[distribution file metadata](https://docs.python.org/3.11/library/importlib.metadata.html#distribution-files)
and recorded hashes instead of checkout-path injection. The full host and GUI
share one interpreter. CPython 3.11.9's
[Windows launcher](https://github.com/python/cpython/blob/v3.11.9/PC/launcher.c)
can redirect a venv executable to a different actual process, so a standard
Windows venv launcher cannot replace the retained full interpreter under the
existing exact-process/window contract. Explicit Hermes dependency setup
retains [site.addsitedir](https://docs.python.org/3.11/library/site.html#site.addsitedir)
with verification before and after it; the canonical package remains regularly
installed. These are existing packaging/API mechanisms, not a new task owner
or package loader.

The complete-workflow audit exposed two distinct implementation assumptions.
The foreground wait collector starts before its animation window; checking
every sample against the later window boundary rejects valid preliminary
observations. The revised audit retains and validates all observations but
counts only the post-window-start subset, within the exact worker phase and
before its verified safe checkpoint. Python 3.11's
[system-wide monotonic clock contract](https://docs.python.org/3.11/library/time.html#time.monotonic)
supports this same-boot chronology. It does not support reusing a monotonic
deadline after a computer reboot, or mixing it with wall-clock timestamps.

Separately, intentional gateway closing was misclassified as unknown completion
when a native stop finished during shutdown. The existing queue already closes
new admission and retains active ownership. The correction follows aiohttp's
[graceful shutdown ordering](https://docs.aiohttp.org/en/stable/web_advanced.html#graceful-shutdown):
stop admission, wait for retained work, then complete cleanup. A known closing
flag must not erase active ownership or imply uncertainty by itself; an actual
uncertain completion remains a fault. The harness must inspect the final
controller state and record events after close completes. These are design
references applied to existing repository mechanisms; no external source was
copied and no new shutdown framework was introduced.

### Paused execution expiry and SDK worker ownership

The [paused-budget expiry implementation](paused-budget-expiry.md) reuses the
existing task transaction, acknowledged Pause and retained cleanup obligations.
Its first installed trial exposed different Windows clock implementations in
the Python 3.11 host and Python 3.14 worker. The correction uses the documented
[performance counter](https://docs.python.org/3.11/library/time.html#time.perf_counter)
and Microsoft's [QPC contract](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps)
for shared execution deadlines, with an explicit clock-domain tag. No tolerance
or conversion of an old checkpoint hides the mismatch. The contract remains
same-machine and same-boot.

The second trial exposed Hermes's actual sequential-tool worker dispatch. The
repair reuses the adapter's existing lock, the pinned SDK's activity and lease
checks, and its [worker interruption API](https://github.com/NousResearch/hermes-agent/blob/14e1e43a23761b369641208e204365cd6cb9399d/tools/interrupt.py).
Python's [Future cancellation contract](https://docs.python.org/3.14/library/concurrent.futures.html#concurrent.futures.Future.cancel)
explains why a returned timeout cannot prove that a running callback has stopped.
Cleanup therefore revokes future activity and refuses to seal an unresolved
callback. No new executor, lease renewal or automatic budget renewal is added.
The [pinned sources and attribution](../provenance/paused-budget-expiry/thread-successor/README.md)
and [actual SDK fixture](../examples/validation/hermes_pause_dispatch/README.md)
retain this reuse separately from the complete installed IQ3_S acceptance.

### Explicit continuation of a safely expired execution

[Continue saved task](explicit-continuation.md) applies existing mechanisms to a
new execution of the same pending task. [Temporal Continue-As-New](https://docs.temporal.io/develop/python/workflows/continue-as-new)
informed stable logical identity, a separate execution identity and settling
accepted handlers before transition. The inspected MIT documentation is revision
`013b6f8b13f0613056250b17a5034960b3a440ae`, file
`docs/develop/python/workflows/continue-as-new.mdx`, blob
`a1f8fe2b0b44a923375375eb6bd85ce0def73e41`. This project does not import
Temporal's successful workflow-closure semantics: its predecessor is an expired,
pending execution, and the original task remains unfinished.

[LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
informed explicit saved-state resumption and the repeated-effect hazard. The
inspected MIT documentation is revision
`4506df5fb4105a39b84c2b7390d21bed89e28668`, file
`src/oss/langgraph/interrupts.mdx`, blob
`32b562c8c91387fc5aa274700d98181cbcadbf54`. Existing effect receipts and native
history are carried forward and checked; this is not a generic external
exactly-once guarantee. Neither framework is a new dependency and no source from
these references is copied into the implementation.

The implementation reuses TaskStore's SQLite transactions for one atomic grant
and successor, its cooperating-owner lock for shared logical authority, existing
asyncio retention for bounded pending replies and Stop, and the retained Popen
object for each actual child wait. See the existing [SQLite transaction](https://www.sqlite.org/lang_transaction.html),
[shield](https://docs.python.org/3.11/library/asyncio-task.html#shielding-from-cancellation)
and [process-wait](https://docs.python.org/3.11/library/subprocess.html#subprocess.Popen.wait)
contracts. The same pinned Hermes native session/history and SDK dispatcher are
reused; new upstream documentation is not evidence for the older installed SDK.
Official continuation and SQLite pages were rechecked on 26 October 2026.
Component, installed-SDK and complete model acceptance remain separate in the
[evidence ledger](evidence.md#explicit-continuation-after-safe-expiry).

### Colab T4/L4 runtime, Strata v0.2.28 / v0.2.29, and media engine compatibility

Colab T4/L4 development (`feat/colab-t4-l4-always-on`, 8 December 2026) evaluated
[`Niko1221/Strata` `v0.2.28`](https://github.com/Niko1221/Strata/releases/tag/v0.2.28)
and the user-approved live upgrade
[`Niko1221/Strata` `v0.2.29`](https://github.com/Niko1221/Strata/releases/tag/v0.2.29)
(`3f72fa282604`, `strata-control 0.1.77` commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`,
`strata-engine 0.1.73` from `v0.2.29` `strata-feed.json`), serving the
user-directed [`ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF` (`IQ3_S`)](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/main/IQ3_S)
checkpoint alongside `hermes-agent v0.23.6` (`a6d60eda2aa6d0bf59189a79647ca8e35600a141`),
[`ComfyUI v0.47.0`](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.47.0),
the user-approved live upgrade
[`ComfyUI v0.47.4`](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.47.4)
(`d7ccaa84794dd08136aaa27cb9ca005f64444fa9`), and
[`ComfyUI-GGUF`](https://github.com/city96/ComfyUI-GGUF) (`6ea2651`) on
Python `3.14.8`. An optional newer candidate model
(`ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF`) was logged in the freshness audit
and explicitly rejected by the user (zero switch/download performed). Historical
[`Niko1221/Strata#1493`](https://github.com/Niko1221/Strata/pull/1493)
remains documented as upstream historical context only; no upstream PR edits
are submitted without target-repo validation.

Observed engine and environment findings on live Colab hardware:

- **T4 `--mmap-experts --ple-io direct` & `POST /v1/vram`:** cold prompt speed
  was `0.4–0.5 tok/s` (`61.0%` hit on `v0.2.29`) under host-paged expert reads.
  `Strata v0.2.28` and `v0.2.29` adjust resident expert slots via `POST /v1/vram`
  in `512 MiB` segments (~200–380 MiB overshoot/offset requiring a 1-shot retry),
  and full restoration via `restore_vram(0)` required `vram_timeout_s=30.0`
  (curing the earlier 5 s timeout).
- **Scrubbed POSIX tool recipes:** under a scrubbed child environment,
  `LinuxCompilerRecipe` requires `make` pinned + `PATH`, and `h264_nvenc`
  requires `LD_LIBRARY_PATH=/usr/lib64-nvidia` plus `job_memory_mib=None`
  because CUDA UVM reserves large virtual address space (`RLIMIT_AS` would
  otherwise abort NVENC initialization).
- **`ComfyUI-GGUF` `minimax` arch gap:** `unsloth/MiniMax-H3-GGUF` could not
  be loaded by `city96/ComfyUI-GGUF` (`6ea2651`, Apache-2.0, last commit `2026-01-12`,
  missing `minimax` architecture). Upstream GitHub API inspection on `2026-12-08`
  confirmed open issue [`city96/ComfyUI-GGUF#471`](https://github.com/city96/ComfyUI-GGUF/issues/471)
  and open unmerged PRs `#473`, `#476`, `#480`, `#481` (`Gingertrout:fix/minimax-h3-gguf-loading`,
  `700b1f41a809`), `#492` (`variouscafe:qwen3vl-mmproj-support`, `0314c534e503`), and
  `#493` (`LSDJesus:minimax-h3`, `fe64072d55c3`), plus an active Apache-2.0 fork
  [`molbal/ComfyUI-GGUF`](https://github.com/molbal/ComfyUI-GGUF) (`35da9968d8ee`,
  `2026-11-26`, 116 stars) supporting MiniMax-H3 GGUF and ComfyUI Dynamic VRAM.
  To avoid adopting an unverified third-party fork without its own qualification,
  L4 media runs used official [`Comfy-Org/MiniMax-H3`](https://huggingface.co/Comfy-Org/MiniMax-H3)
  8-bit `safetensors` (`minimax_h3_ref2va_pruned_int8_convrot.safetensors` +
  `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`) paired with
  [`Comfy-Org/Qwen-Image-2.1`](https://huggingface.co/Comfy-Org/Qwen-Image-2.1)
  BF16 VAE (`qwen_image_2.1_vae_bf16.safetensors`) and
  [`unsloth/Qwen-Image-2.1-Turbo-GGUF`](https://huggingface.co/unsloth/Qwen-Image-2.1-Turbo-GGUF)
  (`Q8_0`). Evaluating `molbal/ComfyUI-GGUF` (or merged upstream PRs `#481`/`#492`/`#493`)
  with the `Q4_K_M` text encoder remains a concrete candidate to reclaim ~`8.31 GiB`
  of host RAM headroom on L4 (`25.28 GiB` INT8 `safetensors` text encoder vs `16.97 GiB`
  `qwen3vl_32b_minimax_h3-Q4_K_M.gguf`, paired with `19.94 GiB`
  `minimax_h3_ref2va_pruned-Q8_0.gguf`). Seven `L4 / SHAPE_STANDARD` allocation attempts
  on `2026-12-08` (`10:55Z..12:59Z`, across 2, 1, and 0 active GPUs) returned
  `FAILED_PRECONDITION`, so this experiment remains queued
  ([`l4_gguf_q4km_provisioning_unavailable.json`](../provenance/colab-l4/l4_gguf_q4km_provisioning_unavailable.json)).
- **L4 memory floor revalidation:** Windows' `2 * bundle_bytes + 7 GiB`
  (`103.3 GiB`) refuses on L4 (`52.96 GiB` RAM, 0 swap). With Strata Tier-2
  parked and `--cache-none`, `MiniMax-H3` 141f succeeded with `1.196–1.473 GiB`
  min free RAM (`1.218 GiB` under `v0.47.4` 20-step, `< 7 GiB` margin) and
  `22,750.88–23,006.88 MiB` peak VRAM (`~27–283 MiB` below L4's `23,034 MiB`
  ceiling), motivating the explicit `--revalidated-ram-floor-gib 48.0` flag
  rather than lowering safety checks silently.
- **Step 4 vision vs audio separation & calibrated classifier selection:** technical
  stream/onset checks passed; upgrading to `ComfyUI v0.47.4` with the full 20-step
  `MiniMax-H3` run (`304.03 s`, `6.4 tok/s`, `90.3%` hit) improved identity preservation
  and motion consistency over the earlier `v0.47.0` 8-step run (`l4_vision_review.json`),
  while still honestly reporting frame-140 side-view checkered texture drift. For
  optional `calibrated_audio_classifier` support (`examples/colab/audio_review.py`),
  we compared `laion/clap-htsat-unfused` (`Apache-2.0`, `8fa0f1c6d043`, zero-shot
  text-audio cosine similarity) against `MIT/ast-finetuned-audioset-10-10-0.4593`
  (`BSD-3-Clause`, `f826b80d28226b62986cc218e5cec390b1096902`, Gong et al., Interspeech
  2021, 527 AudioSet labels including `Race car, auto racing`, `Accelerating, revving,
  vroom`, `Engine`, `Car passing by`, `Tire squeal`, `Music`, `Speech`, `Silence`,
  `Sine wave`, and `White noise`). AST was selected because AudioSet multi-label
  **sigmoid** probabilities score each acoustic class independently without forcing
  out-of-distribution signals (silence/sine/noise) into a softmax winner. Automated
  AudioSet classification stays explicitly scoped apart from human listening realism
  (`replaces_human_listening: false`). Also inspected `ComfyUI v0.47.4`
  `comfy_extras/nodes_minimax_h3.py` (`align_frame_count`: `n % 17 == 5`, `141` valid)
  and embedded ComfyUI PNG/MP4 prompt graphs (`minimax_h3_video_vae_fp16.safetensors`
  noted accurately alongside historical `INT8 video VAE` spec) to encode reproducible
  workflow builders in `examples/colab/live_colab_e2e.py`. A subsequent untruncated
  `max_tokens=10923` (`3,674` completion tokens) 6-frame review on T4 HighMem
  (`t4_highmem_7604e08_e2e.json`) superseded the earlier `max_tokens=640`-truncated
  smoke note and flagged progressive warping/wing detachment peaking at frame 140
  (`visual_quality_passed_cleanly=false`).
- **Colab cgroup hierarchy, `USER_HZ` polling, & `Hermes v0.23.6` `PersistenceStore`:**
  Live T4 runs on `7604e08` documented three container/upstream interfaces:
  (1) `strata-engine 0.1.73` `FileExpertSource` rejects pinned `--resident-experts`
  when `/proc/self/cgroup` reports `/../../jupyter-children`, falling back to OS
  page-cache `--mmap-experts` (on `50.99 GiB` T4 HighMem, Linux page cache still
  reaches `99%` EWMA hits and `6.0 tok/s` avg / `8.9 tok/s` peak vs `0.4 tok/s` on
  `12.67 GiB` T4 Standard); (2) at `sample_interval_s=0.15 s` with Linux `USER_HZ=100`,
  a single `10 ms` tick quantizes to `0.0667 cores > 0.05`, requiring a ~`1.0 s`
  per-PID rolling CPU window with a single-jiffy sub-second guard plus `/datalab/`
  supervisor path matching (without blindly excluding `colab_kernel_launcher`); and
  (3) `NousResearch/hermes-agent v0.23.6` replaces deprecated `hermes_state.SessionDB`
  (removed in `v0.27.0`) with `persistence_assembly.profile_scope(home=...)`,
  `open_persistence(scope)`, and `@contextmanager open_persistence_reader(target)`
  exposing repository protocols (`lineage.resolve_resume_target`,
  `messages.read_conversation` / `messages.append`, and
  `coordination.try_acquire_turn_lease` / `release_turn_lease`). See the
  [Colab evidence ledger](evidence.md#google-colab-t4-and-l4-verification--8-december-2026).

## `ggml-org/llama.cpp` (`b13171`) hybrid engine & Colab L4 RAM-relief findings (11 December 2026)

Following user direction to move the active Linux/Colab reference engine away
from Strata toward generalized inference backends, we researched and qualified
[`ggml-org/llama.cpp` `b13171`](https://github.com/ggml-org/llama.cpp/releases/tag/b13171)
(`88405c1afe4557e6e90e078650d94d61a3a568aa`, MIT, Ubuntu CUDA 12.8 prebuilt,
externally acquired and never bundled) across a dual 16 GB CUDA Linux workstation,
Google Colab Tesla T4, and Google Colab NVIDIA L4:

- **Router Mode lifecycle & fail-closed Tier-1 boundary:** `LlamaCppLinuxAdapter`
  drives `llama-server` Router Mode (`--models-preset`, `POST /models/load`,
  `POST /models/unload?wait=1`, `GET /models`, `GET /health`) inside a `PosixJob`
  with descendant PGID tracking and `port_free` confirmation. Because upstream
  `llama.cpp` has no live elastic VRAM shrink API equivalent to Strata's
  `POST /v1/vram`, `shrink_vram()` / `restore_vram()` fail closed with
  `LlamaCppUnsupportedOperationError` and rely on verified Tier-2 Router unload +
  PGID teardown.
- **Cold-mmap restore PSI ergonomics & auto direct-IO (`PRs #49–#50, #53`):**
  On hosts where the locked 84 GiB `IQ3_S` model exceeds 80% of container RAM
  (both 12.67 GiB Colab T4 and 52.96 GiB Colab L4), buffered `mmap` floods cgroup
  v2 page cache and spikes `/proc/pressure/memory` (`some avg10` and `full avg10`).
  Automatically selecting `-lm mmap -lzm on` with `LLAMA_MOE_CACHE_DIRECT_IO=1`
  (`examples/colab/setup_colab.py`, `LlamaCppLaunchSpec.direct_io_moe_cache`) and
  gating `ColabContentionPolicy` on `memory full avg10` (system-wide thrashing)
  while `adapter_restoring_active()` is true with abundant `MemAvailable` and zero
  external contenders resolved Colab L4 Phase 6 restore in one shot (`172.26 s`,
  zero PSI aborts). Wiring `restoring_active_fn` explicitly in
  `examples/colab/live_colab_e2e.py` (PR #53) eliminated the residual `psi_memory_pressure`
  trigger on live Colab L4 runs.
- **MiniMax-H3 GGUF RAM-relief compatibility (`2026-12-11`):** Evaluating
  [`molbal/ComfyUI-GGUF`](https://github.com/molbal/ComfyUI-GGUF) at current
  commit `81f36548bbe866dbf30053ff8fac6f8a49ccaa2c` (`Apache-2.0`, superseding
  historical `35da9968d8ee`) on live Colab L4 established two concrete facts:
  1. [`unsloth/MiniMax-H3-GGUF`](https://huggingface.co/unsloth/MiniMax-H3-GGUF)
     (`babc040eff00`, `minimax-h3-community-license-agreement`) text encoder
     `qwen3vl_32b_minimax_h3-Q4_K_M.gguf` (`16.97 GiB`) is rejected at runtime
     by `molbal/ComfyUI-GGUF` `loader.py:178` (`ValueError: This gguf file is
     incompatible with llama.cpp!`) because its `general.architecture` metadata
     is missing/`pig`/`cow`.
  2. Pairing the **official bit-identical `Comfy-Org/MiniMax-H3`
     `minimax_h3_ref2va_pruned_int8_convrot.safetensors` UNet** (`UNETLoader`)
     with [`nif0/Qwen3-VL-32B-Instruct-MiniMax-H3-GGUF`](https://huggingface.co/nif0/Qwen3-VL-32B-Instruct-MiniMax-H3-GGUF)
     (`e3f56c201c0f`, `Apache-2.0`: `Qwen3-VL-32B-Instruct-MiniMax-H3-L0-49-Q4_K_M.gguf`
     `13.91 GiB` + sibling `L0-49-mmproj-BF16.gguf` `1.12 GiB` loaded via
     `CLIPLoaderGGUF`) succeeded twice reproducibly on Colab L4 (`1,133.24 s` and
     `1,116.97 s` for 20-step 141-frame Ref2VA, matching the `1,113.71 s` full
     INT8 baseline) while increasing minimum available host RAM from
     **`1.169 GiB` to `22.342–22.344 GiB` (`+21.17 GiB` headroom, `19.1×` more
     free RAM)** without altering the diffusion UNet weights. Both runs hit a
     `540 s` timeout during Phase 6 `IQ3_S` restore (retained honestly in
     `docs/evidence.md`; likely linked to scanning 4 cached GGUF repos in
     `~/.cache/huggingface/hub` and GCE persistent-disk I/O burst exhaustion).
- **Hermes Agent `v0.23.6` & `v1.0.2` SQLite WAL verification (`2026-12-11`):**
  Audited [`NousResearch/hermes-agent` `v1.0.2`](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.2)
  (`750c82d8c6ea`, MIT) and `Comfy-Org/ComfyUI v0.48.0` (GPL-3.0). Verified live
  on the dual 16 GB CUDA Linux workstation that `HermesSessionAdapter.open()`
  (SQLite WAL persistence, `acquire_turn_lease` fencing, `append_tool_message`,
  read-only history) passes on both pinned `v0.23.6` (`a6d60eda`) and `v1.0.2`
  (`750c82d8`), and completed full `ColabHost` restart + zero-duplicate-effect
  `reconcile_colab_operation()` on installed `v0.23.6`.
