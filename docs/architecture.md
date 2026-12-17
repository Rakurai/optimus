# Architecture

This document describes the runtime architecture of `clo` — a closed-loop plugin optimizer that autonomously improves LLM-based plugins using Git-backed experiment lineage.

---

## System Overview

```mermaid
graph TB
    subgraph CLI["CLI Layer (Typer)"]
        optimize["clo optimize"]
        evaluate["clo evaluate"]
        scaffold_check["clo scaffold-check"]
        apply["clo apply"]
        status["clo status / history / show"]
    end

    subgraph Core["Core Layer"]
        runloop["run_loop.optimize()"]
        gitops["git_ops"]
        exphistory["experiment_history"]
        roleloop["role_loop"]
        precheck["proposer_precheck"]
        envelope["abandon_envelope (codec)"]
        plugctx["plugin_context"]
        secrets["secrets"]
        progress["progress"]
    end

    subgraph Workflow["Iteration Workflow (Agent Framework Graph)"]
        direction TB
        ep_exec["① experiment_planner executor"]
        pp_exec["② patch_proposer executor (Role + inline Check)"]
        run_exec["③ runner executor"]
        router_exec["④ result_router executor"]
        eval_exec["⑤ evaluation executor"]
        se_exec["⑥ success_evaluator executor"]
        fe_exec["⑦ failure_evaluator executor"]

        ep_exec -->|PlanResult| pp_exec
        ep_exec -.->|"yield AbandonSignal"| runloop_yield([yield IterationTerminal])
        pp_exec -->|ProposerOutput| run_exec
        pp_exec -.->|"yield AbandonSignal"| runloop_yield
        run_exec -->|RunOutput| router_exec
        router_exec -->|"RouterOutput(comparable)"| eval_exec
        eval_exec -->|EvalOutput| se_exec
        se_exec -->|"yield SuccessEvalOutput"| runloop_yield
        se_exec -.->|"yield AbandonSignal"| runloop_yield
        router_exec -->|"RouterOutput(¬comparable)"| fe_exec
        fe_exec -->|RepairRequest| pp_exec
        fe_exec -->|"yield FailureEvalOutput"| runloop_yield
        fe_exec -.->|"yield AbandonSignal"| runloop_yield
    end

    subgraph Agents["Agent Layer"]
        ep_agent["experiment_planner agent"]
        pp_agent["patch_proposer agent"]
        crit_agent["proposer_critic agent (advisory, adapter-side)"]
        se_agent["success_evaluator agent"]
        fe_agent["failure_evaluator agent"]
    end

    subgraph Skills["Skills Layer"]
        hist["history_explorer"]
        surfr["surface_reader"]
        pw["patch_writer"]
        pv["patch_validator"]
        dr["diff_reader"]
    end

    subgraph Adapters["Adapter Layer"]
        protocol["PlatformAdapter Protocol"]
        base_adapter["BasePlatformAdapter (abstract)"]
        cli_sub["CLISubprocessAdapter (built-in)"]
        registry["Adapter Registry"]
    end

    subgraph RoleRunnerSeam["Role Runner Seam (clo/role_runner.py)"]
        skillspec["SkillSpec (Shape 1 / Shape 2)"]
        runner_proto["RoleRunner Protocol"]
        default_runner["DefaultRoleRunner (wraps agent_framework.Agent, owns schema retry)"]
    end

    subgraph Models["Models Layer (Pydantic v2)"]
        manifest["Manifest"]
        policy["Policy"]
        exprec["ExperimentRecord"]
        evalres["EvaluationResult"]
        runout["RunnerOutput"]
        agentmodels["FailureAnalysis / SuccessAnalysis / ExperimentPlan / ProposerResult"]
        envmodels["AbandonedEnvelope (ProposerCheckBurnoutPayload | RepairBurnoutPayload | RoleMalformedPayload)"]
    end

    subgraph LLMSeam["LLM Boundary (clo/llm.py)"]
        classified["classified_run()"]
        transient["TransientCallError"]
        structured["StructuredOutputError"]
    end

    subgraph External["External Systems"]
        git["Git (subprocess)"]
        azure["Azure OpenAI"]
        runner_proc["User Runner (subprocess)"]
        evaluator_proc["User Evaluator (subprocess)"]
        plugin["Target Plugin"]
    end

    optimize --> runloop
    evaluate --> registry
    scaffold_check --> registry
    apply --> gitops
    status --> exphistory

    runloop --> gitops
    runloop --> exphistory
    runloop --> envelope
    runloop --> secrets
    runloop --> progress
    runloop -->|"builds IterationInput\n(threads prior_terminal)"| ep_exec

    pp_exec --> roleloop
    pp_exec --> precheck
    ep_exec --> roleloop
    se_exec --> roleloop
    fe_exec --> roleloop

    ep_exec --> ep_agent
    pp_exec --> pp_agent
    pp_exec -. via adapter.proposer_check .-> crit_agent
    run_exec --> cli_sub
    router_exec --> cli_sub
    eval_exec --> cli_sub
    se_exec --> se_agent
    fe_exec --> fe_agent

    ep_agent --> hist
    pp_agent --> surfr
    pp_agent --> pw
    pp_agent --> pv
    crit_agent --> dr
    fe_agent --> hist
    se_agent --> hist

    hist --> gitops
    pv --> precheck
    cli_sub --> runner_proc
    cli_sub --> evaluator_proc
    runner_proc --> plugin

    gitops --> git
    crit_agent --> classified
    classified --> azure
    classified --> transient
    classified --> structured

    base_adapter -.->|implements| protocol
    cli_sub -.->|extends| base_adapter
    registry -.->|discovers| protocol
    base_adapter -.->|role_runner(role) default| default_runner
    default_runner -.->|adapts| skillspec
    default_runner -.->|implements| runner_proto
    pp_exec --> default_runner
    ep_exec --> default_runner
    se_exec --> default_runner
    fe_exec --> default_runner
    default_runner --> classified
    runloop --> manifest
    runloop --> policy
    exphistory --> exprec
    exphistory --> envelope
    cli_sub --> evalres
    cli_sub --> runout
    se_agent --> agentmodels
    fe_agent --> agentmodels
    ep_agent --> agentmodels
    pp_agent --> agentmodels
    runloop --> envmodels
```

---

## Layer Responsibilities

### CLI (`src/clo/cli/`)

Thin Typer commands. Each command loads the manifest/policy, delegates to core or adapter functions, and prints structured output. All commands support `--output json`. The CLI never contains business logic. Output contract: exit 0 = success with the bare typed result as JSON on stdout; non-zero exit = a `CLIError` (`code`, `message`, optional `details`) as JSON on stderr; exit code 2 is reserved for halts (transient infrastructure burnout and Role halts). `CLIError` is declared in `src/clo/models/cli.py`.

**`clo apply` outcomes.** Three outcomes, each readable from the exit status and the output. *Applied*: exit 0 and `{"applied": true, "experiment", "commit", "branch", "primary_metric", "baseline_score", "primary_after", "written": [...], "deleted": [...]}`. *Nothing improved*: exit 0 and `{"applied": false, "reason": "no_improvement", "branch", "primary_metric", "baseline_score", "best_experiment", "best_score", "detail"}` with `best_experiment` and `best_score` `null` when no experiment has a feasible comparable score, and `detail` the one-line reason (it names the infeasible experiments when a comparable success was withheld for not passing every constraint, and says so when the baseline is infeasible; the text output prints it after the standard line in either case); the working tree is byte-identical and the text output says `No experiment improved on the baseline`. *Refused or failed*: the `CLIError` path, exit 1. `NO_BASELINE_RECORD` is the refusal for a run branch created before the baseline record (its message tells the engineer the branch has no recorded baseline, so strict improvement cannot be established). `NO_EXPERIMENTS` (no run branch locally or remote-tracking) and `APPLY_FAILED` keep their codes. `NO_BEST` is retired: absence of an improvement is not an error.

**Abandoned diagnostic output.** `clo show <exp>` on an abandoned marker prints, from the marker alone: `Experiment`, `Outcome: abandoned`, `Stage: <abandon_stage>`, `Reason: <CLO-Abandoned reason>`, `Measured parent: <commit sha> (score <primary_before>)` (the sha is printed in full so it can be passed to Git; `Measured parent: not recorded` for a marker written before the diagnostic), and one `Detail:` line built from counts only (proposer attempts and objections by severity; repair attempts; schema retry count). It prints no objection text, model output, diagnosis or diff, for old markers as well, whose stored content is not read back. With `--output json` the object is the `ExperimentRecord` dump plus `diff`; the added keys are `abandon_stage` and `measured_parent`, `primary_metric` and `primary_before` hold the measured parent's score, and `abandon_envelope` is the released envelope. `clo history` prints `[!] <exp>: abandoned at <stage> (<reason>), measured parent <sha7> (<score>) — <detail>` (`measured parent not recorded` for an old marker); its JSON is a list of the same record dump. The `RunResult` printed by `clo optimize --output json` carries the same released records. Old markers stay readable: a marker without `CLO-Measured-Parent` parses with `measured_parent` `None` (JSON `null`) and its stage derived from its reason, and an envelope field the released form lacks takes its default.

**Run start.** `clo optimize` starts a new run from a committed surface and never from the engineer's uncommitted edits.
- *Dirty surface.* Before anything else, a start (new or continued) refuses when a declared `manifest.surface` path has uncommitted changes (modified, staged or deleted tracked files, and untracked files Git does not ignore). The refusal is `DIRTY_SURFACE` (exit 1) and its `details` carry `paths`, the sorted repo-relative paths; nothing is measured or committed. Edits outside the surface and ignored files do not count.
- *`--from <rev>`.* A new run starts from the surface as it is at `<rev>` (default `HEAD`): the starting tree is `HEAD`'s tree with every declared surface path replaced by its state at `<rev>`, files `<rev>` lacks removed and files it adds added. A `<rev>` that names no commit is `INVALID_REV` (exit 1).
- *`--policy <file>`.* A new run takes its policy from this file instead of `clo/policy.yaml`. The baseline is measured under it, and its bytes are stored as `clo/policy.yaml` in the baseline commit's tree, so every candidate worktree, created from the measured parent, carries the policy the run began with.
- *`RUN_EXISTS`.* `--from` and `--policy` apply only to a new run. Given with a run id whose experiment branch already exists, the command exits 1 with `RUN_EXISTS` and changes nothing; continue such a run without them.
- *Baseline measurement.* The baseline is measured in a worktree `.clo-worktrees/wt-<run-id>-baseline` created at the starting tree and removed before the first iteration, so the engineer's checkout is neither read for the surface nor written. A start discards a leftover baseline worktree of its own run id, as it does leftover candidate worktrees. The baseline's output directory is `clo/output/<run-id>/baseline`.
- *Recorded start.* The baseline commit's parent is `HEAD`; its tree is the starting tree plus the policy snapshot. It carries `CLO-From: <sha>`, the full commit `--from` resolved to (`HEAD` when the flag is absent), beside the baseline trailers.

**Reading a named run.** `clo history` and `clo show` accept `--run <run-id>` and default to the latest run without it. The run is found among local `clo/experiments/*` heads and remote-tracking refs (see Git-Backed Experiment Lineage), so a clone that only tracks a run reads it. An unknown run id is `RUN_NOT_FOUND` (exit 1, message `Run not found: <run-id>`). `clo show --run` looks up the experiment within that run, and `NOT_FOUND` names an experiment the run lacks. A run that is still executing reads whole: each experiment or marker is recorded by one atomic ref update, so a read between iterations lists exactly the completed experiments, each as a complete record, and never a partial one.

**Interrupt.** `clo optimize` exits with status 130 when interrupted (Ctrl-C) and writes `Interrupted: the current iteration was discarded and nothing was recorded for it. Continue with: clo optimize --run-id <run-id>` to stderr; with `--output json` stderr carries a `CLIError` with `code: interrupted` and the same message. The command generates the run id up front when none is given so the message can name it. Exit 2 stays reserved for halts, and an interrupt is neither a halt nor an abandon: `RunResult` is not produced.

| Command file | Subcommand |
|---|---|
| `init_cmd.py` | `clo init` |
| `scaffold_cmd.py` | `clo scaffold` |
| `scaffold_check_cmd.py` | `clo scaffold-check` |
| `evaluate_cmd.py` | `clo evaluate` |
| `optimize_cmd.py` | `clo optimize` |
| `apply_cmd.py` | `clo apply` |
| `status_cmd.py` | `clo status` |
| `history_cmd.py` | `clo history` |
| `show_cmd.py` | `clo show` |

### Models (`src/clo/models/`)

Pydantic v2 data models shared across all layers. No behavior, no imports from other `clo` modules.

| Model module | Contents |
|---|---|
| `manifest.py` | `Manifest` — plugin identity, runtime, contracts, optimization surface, secrets, platform config |
| `policy.py` | `Policy`, `ObjectiveConfig`, `StopConditions`, `SurfaceConstraints`, `SecretsPolicy`, `OptimizerConfig` |
| `experiment.py` | `ExperimentRecord` and `BaselineRecord` — immutable records parsed from git commit trailers; `outcome: success \| revise \| abandoned`. Both carry `constraints` and `evidence_ref` and a `feasible` property (see Git-Backed Experiment Lineage). An abandoned record also carries `abandon_stage` and `measured_parent` (the parent's commit sha, `None` when the marker predates the diagnostic); its `primary_metric` and `primary_before` are the measured parent's score. |
| `evaluation.py` | `EvaluationResult` (metrics, `constraints`, `evidence_ref`, adapter-private `details`), `ConstraintStatus`, `RunnerOutput`, `ExecutionConfig`, `ValidationError` |
| `agents.py` | `FailureAnalysis`, `SuccessAnalysis`, `ExperimentPlan`, `ProposerResult` |
| `abandon_envelope.py` | `AbandonedEnvelope` discriminated union: `ProposerCheckBurnoutPayload \| RepairBurnoutPayload \| RoleMalformedPayload`, and the `AbandonStage` literal (`plan \| propose \| check \| evaluate_success \| evaluate_failure \| repair`). `ProposerCheckBurnoutPayload` gains `objection_counts` (severity to count) so the released form keeps the shape of the objections without their text. |
| `role_spec.py` | `RoleSpec` — declarative description of an LLM-mediated workflow Role (response shape, skills builder, prompt builder, Check stages, schema-burnout policy). Pydantic invariants enforce `checks` ↔ `check_burnout_envelope`. |
| `cli.py` | `CLIError` |

### Core (`src/clo/core/`)

Deterministic orchestration. No `agents/`, `skills/`, or `workflow/` imports.

- **`run_loop.py`** — Outer loop driver. Derives run state from git history, checks stop conditions, creates worktrees, invokes the iteration workflow, builds an `ExperimentRecord` from the workflow's terminal, commits the result (or writes the abandoned marker with the released diagnostic and the measured parent). An interrupt is not a terminal: the loop discards the attempt's output and re-raises, and a start discards the stale attempts of its own run id (see Candidate Isolation). Threads `prior_terminal: IterationTerminal | None` through every `IterationInput`: the prior iteration's `SuccessEvalOutput | FailureEvalOutput | AbandonSignal`, or `None` on the first iteration. Memory writes are not a run-loop concern (ADR-0008).
- **`git_ops.py`** — All git calls: branch refs, worktree lifecycle, the evaluated-surface snapshot, plumbing commits with CLO trailers (ADR-0012), raw commit retrieval, and the Check-stage diff helpers.
- **`experiment_history.py`** — Pure parsing and derivation logic. Parses commit messages into `ExperimentRecord`s and the baseline record into a `BaselineRecord`, derives best experiment from history (filtering abandoned commits out of selection), derives the measured parent (commit and score; `derive_measured_parent_score` is its score), computes stall count. No I/O. Parsing an abandoned marker releases its envelope (`release_envelope`) and fills `abandon_stage` from the reason, so markers written before the diagnostic read the same way.
- **`abandon_envelope.py`** — Codec for the abandoned-iteration commit body: writes the released `AbandonedEnvelope` as a fenced JSON block (`clo-abandon-envelope`) and parses it back, and owns the two pure projections `release_envelope(envelope)` (drops model text, see Git-Backed Experiment Lineage) and `abandon_stage(reason)`. The `CLO-Abandoned: <reason>` trailer lives alongside for cheap routing.
- **`role_loop.py`** — Generic agent + retry-with-Feedback state machine shared by every LLM role. Returns `RolePassed | RoleSchemaBurnout | RoleCheckBurnout`. Schema-only roles register `checks=()`; the proposer executor registers its two Check stages (framework-floor mechanical pre-check + adapter umbrella critic) directly at the call site — there is no separate proposer loop module.
- **`role_spec.py`** — Uniform driver for `RoleSpec`-described Roles. `drive_role(spec, msg, ctx)` resolves the runner via `adapter.role_runner(spec.role)`, builds skills + dynamic prompt, runs `run_role_loop`, and maps the outcome to `T | AbandonSignal` — except `schema_burnout="halt"`, which raises `RoleHalt`. The exception lives here; the run loop catches it alongside `TransientCallError`.
- **`proposer_precheck.py`** — Surface compliance and syntax checks (`check_surface_compliance`, `check_syntax`). Used both by the proposer Role's framework-floor check stage and by the `patch_validator` skill that the proposer agent calls inline.
- **`plugin_context.py`** — Loads manifest/policy from disk, resolves plugin paths, finds experiment branches. Used by CLI commands and the run loop.
- **`secrets.py`** — Loads env vars, scopes secrets for plugin subprocess, redacts in logs.
- **`progress.py`** — Emits structured progress events to stderr.

### Workflow (`src/clo/workflow/`)

A single-iteration graph built by `build_iteration_workflow()`. We model the iteration as a directed graph of `@executor` async functions joined by typed dataclass edges; Microsoft's `agent_framework` ships `WorkflowBuilder` for graph construction, `WorkflowContext` for per-execution state and terminal output, and `Skill` / `SkillsProvider` / `ContextProvider` for the agent-side tool and prompt-context surfaces. Seven executors are connected by typed dataclass messages; terminal executors yield an `IterationTerminal` (`SuccessEvalOutput | FailureEvalOutput | AbandonSignal`) directly to the outer loop via `WorkflowContext.yield_output`:

```
IterationInput → [① experiment_planner] → PlanResult ─────────► [② patch_proposer]
                                                                      │
                                              ProposerOutput ─────────┘
                                              (Check stage runs INLINE here:
                                               agent + mechanical + adapter.proposer_precheck
                                               + adapter.proposer_check, all sharing one
                                               proposer_check_retry_cap)
                                                                      │
                                              [③ runner] → RunOutput → [④ result_router]
                                                                              │
                                                  ┌───────────────────────────┴───────────┐
                                                  │ comparable                            │ ¬comparable
                                                  ▼                                       ▼
                                              [⑤ evaluation] → EvalOutput            [⑦ failure_evaluator]
                                                  │                                       │
                                                  ▼                                       ├── repair → RepairRequest → ②
                                              [⑥ success_evaluator]                       └── revise → yield FailureEvalOutput
                                                  │                                          burnout → yield AbandonSignal
                                                  ▼
                                              yield SuccessEvalOutput / AbandonSignal
```

Any LLM role can short-circuit by yielding an `AbandonSignal` when its schema-retry budget burns out (`schema_burnout="abandon"` Roles) or when the proposer's Check budget is exhausted. The run loop receives the terminal, builds the `ExperimentRecord`, and commits (success / revise / abandoned). Per ADR-0008 the next iteration's `IterationInput.prior_terminal` carries this iteration's terminal, which the planner's prompt builder renders inline for orientation; the planner's full recall channel is the `history_explorer` skill.

Every LLM-mediated executor drives a `RoleSpec` through `drive_role` (`core/role_spec.py`); the four specs (`PLANNER_SPEC`, `PROPOSER_SPEC`, `SUCCESS_EVAL_SPEC`, `FAILURE_EVAL_SPEC`) live in `workflow/role_specs.py`. Two executor shapes:

* **Trivial executors** — `experiment_planner` and `success_evaluator`. The body is a one-liner over `run_role_executor(SPEC, msg, ctx, iteration_ctx)` (defined in `workflow/executors.py`), which calls `drive_role` and either forwards the parsed value over `WorkflowContext.send_message` (planner) or yields the terminal directly via `WorkflowContext.yield_output` (success_evaluator).
* **Divergent executors** — `patch_proposer` and `failure_evaluator`. They call `drive_role` directly because they own workflow-state-aware routing on top of the parsed Role value. The proposer dispatches between `ProposerOutput` (Check passed) sent to the runner and `AbandonSignal` (schema or Check burnout) yielded as a terminal. The failure_evaluator dispatches between `RepairRequest` (sent back to the proposer for another attempt), `FailureEvalOutput` (revise — yielded as a terminal), and an inline `AbandonSignal(RepairBurnoutPayload)` (yielded) when the workflow-external `repair_attempts_cap` is exhausted. Repair-burnout envelope construction lives in the executor, not on the spec, because the cap is workflow state, not Role state — Role-internal burnout (schema, Check) maps to a spec field; workflow-external burnout (repair attempts, max abandoned iterations) is owned by the executor or the run loop.

Burnout policy:

* `PLANNER_SPEC` → `schema_burnout="halt"`. `drive_role` raises `RoleHalt` past the workflow boundary; operators see a typed payload on `RunResult.halt` and exit code 2 (ADR-0009). The planner has no upstream correction signal, so retrying with similar context only burns budget.
* `PROPOSER_SPEC` → `schema_burnout="abandon"` plus a `checks_builder` that closes the framework-floor mechanical pre-check and `adapter.proposer_check` over the iteration's plan, and a `check_burnout_envelope` that constructs `ProposerCheckBurnoutPayload`. Schema burnout abandons with `RoleMalformedPayload`; Check burnout abandons with `ProposerCheckBurnoutPayload`. The proposer's adapter-side critic LLM (`adapter.proposer_check`) is exempt from chain-halt — a `TransientCallError` raised inside the spec's adapter-stage closure becomes Feedback prose for the next attempt.
* `SUCCESS_EVAL_SPEC`, `FAILURE_EVAL_SPEC` → `schema_burnout="abandon"`. Emit `AbandonSignal(RoleMalformedPayload)` carrying the role's malformed-reason discriminator.

The four Roles at a glance:

| Role | Output type | Skills | `schema_burnout` | Has Checks? | Burnout envelope |
|---|---|---|---|---|---|
| `experiment_planner` | `ExperimentPlan` | `history_explorer` | `halt` | no | — (raises `RoleHalt`) |
| `patch_proposer` | `ProposerResult` | `surface_reader`, `patch_writer`, `patch_validator` | `abandon` | yes (mechanical floor + `adapter.proposer_check`) | `RoleMalformedPayload` (schema) / `ProposerCheckBurnoutPayload` (Check) |
| `success_evaluator` | `SuccessAnalysis` | `history_explorer` | `abandon` | no | `RoleMalformedPayload(success_evaluator_malformed)` |
| `failure_evaluator` | `FailureAnalysis` | `history_explorer` | `abandon` | no | `RoleMalformedPayload(failure_evaluator_malformed)` |

The `FAILURE_EVAL_SPEC.prompt_builder` consumes a `FailureEvalInput` carrier (defined in `clo.messages`) so the spec stays a pure function of `(role, msg, ctx)` — the executor packs the router output, the plan, and the repair history into the carrier before calling `drive_role`. Per-attempt context for the proposer (repair direction, prior repair attempts, adapter-supplied per-Role provider) flows in via `extra_provider_text` on the `drive_role` call so the spec's `prompt_builder` only sees the plan.

Every Role spec routes its `prompt_builder` through `agents.prompts.build_dynamic_prompt(role, msg, iteration_ctx)` — a single dispatcher that fans out by role identifier to the per-Role builder helpers. The four Roles converge on one call shape and one dispatch site rather than each spec re-binding its own closure.

Constant-for-the-iteration state lives in `IterationContext` via the `WorkflowContext` state bag (single instance per iteration, retrieved by `get_iteration_context`). The first executor stores it; every subsequent executor and adapter hook reads it. Adapter hooks receive `IterationContext` directly as their context argument — there is no narrower `RunContext` wrapper.

The `IterationContext` shape (frozen dataclass in `clo.messages`):

| Field | Type | Notes |
|---|---|---|
| `repo_path` | `Path` | Plugin repo root. |
| `worktree_path` | `Path` | The isolated worktree this iteration writes into. |
| `manifest` | `Manifest` | Plugin identity + surface declaration. |
| `policy` | `Policy` | Run configuration including stop conditions and `optimizer.deployment`. |
| `adapter` | `PlatformAdapter` | The resolved adapter instance. |
| `history` | `list[ExperimentRecord]` | All committed experiments on this run's branch. |
| `best_metrics` | `dict[str, float]` | Metrics from the current best (success-only). |
| `baseline_eval` | `EvaluationResult` | Baseline metrics. |
| `run_id` / `experiment_id` / `baseline_ref` | `str` | Lineage identifiers. |
| `output_dir` | `Path \| None` | Plugin-rooted artifact dir (survives worktree teardown). |
| `repair_attempts` | `int` | In-iteration repair-loop counter. |
| `prior_terminal` | `IterationTerminal \| None` | Previous iteration's terminal (`None` on first iteration). The planner's dynamic prompt renders it inline as a "Previous iteration outcome" section; full lineage is queried through the `history_explorer` skill (ADR-0008). |

The outer loop in `run_loop.py` invokes this workflow repeatedly until a stop condition is met or a `TransientCallError` halts the chain.

### Role runner (`src/clo/role_runner.py`)

Top-level peer to `clo/llm.py`. Owns the seam established by ADR-0006: "given an instructions string, dynamic prompt, skill set, and response shape, produce a parsed pydantic value." Three concepts live here:

- **`SkillSpec`** — framework-owned protocol that crosses the seam. Pydantic `model_validator` enforces exclusivity between Shape 1 (optimus-executed: carries `invoke`) and Shape 2 (harness-executed: carries `harness_alias`). The skill modules (`patch_validator`, `surface_reader`, `patch_writer`, `history_explorer`, `diff_reader`) emit `SkillSpec` lists via `skills/_helper.py:build_skill()`; `DefaultRoleRunner` reconstitutes an `agent_framework.Skill` from them internally.
- **`RoleRunner`** Protocol — declares `supported_harness_aliases: set[str]` and `run_role(instructions, dynamic_prompt, skills, response_format, ctx) -> T`.
- **`DefaultRoleRunner`** — the concrete runner shipped by the framework. Wraps `agent_framework.Agent` and owns its own bounded **schema retry** for `response_format` (`policy.stop_conditions.schema_retry_cap`); on exhaustion it raises `StructuredOutputError`, which the framework re-emits as `CLO-Abandoned: <role>_malformed`. Check retry stays framework-side in `core/role_loop.py`. Internally `run_role` is a thin shell over `typed_call` (below) — it pulls caps and `deployment` off `IterationContext` and delegates the actual call mechanics.
- **`typed_call`** — the framework's reusable call primitive: `instructions + prompt + response_format + caps → parsed pydantic value`. Schema retry plus transient classification, **without any chain-level semantics** — no `RoleSpec`, `AbandonSignal`, `RoleHalt`, Check stages, or abandon envelopes. Adapters use it for internal LLM calls that need the same retry/exception patterns as Roles but are *not* Roles (e.g. a vision-model output analyzer inside an adapter's deterministic plugin evaluator). Raises `StructuredOutputError` on schema-retry exhaustion and `TransientCallError` on transient exhaustion; the caller decides what those mean. Telemetry / cost / wire-level trust hooks attach to `classified_run` (the single LLM call site), so additions there flow through `typed_call` automatically.

`adapter.role_runner(role) -> RoleRunner` is on the `PlatformAdapter` protocol; `BasePlatformAdapter` returns `DefaultRoleRunner` from a lazy per-role cache (`_runner_cache: dict[AgentRole, RoleRunner]`). The framework calls it once per Role at chain start. After resolution, the framework reconciles each Role's declared skills against `runner.supported_harness_aliases` — Shape-2 specs whose alias is unsupported are dropped via a `ProgressEvent("skill_reconciliation", …)`.

Tests mock at `clo.role_runner.get_openai_client` via the shared `tests/conftest.py` fixture (ADR-0003).

### Agents (`src/clo/agents/`)

Four modules, none of them per-Role wrappers:

| Module | Purpose |
|---|---|
| `factory.py` | `create_agent()` — the single non-Role agent factory. Used only by `proposer_critic`; workflow Roles go through `DefaultRoleRunner`. |
| `proposer_critic.py` | Adversarial advisory critic invoked by adapters from inside `adapter.proposer_check`. Returns free prose delivered verbatim as the proposer's next-attempt Feedback. Intentionally not a workflow Role (per ADR-0006); constructs through `_build_agent` in `factory.py`. Skill: `diff_reader`. |
| `prompts.py` | Per-role dynamic-prompt builders + format helpers (`build_*_prompt`, `format_eval_details`, `format_proposer_feedback`). Pre-merged with the trigger framework-side before the runner sees them. |
| `context.py` | `IterationContextProvider` and `CompositeContextProvider`. |

The four workflow Roles (`experiment_planner`, `patch_proposer`, `success_evaluator`, `failure_evaluator`) are role *identifiers*, not modules — they live in `AgentRole` and flow through `DefaultRoleRunner`. Role-to-skill wiring:

| Role | Skills |
|---|---|
| `experiment_planner` | `history_explorer` |
| `patch_proposer` | `surface_reader`, `patch_writer`, `patch_validator` |
| `success_evaluator` | `history_explorer` |
| `failure_evaluator` | `history_explorer` |

System prompts live in `src/clo/prompts/*.md` and are loaded via `importlib.resources`. Per-role user templates (`*_user.md`) are formatted with dynamic per-iteration context by `agents/prompts.py` builders.

### Skills (`src/clo/skills/`)

Agent Framework `Skill` objects with `@skill.script()` methods exposed as LLM tools. Skills are built per-iteration via factory functions that close over context (worktree path, manifest, policy, branch) per ADR-0004.

| Skill | Scripts | Consumers |
|---|---|---|
| `history_explorer` | `search_experiments`, `get_experiment_details`, `get_metrics_trend`, `get_best_experiment` | planner, success/failure evaluator |
| `surface_reader` | `list_surfaces`, `read_file`, `read_directory` | patch_proposer |
| `patch_writer` | `write_file` | patch_proposer |
| `patch_validator` | `validate_syntax`, `validate_surface_compliance`, `diff_summary` | patch_proposer |
| `diff_reader` | `read_diff`, `list_changed_files` | proposer_critic (adapter-side) |

### Adapters (`src/clo/adapters/`)

`PlatformAdapter` protocol — adapters integrate platform-specific behaviour without forking the optimizer. The layer splits two concerns explicitly:

- **`BasePlatformAdapter`** (`base_adapter.py`) — abstract base every concrete adapter subclasses. Supplies concrete no-op defaults for the advisory hooks (`prompt_fragment`, `context_provider`, `proposer_precheck`, `proposer_check`, `post_process`); declares the four execution-contract methods (`run`, `evaluate`, `scaffold_check`, `has_comparable_output`) `@abstractmethod`. External adapters inherit "pay only for what you use" — a forgotten override fails at class-definition time, and new advisory hooks added to the framework pick up sensible defaults automatically. The default `role_runner(role)` returns a `DefaultRoleRunner` for every role including `experiment_planner` — no special-case wrapping (ADR-0008). The planner's research context arrives through tools/skills and the inline `prior_terminal` rendering in its dynamic prompt. Adapters that need durable cross-iteration state override `role_runner` for the planner and own that work themselves.
- **`CLISubprocessAdapter`** (`cli_subprocess.py`) — the framework's built-in concrete adapter, used by `examples/invoice-extractor/` and any plugin generated by `clo scaffold`. Implements the two-script plugin contract (`clo/runner.py` + `clo/evaluator.py`) and owns subprocess plumbing for `run` / `evaluate` / `scaffold_check` directly. `has_comparable_output` here is `output.exit_code == 0` — a CLI-subprocess concept, not a framework concept.

Adapter discovery is via `registry.py` using `manifest.platform`: a `pkg.mod:Class` string is an explicit import path; a bare name is looked up in the `clo.platforms` entry-point group; unset resolves to `CLISubprocessAdapter`. Every command that needs an adapter (`optimize`, `scaffold-check`, `evaluate`) goes through `load_adapter(manifest, policy)`; nothing instantiates `CLISubprocessAdapter` directly.

Hook surface (every hook receives `IterationContext` directly when it needs context):

| Hook | Purpose |
|---|---|
| `prompt_fragment(role)` | Per-role prompt addendum appended to the system prompt. |
| `context_provider(role, ctx, msg)` | Unified per-role context-provider hook. Adapters dispatch on `role` and the typed `msg` (one of `IterationInput`, `PlanResult`, `RepairRequest`, `EvalOutput`, `RouterOutput`, `FailureEvalInput`) and return an optional `ContextProvider`. |
| `scaffold_check(plugin_dir, manifest)` | Static plugin-scaffold check — file existence, basic shape. Run by `clo scaffold-check`. |
| `proposer_precheck(diff_text, ctx)` | Adapter mechanical objections on the unified diff. Runs after the framework-floor checks; the floor is non-suppressible. |
| `proposer_check(diff_text, ctx, plan, prior_failed_attempts)` | Umbrella Check-stage hook. Returns `None` (pass) or a free-prose Feedback string. Adapters typically wrap the `proposer_critic` agent here. |
| `run(plugin_dir, manifest, config)` | Execute the plugin and return `RunnerOutput` with captured stdout/stderr. |
| `has_comparable_output(output)` | Decide success vs failure routing. |
| `describe_runner_output(output)` | Render the platform-specific portion of the failure-evaluator prompt. CLISubprocessAdapter renders `exit_code`/stdout/stderr; the BasePlatformAdapter default renders stdout/stderr + an artifacts summary for adapters whose `RunnerOutput` has no meaningful exit code. |
| `evaluate(output, plugin_dir, manifest)` | Compute `EvaluationResult` from runner output. |
| `role_runner(role)` | Return the `RoleRunner` for this role. `BasePlatformAdapter` default returns `DefaultRoleRunner` from a lazy per-role cache. Called once per Role at chain start. |
| `post_process(role, ctx, agent_output)` | Transform a role's structured output before it crosses the executor boundary. Default = identity. Adapters dispatch on `role` for selective behaviour. |

### LLM (`src/clo/llm.py`)

Client factory: Azure OpenAI via `DefaultAzureCredential` + `AZURE_AI_PROJECT_ENDPOINT` when that variable is set; otherwise an OpenAI-compatible endpoint via `OPENAI_BASE_URL` + `OPENAI_API_KEY`, with the deployment name used as the model name. Azure wins when both are set. An adapter can address a different endpoint per call by passing a `clo.role_runner.Endpoint(base_url, api_key)` (defined in `clo.llm`, re-exported for adapters) to `typed_call`; it overrides the environment for that call, which is how one process splits frontier and local traffic. Framework-side, `create_proposer_critic` and `create_agent` accept the same `endpoint`. Workflow Roles and `Policy` do not select endpoints; they follow the environment. Every `agent.run` site — `DefaultRoleRunner` per attempt and the adapter-side `proposer_critic` — goes through `classified_run(agent, prompt, response_format, transient_retry_cap)`, which:

- Retries `TransientCallError`-class failures (network, transport timeout, 5xx, auth, rate-limit, content-filter) with exponential backoff up to the configured cap. Content-filter is a one-shot transient — no retry, since the same prompt will fail the same way.
- Re-raises `StructuredOutputError` for malformed structured output (Pydantic validation, JSON parse, empty content). For Roles, `DefaultRoleRunner` catches this inside its bounded schema-retry loop and re-raises on burnout; the framework's `core/role_loop.py` re-emits as `<role>_malformed`. The adapter-side critic's malformed output flows back as Feedback prose.
- Returns `(raw_response, parsed_value)`. Cost observability is a runner-side / adapter-side concern (per ADR-0006); the framework does not aggregate token usage or enforce USD budgets.

### Layer Boundaries

Enforced by `tests/test_layer_boundaries.py` — a violation fails CI:

| Layer | May import from | Must NOT import from |
|---|---|---|
| `models/` | stdlib, third-party only | any `clo.*` |
| `core/` | `models/`, `llm`, `role_runner` | `agents/`, `skills/`, `workflow/`, `cli/` |
| `adapters/` | `models/`, `role_runner` | `agents/`, `skills/`, `workflow/`, `cli/` |
| `skills/` | `models/`, `core/` | `agents/`, `workflow/`, `cli/` |
| `agents/` | `models/`, `core/`, `skills/`, `llm`, `role_runner` | `workflow/`, `cli/` |
| `role_runner` | `models/`, `core/`, `skills/`, `llm` | `agents/`, `workflow/`, `cli/` |
| `workflow/` | everything except `cli/` | `cli/` |
| `cli/` | anything | — |

Two consequences worth calling out: `core/` cannot reach into `agents/` or `skills/`, so the role loop must accept a `RoleRunner` from outside (the seam in ADR-0006); and `adapters/` cannot import `agents/`, so adapter-side LLM calls go through `clo.role_runner.typed_call` rather than `agents/factory.py`.

---

## Architecture Decision Records

Inline citations above point at these ADRs in `docs/adr/`. Quick map for triage:

| ADR | Topic |
|---|---|
| 0001 | Workflow graph as the canonical orchestrator (Agent Framework, not ad-hoc async). |
| 0002 | Split `git_ops` (subprocess plumbing) from `experiment_history` (pure parsing). |
| 0003 | Tests mock at the LLM boundary (`clo.role_runner.get_openai_client`). |
| 0004 | Skills receive pre-built per-iteration context via factory functions. |
| 0005 | Patch validation owned by the proposer skill, not a peer validator role. |
| 0006 | Role execution as a seam — `RoleRunner` Protocol + `SkillSpec`. |
| 0007 | No patch artifact; the proposer edits the worktree directly. |
| 0008 | Memory file format is an adapter concern; framework holds no opinion. |
| 0009 | Planner schema burnout halts the chain (no upstream correction signal). |
| 0010 | Workflow yields typed `IterationTerminal`s; the run loop owns commit shape. |
| 0011 | Framework provides primitives, not policy (no role-slot inflation). |
| 0012 | The experiment commit records the evaluated tree; baseline record; plumbing commits. |

---

## Optimization Loop

```mermaid
flowchart TD
    Start([clo optimize]) --> LoadConfig[Load manifest + policy + secrets]
    LoadConfig --> Dirty{"Surface clean?"}
    Dirty -->|No| Refuse["DIRTY_SURFACE\nnothing measured"]
    Dirty -->|Yes| Baseline["Run baseline evaluation in\nwt-{run-id}-baseline at the starting tree\nadapter.run() + adapter.evaluate()"]
    Baseline --> RecordBaseline["Remove the baseline worktree; record the baseline\nas the first commit on clo/experiments/{run-id}\n(CLO-From + policy snapshot)"]
    RecordBaseline --> CheckStop{Stop condition met?}

    CheckStop -->|No| CreateWT["Create git worktree\n.clo-worktrees/{exp-id}"]
    CreateWT --> BuildInput["Build IterationInput\n(history, best metrics, prior_terminal)"]
    BuildInput --> RunWF["Run iteration workflow"]

    subgraph Workflow["Single Iteration (Agent Framework)"]
        direction TB
        EP["① Experiment Planner\n(prior_terminal rendered in prompt)\n+ schema-retry loop"]
        PP["② Patch Proposer Role\nagent + retry + inline Check\n(framework floor + adapter.proposer_precheck + adapter.proposer_check)"]
        RUN["③ Runner\nadapter.run()"]
        ROUTER{"④ Result Router\nhas_comparable_output?"}
        EVAL["⑤ Plugin Evaluator\nadapter.evaluate()"]
        SE["⑥ Success Evaluator\nschema-retry loop"]
        FE["⑦ Failure Evaluator\nschema-retry loop"]

        EP --> PP --> RUN --> ROUTER
        ROUTER -->|comparable| EVAL --> SE
        ROUTER -->|not comparable| FE
        FE -->|repair| PP
    end

    RunWF --> Workflow

    SE -->|"yield SuccessEvalOutput"| Commit["Commit experiment\nwith CLO-Outcome trailer"]
    FE -->|"yield FailureEvalOutput (revise)"| Commit
    Commit --> CleanWT["Remove worktree"]
    CleanWT --> CheckStop

    PP -. proposer_check_burnout .-> AbandonCommit
    PP -. proposer_malformed .-> AbandonCommit
    SE -. success_evaluator_malformed .-> AbandonCommit
    FE -. repair_burnout .-> AbandonCommit
    FE -. failure_evaluator_malformed .-> AbandonCommit
    AbandonCommit["Abandoned marker\nreleased diagnostic\n+ CLO-Abandoned / CLO-Measured-Parent"] --> CleanWT

    EP -. planner_malformed .-> Halt
    Workflow -. "Ctrl-C" .-> Discard["Interrupt: discard attempt\nnothing committed, exit 130"]
    Workflow -. TransientCallError .-> Halt["Halt chain\nexit 2 + structured stderr"]

    CheckStop -->|"max_iterations\ntarget_score\nno_improvement\nmax_abandoned_iterations"| Done([RunResult])
```

---

## Git-Backed Experiment Lineage

Every experiment is a git commit on a dedicated branch. No database, no state file.

```mermaid
gitGraph
    commit id: "main"
    branch clo/experiments/run-20260511-143022
    commit id: "baseline (policy snapshot)"
    commit id: "exp-001: field_f1 0.780→0.812 success"
    commit id: "exp-002: field_f1 0.812→0.846 success ★ best"
    commit id: "exp-003: revise (hypothesis wrong)"
    commit id: "exp-004: abandoned (proposer_check_burnout)"
    commit id: "exp-005: field_f1 0.846→0.839 success"
```

`clo apply` does not merge the branch. It installs exp-002's surface into the engineer's working tree, for the engineer to review and commit.

**Experiment record.** Each completed experiment is one commit whose tree is the starting tree with the declared surface replaced by the snapshot the adapter evaluated, additions and deletions included. Commits are created by plumbing on the run branch ref (ADR-0012); the primary checkout is never switched to the run branch and nothing is staged outside `manifest.surface`, so run output (`clo/output`), traces and unrelated files cannot enter the record. `evaluation_executor` takes the snapshot right after `adapter.evaluate`; the run loop snapshots the worktree again before committing and aborts the run if the two differ.

**Baseline record.** The first commit on the run branch carries the baseline measurement (`CLO-Baseline: measured`, the primary score and the full metrics block). It is not an experiment: `derive_experiment_log` skips it. A restart reads it instead of measuring again. A run branch without it predates this record and cannot be continued. The baseline is measured in a worktree at the starting tree (see Run start), so what is measured is what is recorded: uncommitted surface edits are refused rather than measured. The baseline commit also stores `CLO-From` and a snapshot of the run's policy.

**Reading a run branch.** `find_latest_experiment_branch` considers local `clo/experiments/*` heads and remote-tracking `refs/remotes/<remote>/clo/experiments/*` refs, so a fresh clone with no local branch works. The latest run is the greatest run id (ids embed a timestamp). A local head wins over a remote-tracking ref of the same run id; among remotes `origin` comes first, then alphabetical. `history`, `show` and the search commands share this discovery; `history` and `show` can also select a run by id with `--run`.

**`clo apply` selection and install.** The baseline is a candidate: `derive_apply_target(history, baseline, policy)` in `experiment_history` returns the best feasible comparable `success` experiment under the objective's direction only when its primary score is strictly better than the baseline's, with no `improvement_epsilon`; when the baseline is infeasible, any feasible best is returned whatever its score. A score of `0.0` is compared as a score. A missing baseline record is a refusal, decided before the working tree is touched. Installing makes each declared `manifest.surface` path equal to the winning commit's tree: files are written from the commit, and files under the surface path that are absent from it are deleted unless Git ignores them. File contents, the executable bit and symlinks follow the commit; a working-tree symlink is replaced, never written through, and a file or directory that blocks a path inside the surface is replaced. An install that fails part-way raises `APPLY_FAILED` naming the paths already written and deleted. Nothing outside the surface is read or written, so run output, traces and the engineer's other edits stay. The manifest and policy come from the working tree being applied to.

**Measured parent.** The most recent feasible `success` experiment, or the baseline when there is none. Its tree is the next iteration's starting tree: the candidate worktree is created at the measured parent's commit, so an infeasible result is not carried forward. Its score is the next experiment's `primary_before`, including `0.0`; a comparable regression is carried forward. Revise and abandoned commits are empty commits with their parent's tree. While the branch tip is the measured parent, the tip holds the starting tree and `git show <experiment>` is the history diff against it; after an infeasible experiment the tip does not. The starting-tree rule is provisional.

**Evaluation constraints.** `EvaluationResult` carries `constraints` (a mapping from constraint name to `passed`, `failed` or `unverified`, empty by default) and `evidence_ref` (an opaque single-line adapter pointer, `None` by default) beside `aggregate_metrics`. `details` stays adapter-private: it is not committed to a trailer or shown by `clo` beyond today's output, and nothing added to the result holds prose. A malformed constraint name or `evidence_ref` makes the evaluation invalid at the existing validation seam, so a malformed result is never silently feasible. `ExperimentRecord` and `BaselineRecord` carry the same two fields, and each of the three models has a `feasible` property: true when every status is `passed`, and when there are none. A result without constraints behaves exactly as before.

*Eligibility before score.* An infeasible result (any status other than `passed`, `unverified` included) is a completed, comparable experiment: it is committed with its metrics and statuses, and its outcome is `success` or `revise` as for any result. Feasibility is then checked before score everywhere a score is compared:

- The measured parent is the most recent feasible `success`, else the baseline.
- `derive_best_experiment` considers only feasible `success` experiments, so `target_score` is reached only by a feasible best.
- `derive_apply_target` installs the best feasible experiment when it is strictly better than a feasible baseline, and installs it regardless of score when the baseline is infeasible. Otherwise it returns `NoImprovement`, whose one-line `detail` contains the word "infeasible" exactly when a comparable success or the baseline is infeasible.
- `derive_stall_count` counts an infeasible `success` as a non-improving iteration, like a revise: it increments the stall count and never resets it. A feasible improving result resets it.

*Commit record.* Experiment and baseline commits carry one `CLO-Constraint: <name>=<status>` trailer per constraint, and `CLO-Evidence: <ref>` when `evidence_ref` is set; with neither, no trailer is written. A commit without them parses as having no constraints. A trailer whose status is outside the closed set reads as `unverified`, and one without a name is ignored, so damage never makes a result feasible. `clo history` appends ` [name=status, ...]` to an experiment's line, `clo show` prints `Constraints:` and `Evidence:` lines, and the JSON output carries `constraints` and `evidence_ref` on each record. These renderings live in `cli/constraint_render.py`.

Commit messages carry structured CLO trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Outcome`, `CLO-Primary-Before`, `CLO-Primary-After`) for machine-parseable history queries. Abandoned iterations additionally carry `CLO-Abandoned: <reason>`, `CLO-Primary-Metric`, `CLO-Primary-Before` (the measured parent's score, `N/A` when unknown), `CLO-Measured-Parent: <commit sha>` and a fenced ` ```clo-abandon-envelope ` JSON body whose schema is the discriminated union in `models/abandon_envelope.py`. The "best" experiment is derived at query time from feasible `outcome == "success"` commits — abandoned commits are filtered out of selection, so the parser-level envelope shape never perturbs chain semantics.

**Abandoned marker diagnostic.** An abandoned marker is releasable: it says which experiment stopped, at which stage, why and which measured parent stays in effect, and it holds none of the rejected edit or transcript (ADR-0012). The marker's tree stays the tip's tree. The *stage* is a pure function of the reason (`abandon_stage`): `planner_malformed` is `plan`, `proposer_malformed` is `propose`, `proposer_check_burnout` is `check` (the Check stage), `success_evaluator_malformed` is `evaluate_success`, `failure_evaluator_malformed` is `evaluate_failure`, `repair_burnout` is `repair`; it is not stored separately, so every old marker has one. The *measured parent* is recorded by `CLO-Measured-Parent` (its commit: the latest success experiment's, else the baseline record's) and by `CLO-Primary-Before` with `CLO-Primary-Metric` (its score), the same trailers an experiment commit uses. The envelope body is the *released* form of the payload, produced by `release_envelope` before anything is committed or placed on an `ExperimentRecord`: `ProposerCheckBurnoutPayload` keeps `proposer_attempts` and gains `objection_counts`, with `objections` empty and `llm_prose` empty; `RepairBurnoutPayload` keeps `repair_attempts` and `final_failure.repair_target`, with the diagnosis and directions blank; `RoleMalformedPayload` keeps `reason` and `retry_count`, with `last_raw_output` empty. The unreleased payload still travels in memory (the planner's `prior_terminal` prompt section and the halt payload use it) and never reaches a commit, a record or CLI output. The schema change is additive (`objection_counts` defaults to empty), so markers written before it parse unchanged and are released on read.

**Adapter-private commit-body envelope.** Adapters with rich `EvaluationResult.details` (per-replica scores, platform forensic metadata, etc.) MAY round-trip an opaque payload through a fenced ` ```clo-envelope ` JSON block in the success-commit body, parallel to the `clo-abandon-envelope` block on the abandoned path. Optimus does not parse this block — its schema is adapter-defined and consumed only by the producing adapter (typically by its planner-side context provider on subsequent iterations). The trailer parser tolerates the block's presence: trailers extract correctly and the four prose sections (`Hypothesis` / `Change` / `Result` / `Lesson`) are not polluted, regardless of fence position. If a future need arises for `clo show` to render adapter-specific success metadata, the right shape is an adapter hook (parallel to `describe_runner_output`), not a framework parser.

---

## Candidate Isolation

Each experiment candidate runs in an isolated git worktree:

```
repo/
├── .clo-worktrees/
│   ├── wt-<run-id>-baseline/ ← baseline measurement, removed before the first iteration
│   └── wt-<run-id>-exp-001/  ← isolated copy, detached at the measured parent
│       ├── plugin/       ← agent writes changes here
│       └── clo/
│           └── traces/   ← evaluator dumps traces
├── src/                  ← optimizer code (untouched)
└── clo/                  ← plugin metadata
```

The baseline is measured the same way, in `wt-<run-id>-baseline` rather than in the engineer's checkout; the worktree is removed when the measurement ends, including on failure, before the first iteration begins.

**Interrupt and restart.** An interrupt (`KeyboardInterrupt`, or cancellation of the loop) during an iteration commits nothing: the experiment commit and the marker are each a single compare-and-swap `update-ref`, so an attempt is either recorded whole or not at all, and an interrupt landing after the commit leaves a completed experiment. The loop removes the attempt's worktree (as for any exit) and its output directory `clo/output/<run-id>/<exp-id>`, then re-raises. It never switches the caller's branch: no production code calls `checkout_branch` or `create_branch` (they remain in `git_ops` for fixtures), and a test scans for it. A start discards what an attempt that never reached a commit can leave, including after a kill that ran no cleanup: the registered worktrees `.clo-worktrees/wt-<run-id>-exp-*` and `wt-<run-id>-baseline`, and the output directories `clo/output/<run-id>/exp-*` that no commit names. `cleanup_orphaned_worktrees` still spares the active run id, so the discard is a separate step for the run's own leavings. The next experiment id and its `primary_before` come from the committed history alone, which is why a restart leaves no gap, duplicate or trace. A halt (transient or Role) is unchanged: it returns a `RunResult` with `halt` set and records nothing, and its uncommitted output is discarded at the next start as well.

The Check stage's diff covers the worktree's edits against the iteration's baseline ref, including untracked added files and excluding framework artifacts under `clo/traces/` and `clo/output/`.

The patch proposer agent may **read** any file in the worktree but may only **write** files within the declared optimization surface. Surface compliance is enforced at three layers: the `patch_writer` skill rejects out-of-surface writes before they happen; the `patch_validator` skill lets the agent self-check; and the proposer Role's framework-floor mechanical pre-check validates the final diff before the runner executes. Adapters may add their own diff-shape rules via `proposer_precheck`; they cannot suppress the floor.

---

## Plugin Directory Layout

The framework itself does not mandate a plugin directory layout — the
`PlatformAdapter` chosen for a plugin defines what files exist and where.
The layout below is the **`CLISubprocessAdapter` plugin contract**: the
shape `clo scaffold` generates and what `examples/invoice-extractor/`
follows. Adapters with their own plugin contract ship their own
scaffolder and document their own layout.

```
plugin-root/                       ← CLISubprocessAdapter layout
├── plugin/                     ← actual plugin code
│   ├── run.py                  ← runtime entrypoint
│   ├── prompts/                ← optimization surface
│   ├── config/                 ← optimization surface
│   └── schemas/                ← protected contracts
└── clo/                        ← optimizer metadata
    ├── manifest.json           ← plugin identity + surface declaration
    ├── policy.yaml             ← run configuration
    ├── runner.py               ← executes the plugin, emits RunnerOutput
    ├── evaluator.py            ← reads traces, emits EvaluationResult
    └── traces/                 ← per-experiment evaluator output
```

`clo/manifest.json` and `clo/policy.yaml` are the only files the framework
reads directly (the registry uses `manifest.platform` to resolve the
adapter). Everything else under `clo/` is an adapter convention.

**Framework-imposed path conventions.** Two paths the workflow constructs
unconditionally and passes into `adapter.run()` via `ExecutionConfig` —
adapters inherit these whether they want to or not:

- `policy_path = <worktree>/clo/policy.yaml` — the policy file location is
  framework-driven (`workflow/executors.py`), not adapter-derived; in a run
  started with `--policy` it holds that file's snapshot. Adapters
  that scaffold their own plugin layout MUST keep `policy.yaml` at this
  path. If a future external adapter wants policy elsewhere, this becomes
  an adapter hook.
- `trace_dir = <worktree>/clo/traces/` — worktree-scoped and intentionally
  ephemeral, torn down with the worktree. Distinct from
  `ExecutionConfig.output_dir`, which is plugin-rooted at
  `<plugin>/clo/output/<run-id>/<exp-id>/` and survives teardown so
  `clo history` / `clo show` and adapter-side context providers can read
  prior-iteration artifacts.

---

## Error Handling

| Category | Trigger | Behavior |
|---|---|---|
| **Proposer Check failure** | Mechanical objection (surface / syntax) or adapter-critic feedback inside `proposer_check_retry_cap` | Same retry budget; first non-`None` Feedback wins. On burnout: abandoned marker with `CLO-Abandoned: proposer_check_burnout` (stage `check`) and the released `ProposerCheckBurnoutPayload`: attempt and objection counts, no objection text. |
| **Role schema-burnout (abandon)** | A Role with `schema_burnout="abandon"` (proposer / success_evaluator / failure_evaluator) exhausts `schema_retry_cap` | Abandoned marker with `CLO-Abandoned: <role>_malformed` and the released `RoleMalformedPayload`: `retry_count`, no raw output. |
| **Execution failure** | Runner timeout, non-zero exit, no comparable output | Routed to `failure_evaluator`. Decides: `repair` (back to proposer with `RepairRequest`, ≤ `repair_attempts_cap`) or `revise` (committed with `CLO-Outcome: revise`). |
| **Repair burnout** | Repair attempts exceed `repair_attempts_cap` | Abandoned marker with `CLO-Abandoned: repair_burnout` (stage `repair`) and the released `RepairBurnoutPayload`: `repair_attempts` and the final `repair_target`, no diagnosis. |
| **Transient LLM failure** | Network, 5xx, auth, content-filter, rate-limit, transport timeout — exhausts `transient_retry_cap` retries with backoff | `classified_run` raises `TransientCallError`; the run loop halts the chain with exit code 2 and structured stderr. **Does not** consume `max_abandoned_iterations`. The proposer's adapter-side critic LLM is exempt — a transient there becomes Feedback prose to the next proposer attempt. |
| **Role schema-burnout (halt)** | A Role with `schema_burnout="halt"` (the `experiment_planner` is the canonical example, since it has no upstream correction signal) exhausts its schema-retry budget | `drive_role` raises `RoleHalt`; the run loop catches it alongside `TransientCallError` and surfaces a typed `RoleHalt` payload on `RunResult.halt`. Exit code 2, structured stderr (`code: role_halt`). **Does not** consume `max_abandoned_iterations` — the planner has no upstream correction signal, so retrying with similar context only burns budget (ADR-0009). |
| **Interrupt** | The engineer presses Ctrl-C (`KeyboardInterrupt`) while an iteration runs | Not a halt and not an abandon. The attempt's worktree and output are removed, nothing is committed, the caller's branch and working tree are untouched, and the process exits 130 with an `interrupted` message naming the run id. A restart with the same run id continues from the last completed experiment. |
| **Infrastructure failure** | Git error, disk full, evaluated-snapshot mismatch at commit time | Abort run. Last committed experiment is the recovery point. |

---

## Key Design Principles

1. **Git as state** — experiment history is reconstructed from commit messages. No mutable state files.
2. **Role primitive** — every LLM role is `agent + retry + (optional Check stage)`. The shared state machine lives in `core/role_loop.py`; the proposer wraps it with two Check stages, the rest register `checks=()`. There is no separate validator role.
3. **Edges carry data, state slots are for genuinely-shared values** — repair direction and prior-attempt history travel on the typed `RepairRequest` edge, not on the `WorkflowContext` state bag.
4. **Surface boundary enforcement** — agents can only modify files declared in the manifest's optimization surface (`Manifest.surface`, narrowed by `Policy.surface_constraints`: `allowed_ids` and `allowed_kinds`); the framework-floor mechanical check in `core/proposer_precheck.py` and the `patch_validator` skill both enforce it, and adapters layer on top but cannot suppress the floor.
5. **Failure classification at the LLM boundary** — `TransientCallError` halts the chain (infrastructure problem); `StructuredOutputError` flows through each role's Feedback retry; `max_abandoned_iterations` therefore signals model-output quality only.
6. **Evaluation as business language** — all decisions are grounded in metric movement, not code aesthetics.
7. **Resumable by design** — interrupted runs resume from the last committed experiment. No mid-iteration state; an interrupted attempt leaves no trace in the record.
8. **Platform-agnostic** — the `PlatformAdapter` protocol abstracts plugin execution, prompt addenda, per-role context, and the proposer Check hooks. Adapters contribute domain knowledge without forking the optimizer.

---

## Reserved Interfaces

These names and seams are reserved now so the planned meta-layer (multi-branch
exploration, Knowledge Graph, causal evidence model) can land above optimus
without forcing a breaking change to a frozen v1 interface. v1 defines them but
does not act on them — every one is additive with a sensible default (issue
#55).

| Reservation | Kind | v1 behavior | Meta-layer use |
|---|---|---|---|
| `RunConfig.intent: str \| None` | field | ignored | selects terminal semantics (maximize vs discover vs verify) |
| `RunConfig.parent_ref: str \| None` | field | ignored — a run starts from `--from` (default `HEAD`) | fork a chain from an arbitrary prior experiment commit |
| `derive_best_experiment(..., exclude=)` | parameter | default predicate excludes nothing | retraction filtering backed by `refs/notes/clo-retractions` |
| `CLO-Forked-From` | commit trailer | not written | records the `parent_ref` a forked chain branched from |
| `refs/notes/clo-retractions` | git-notes namespace | unused | overlay marking a committed experiment as retracted (orthogonal to `outcome`, never a 4th outcome value) |
| `intervention`, `variance`, `observables` | `clo-envelope` top-level keys | not parsed | adapter-provided causal metadata; no schema defined or enforced in v1 |

The `outcome` value set is frozen at `{success, revise, abandoned}`. Retraction
is modeled as an orthogonal git-notes overlay, never a fourth `outcome`.

## Non-Goals

Explicit non-goals — things `clo` deliberately does not attempt and which a design review should not flag as gaps:

- **No mutable promotion state.** The "best" experiment is derived from history at query time. There is no `best.json` or `current.txt`.
- **No database.** Experiment history, baselines, and lineage live entirely in git commits.
- **No regression detection across non-surface files.** The optimizer only reasons about files declared in `manifest.surface`. Behavioral regressions in protected files (schemas, contracts) are out of scope by design — surface boundary is a hard constraint.
- **No cost or token-budget enforcement.** Per ADR-0006, observability and budget enforcement are runner-side / adapter-side concerns. The framework does not aggregate token usage or stop runs on USD spend.
- **No parallel iterations within a run.** The outer loop is strictly sequential — each iteration sees the prior iteration's terminal and commit before it begins. Parallelism, if needed, is a multi-run concern handled outside `clo`.
- **No mid-iteration resumability.** Resume granularity is "the last committed experiment." A run interrupted mid-iteration discards that iteration's worktree and output (immediately on an interrupt, and on the next start for anything a kill left behind); it does not attempt to recover partial agent state.
- **No framework memory side-channel.** Per ADR-0008, the planner's research context arrives through tools/skills and the inline `prior_terminal` rendering in its prompt. The framework writes no durable state directory between iterations; adapters that want one own it themselves via a `role_runner` override.
