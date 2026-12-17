# CONTEXT

Glossary of canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly; prefer them over synonyms in code, comments, ADRs, and PRDs.

## Role execution

**Role.** An LLM-mediated workflow stage whose structured output (i) crosses the **Role runner** seam against a typed `response_format`, and (ii) directly feeds either downstream workflow routing or the durable commit envelope. Plumbing-shaped properties — Check stages, schema retry, post_process, role-specific context provider, burnout policy — apply uniformly to every Role.

The "or" in (ii) defines two sub-categories:

- **Routing Role.** Output drives a workflow branch: `experiment_planner` (target_surfaces + stop_recommendation), `patch_proposer` (Check pass/fail gates the runner), `failure_evaluator` (repair_target chooses repair / revise / burnout). Burnout blocks the pipeline — nothing downstream can proceed without the decision.
- **Enrichment Role.** Output enters the commit envelope but no branch depends on it: `success_evaluator` (lesson prose). Burnout is substitutable — the iteration can complete with a deterministic placeholder because the metric movement is already known.

The sub-category determines burnout policy: a Routing Role with no upstream to retry from (planner) halts the chain; a Routing Role whose decision can be re-attempted on the next iteration (proposer, failure_evaluator) abandons the iteration; an Enrichment Role falls back to a deterministic projection and continues.

The `proposer_critic` is also not a Role: its output is advisory free prose consumed by the proposer's Check stage, not a typed value the framework routes around. Planner research context (see below) arrives through tools/skills and the dynamic prompt, and has no Role of its own.

**Planner research context.** The planner needs cross-iteration recall, but the framework holds no durable side-channel for it (ADR-0008). Recall arrives through two channels that work identically for v1 (git-backed history) and the planned meta-layer (KG-backed research):

1. **Tools/skills** — `history_explorer` reads the full committed experiment lineage (hypotheses, metric movement, the `Lesson:` prose in each success commit). The planner queries it directly.
2. **The dynamic prompt** — the run loop threads the prior iteration's terminal to the next via `prior_terminal: IterationTerminal | None` on `IterationInput`, and the planner's prompt builder renders it inline as a "Previous iteration outcome" section for orientation (success → hypothesis + lesson; revise → diagnosis + revise direction; abandoned → reason + diagnosis).

There is no framework memory directory, no memory-file projection, and no memory Role. Adapters that genuinely need durable structured state between iterations override `role_runner("experiment_planner")` and do their own work before delegating to the inner runner — the framework provides primitives, not policy. After the final iteration there is no planner run, so the last terminal is never rendered; `prior_terminal` is a hand-off to the *next* planner call, not a permanent record (the commit log is the permanent record).

**Workflow / run-loop seam.** The async workflow's job ends when the iteration's *decision* has been made. It yields exactly one of three discriminated terminal message types — `SuccessEvalOutput`, `FailureEvalOutput` (with `repair_target == "revise"`), or `AbandonSignal` — and the run loop pattern-matches on the terminal to deterministically build the `ExperimentRecord` and commit. The workflow graph models *decision flow*; the run loop models *persistence*. There is no convergence node — the three terminals fan out to the run loop, which is the natural convergence point. (The `experiment_planner` Role's output threads to the terminals as a `plan` field on each terminal message so the run loop has the hypothesis available for record construction without state-bag access.)

**Role loop.** The framework-owned state machine in `core/role_loop.py`: invoke the runner for one attempt, run Check stages, on rejection splice Feedback prose into the next attempt's dynamic prompt. Owns Check retry, not schema retry.

**Check stage.** A callable that inspects a Role's output and returns either acceptance or a Feedback string. The proposer registers two: the framework-floor mechanical pre-check (non-suppressible) and `adapter.proposer_check`. Other Roles register `checks=()`.

**Check retry.** Re-invoking the Role after a Check stage rejected the prior attempt, with the rejection's Feedback prose spliced into the dynamic prompt. Budget: `policy.stop_conditions.proposer_check_retry_cap`. Burnout: `proposer_check_burnout`.

**Role-internal vs workflow-external burnout.** Two distinct burnout sources whose envelopes are constructed in different layers:

- **Role-internal** (schema burnout, Check burnout) — the Role itself failed to produce an acceptable result. The driving wrapper sees the burnout terminal directly and constructs the `AbandonedEnvelope` from spec fields (`malformed_reason`, `check_burnout_envelope`).
- **Workflow-external** (e.g. `RepairBurnoutPayload` when `repair_attempts >= cap`) — the Role succeeded but a workflow-policy budget is exhausted. The executor body tracks the counter and constructs the envelope inline. The Role spec doesn't model this because it isn't about the Role.

The driving wrapper's contract is uniform: `T | AbandonSignal`. Workflow-external burnouts manifest as the executor noticing a counter overflow *after* a successful Role return and choosing to emit an `AbandonSignal` itself.

**Schema retry.** Re-invoking the underlying LLM call after its structured-output parse failed. Owned by the **Role runner**, not the framework. Burnout surfaces as a runner-raised `StructuredOutputError` the framework re-emits according to the Role's burnout policy (halt / abandon / fallback).

**Halt signal.** A typed payload on `RunResult.halt` indicating the chain exited without consuming an abandoned slot. Two flavors:

- **Transient halt** — infrastructure burnout (`TransientCallError` exhausted its retry cap). Raised from `classified_run`, caught at the run loop. Pre-dates the Role generalization.
- **Role halt** — a Routing Role with no recoverable upstream (the `experiment_planner` is the canonical example) burned schema retry. Raised from the runner-driving wrapper when the Role's `schema_burnout` policy is `"halt"`, caught at the run loop alongside transient halt.

Both exit with code 2 and a structured stderr payload; the discriminated union lets the CLI emit different operator messages. Halt is distinct from **abandon** (the iteration is recorded as `CLO-Outcome: abandoned`, the chain continues, the slot counts against `max_abandoned_iterations`).

**Interrupt.** The engineer stops a running `clo optimize` (Ctrl-C). It is neither a halt nor an abandon: no `RunResult` is produced, nothing is committed for the attempt, and the slot is not consumed. The attempt's worktree and output are discarded and a restart with the same run id continues from the last completed experiment.

**Role runner.** The seam (per ADR-0006) that owns "given an instructions string, dynamic prompt, skill set, and response shape, produce a parsed pydantic value." Today's `DefaultRoleRunner` wraps `agent_framework.Agent`. A runner owns schema retry; the framework owns Check retry. Runners have no cost-reporting obligation — cost concerns live runner-side / adapter-side, not in the framework (see issue #37).

**Instructions vs dynamic prompt.** Two strings cross the role-runner seam. **Instructions** is the role's base prompt plus adapter addendum, pre-merged framework-side. **Dynamic prompt** is per-iteration content (resolved `ContextProvider` output) plus the trigger, pre-merged framework-side. Runners translate the split idiomatically — `agent_framework.Agent` takes `instructions=` at construction and dynamic prompt as the trigger; an Ollama runner maps to `messages[system]` + `messages[user]`; a Claude CLI runner maps to `--system-prompt` + the prompt body.

**Chain-start lifecycle.** Adapter-side resources that depend on chain configuration — composed Role prompts (skills.yaml resolution), Output transform prompt, **Role runner** instances — are constructed once at chain start and cached on the adapter instance for the chain's lifetime. Mid-chain edits to skill files, transform prompts, or runner config do not take effect until the next `clo optimize`. The framework calls `adapter.role_runner(role)` once per Role at chain start; the returned runner is cached.

**Runner context.** Runners receive `IterationContext` as their context argument, same as every other adapter hook (no narrower `RunContext` wrapper). Runners legitimately read `iteration_index` and `worktree_path` (for tracing and Shape-2 skill bridging); reading `history` / `manifest` / `policy` is a smell — it means the framework's dynamic-prompt rendering missed something the Role needs and is leaking framework state past the seam. The framework's Check-retry attempt number rides in `dynamic_prompt` as Feedback prose, not as `IterationContext` metadata.

## Experiment record

**Evaluated tree.** The declared-surface snapshot the adapter scored, taken right after `adapter.evaluate`. A success experiment's commit holds exactly this surface.

**Measured parent.** The most recent feasible `success` experiment, or the baseline when none exists. Its tree is the next iteration's starting tree and its score is the next `primary_before`. A comparable regression and a `0.0` score are both carried forward; an infeasible result is not.

**Constraint.** A named required condition an adapter reports with an evaluation, as a status of `passed`, `failed` or `unverified`. The adapter defines what a name means and how it is judged; `clo` carries and honors the status and never interprets the condition. A name is a non-empty token of letters, digits, `_`, `.` and `-`. This is distinct from the deprecated policy `constraints` field and from `SurfaceConstraints`, which restrict what the proposer may edit and say nothing about evaluation results.

**Feasible.** A result, experiment or baseline is feasible when every constraint is `passed`, and when it has no constraints. `failed` and `unverified` are both infeasible. Constraints decide eligibility before score: an infeasible experiment is still a completed, comparable experiment that is committed with its metrics, but it is never a measured parent, a candidate for best or for `clo apply`, or progress toward a stop condition, whatever its score.

**Evidence reference.** `evidence_ref`: an opaque, adapter-owned, single-line pointer to fuller evidence for an evaluation. `clo` records and shows it and never reads behind it.

**Baseline record.** The first commit on a run branch, carrying `CLO-Baseline: measured`, the baseline's primary score and its metrics block. It is not an experiment and is never a candidate for best among experiments. A run branch without one is legacy.

**Marker commit.** The empty commit for a revise or abandoned iteration. It has its parent's tree, so the starting surface and score are unchanged.

**Abandon stage.** Where an abandoned iteration stopped: `plan`, `propose`, `check` (the Check stage), `evaluate_success`, `evaluate_failure` or `repair`. It is determined by the abandon reason, so it is derived, not stored.

**Released diagnostic.** What an abandoned marker records and the CLI shows: the experiment, the abandon stage, the reason, the measured parent (commit and score) and counts. It holds no rejected edit, objection text, model output or diagnosis. The payload that exists in memory during the iteration is reduced to it before it reaches a commit, an `ExperimentRecord` or CLI output.

## Skills

**Skill spec.** The framework-owned protocol that crosses the role-runner seam. Carries `name`, `description`, optional `input_schema`, and discriminates two execution shapes:

- **Optimus-executed skill** (Shape 1) — carries an `invoke(args)` callable. The runner exposes the skill to the harnessed model and bridges tool-call traffic back into optimus's process. Used for skills that read optimus-side state (worktree, manifest, chain history): `patch_validator`, `surface_reader`, `diff_reader`, and adapter-specific inspectors (e.g. a node-graph adapter's workflow-inspector / goal-reader / eval-artifacts skills).
- **Harness-executed skill** (Shape 2) — carries a `harness_alias: str` mapping to the harness's native tool name. The harness runs the tool itself; optimus never sees the call. Used for generic worktree access during proposer attempts (e.g. Claude Code's built-in `Read` / `Edit` / `Bash`).

A Skill spec is one shape or the other, never both.

`agent_framework.Skill` is one binding of an optimus-executed Skill spec; `DefaultRoleRunner` (in `src/clo/role_runner.py`) adapts between them.

**Harness alias.** A Shape-2 Skill spec's `harness_alias` is namespaced by harness (`"claude-code:Read"`, `"cursor:Read"`). Runners declare their `supported_harness_aliases: set[str]`. At chain start the framework reconciles each Role's declared skills against the assigned runner's supported aliases; Shape-2 skills whose alias is not supported are dropped, with a warning logged. Adapters declare skills naively; the framework filters per runner.

**Framework Shape-2 trust posture.** The framework is permissive on which harness aliases an adapter may declare for which Role — it does not maintain a per-Role allowlist of "dangerous" aliases. The actual security boundary is the per-iteration worktree (torn down after the iteration) plus `proposer_precheck`'s post-hoc surface-compliance floor. What a model does inside the worktree is bounded by the worktree's blast radius. Adapters that want narrower trust postures declare narrow skill sets themselves; the framework does not police on their behalf.

## Reserved terminology (meta-layer)

These terms are reserved for the planned meta-layer (multi-branch exploration, Knowledge Graph, causal evidence model) that will sit above optimus. v1 does not use them; they are documented here so optimus vocabulary does not drift onto them and force a rename when the meta-layer lands (issue #55). Prefer the established optimus term in the left column's "distinct from" note.

- **`memory` / `knowledge`** — the future Knowledge Graph. Optimus has no "memory": the planner's research context arrives through tools/skills and the inline `prior_terminal` rendering (ADR-0008). Do not reintroduce "memory" as an optimus concept.
- **`verdict`** — the KG's scientific judgment about a finding. Distinct from optimus **`outcome`** (`success` / `revise` / `abandoned`), which is a per-iteration commit fact, not a judgment.
- **`observation`** — an immutable finding recorded in the KG. Distinct from optimus's per-iteration `ExperimentRecord`.
- **`exploration vector` / `hypothesis family` / `research program`** — meta-layer branch concepts spanning multiple optimus runs. Optimus reasons about a single branch (a single `run_id`).
- **`promotion`** — the meta-layer's decision-value "best" across branches. Distinct from optimus's `derive_best_experiment`, which is a read-time query over one branch's history (there is no mutable promotion state in optimus — see Non-Goals).
- **`delegated`** — KG write-authority. Distinct from optimus's data-confidentiality `trusted` posture, which is unaffected by this reservation.
