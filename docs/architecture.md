# Architecture

This document describes the runtime architecture of `clo` — a closed-loop plugin optimizer that autonomously improves LLM-based plugins using Git-backed experiment lineage.

---

## System Overview

`clo optimize` runs an outer loop over iterations. Each iteration opens one experimenter conversation on the Claude Agent SDK, bound to a candidate worktree. The conversation edits files and replies with structured output. The loop owns everything else: the Check stage, the runner, the evaluation, the commit, and the decision to retry, abandon or halt. The adapter supplies the platform-specific parts through the published contract (see Adapters).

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
        iteration["iteration (one conversation per iteration)"]
        conversation["conversation (SDK client, turn bounds)"]
        seams["endpoint / release / audit"]
        scope["permission_scope"]
        precheck["proposer_precheck (Check floor)"]
        gitops["git_ops"]
        exphistory["experiment_history"]
        envelope["abandon_envelope (codec)"]
        plugctx["plugin_context"]
        secrets["secrets"]
        progress["progress"]
    end

    subgraph Adapters["Adapter Layer"]
        protocol["PlatformAdapter Protocol"]
        base_adapter["BasePlatformAdapter (abstract)"]
        cli_sub["CLISubprocessAdapter (built-in)"]
        registry["Adapter Registry"]
    end

    subgraph Models["Models Layer (Pydantic v2)"]
        manifest["Manifest"]
        policy["Policy"]
        exprec["ExperimentRecord"]
        evalres["EvaluationResult"]
        runout["RunnerOutput"]
        reply["TurnReply / CheckContext"]
        envmodels["AbandonedEnvelope"]
    end

    subgraph External["External Systems"]
        git["Git (subprocess)"]
        sdk["Claude Code CLI child process (Claude Agent SDK)"]
        model["Model endpoint"]
        runner_proc["User Runner (subprocess)"]
        evaluator_proc["User Evaluator (subprocess)"]
        plugin["Target Plugin"]
    end

    optimize --> runloop
    evaluate --> registry
    scaffold_check --> registry
    apply --> gitops
    status --> exphistory

    runloop --> iteration
    runloop --> gitops
    runloop --> exphistory
    runloop --> envelope
    runloop --> secrets
    runloop --> progress
    runloop --> seams
    iteration --> conversation
    iteration --> precheck
    iteration --> protocol
    iteration --> seams
    conversation --> scope
    conversation --> sdk
    sdk --> model
    gitops --> git
    cli_sub --> runner_proc
    cli_sub --> evaluator_proc
    runner_proc --> plugin

    base_adapter -.->|implements| protocol
    cli_sub -.->|extends| base_adapter
    registry -.->|discovers| protocol
    runloop --> manifest
    runloop --> policy
    exphistory --> exprec
    exphistory --> envelope
    cli_sub --> evalres
    cli_sub --> runout
    conversation --> reply
    runloop --> envmodels
```

---

## Layer Responsibilities

### CLI (`src/clo/cli/`)

Thin Typer commands. Each command loads the manifest/policy, delegates to core or adapter functions, and prints structured output. All commands support `--output json`. The CLI never contains business logic. Output contract: exit 0 = success with the bare typed result as JSON on stdout; non-zero exit = a `CLIError` (`code`, `message`, optional `details`) as JSON on stderr; exit code 2 is reserved for halts (see CLI Run Outcomes). `CLIError` is declared in `src/clo/models/cli.py`.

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
| `policy.py` | `Policy`, `ObjectiveConfig`, `StopConditions`, `SurfaceConstraints`, `SecretsPolicy`, `OptimizerConfig` (the endpoint, the per-turn deadline and the per-turn SDK turn limit) |
| `experiment.py` | `ExperimentRecord` and `BaselineRecord` — immutable records parsed from git commit trailers; `outcome: success \| revise \| abandoned`. Both carry `constraints` and `evidence_ref` and a `feasible` property (see Git-Backed Experiment Lineage). An abandoned record also carries `abandon_stage` and `measured_parent` (the parent's commit sha, `None` when the marker predates the diagnostic); its `primary_metric` and `primary_before` are the measured parent's score. |
| `evaluation.py` | `EvaluationResult` (metrics, `constraints`, `evidence_ref`, adapter-private `details`), `ConstraintStatus`, `RunnerOutput`, `ExecutionConfig`, `ValidationError` |
| `conversation.py` | `TurnReply` — the one structured reply shape the conversation returns (`hypothesis`, `stop`, `lesson`); `CheckContext` — what the loop tells an adapter's `check` about the candidate |
| `agents.py` | `FailureAnalysis`, `SuccessAnalysis`, `ExperimentPlan`, `ProposerResult` — the values a terminal carries |
| `abandon_envelope.py` | `AbandonedEnvelope` discriminated union: `ProposerCheckBurnoutPayload \| RepairBurnoutPayload \| RoleMalformedPayload`, the `AbandonStage` literal (`plan \| propose \| check \| evaluate_success \| evaluate_failure \| repair`) and the malformed-reply reasons. `ProposerCheckBurnoutPayload` carries `objection_counts` (severity to count) so the released form keeps the shape of the objections without their text. |
| `cli.py` | `CLIError` |

### Core (`src/clo/core/`)

Deterministic orchestration and the conversation driver. `core/` may import `models/`, `adapters/`, `messages` and `prompts/`; it never imports `cli/`.

- **`run_loop.py`** — Outer loop driver. Derives run state from git history, checks stop conditions, creates worktrees, runs one iteration, builds an `ExperimentRecord` from the iteration's terminal, commits the result (or writes the abandoned marker with the released diagnostic and the measured parent), and fires the iteration observers after each commit. An interrupt is not a terminal: the loop discards the attempt's output and re-raises, and a start discards the stale attempts of its own run id (see Candidate Isolation). It maps a halting turn to `ConversationHalt` and a raising observer to `ObserverHalt` on `RunResult.halt`. `IterationInput.prior_terminal` carries the previous iteration's terminal into the observer's `IterationContext`; the conversation reads the released projection of history instead.
- **`iteration.py`** — One iteration as one conversation (`run_conversation_iteration`): the opening turn, the Check stage and its `check` turns, the runner and its `repair` turns, the evaluation and the `evaluation` turn. Returns an iteration terminal (`SuccessEvalOutput | AbandonSignal`) or `AgentStop`; a halting turn propagates as `TurnFailed`.
- **`conversation.py`** — The only module that imports `claude_agent_sdk`. `open_conversation` opens the SDK client for one worktree and closes it on every exit; `Conversation.send` accepts only a `Released` turn, bounds it with the turn deadline, classifies a failed turn and passes the audit hook around it.
- **`endpoint.py`**, **`release.py`**, **`audit.py`** — The three seams (see Seams).
- **`permission_scope.py`** — Derives the path-scoped permission rules from the worktree, the effective surface and the symlinks in the worktree.
- **`proposer_precheck.py`** — The Check stage's framework floor: surface compliance and syntax (`check_surface_compliance`, `check_syntax`) and the effective surface (`resolve_effective_surface`).
- **`git_ops.py`** — All git calls: branch refs, worktree lifecycle, the evaluated-surface snapshot, plumbing commits with CLO trailers (ADR-0012), raw commit retrieval, and the diff helpers the Check stage uses.
- **`experiment_history.py`** — Pure parsing and derivation logic. Parses commit messages into `ExperimentRecord`s and the baseline record into a `BaselineRecord`, derives best experiment from history (filtering abandoned commits out of selection), derives the measured parent (commit and score; `derive_measured_parent_score` is its score), computes stall count. No I/O. Parsing an abandoned marker releases its envelope (`release_envelope`) and fills `abandon_stage` from the reason, so markers written before the diagnostic read the same way.
- **`abandon_envelope.py`** — Codec for the abandoned-iteration commit body: writes the released `AbandonedEnvelope` as a fenced JSON block (`clo-abandon-envelope`) and parses it back, and owns the two pure projections `release_envelope(envelope)` (drops model text, see Git-Backed Experiment Lineage) and `abandon_stage(reason)`. The `CLO-Abandoned: <reason>` trailer lives alongside for cheap routing.
- **`goal_evaluator.py`** — Decides from history whether a stop condition is met and names the typed completion reason.
- **`plugin_context.py`** — Loads manifest/policy from disk, resolves plugin paths, finds experiment branches. Used by CLI commands and the run loop.
- **`secrets.py`** — Loads env vars, scopes secrets for plugin subprocess, redacts in logs.
- **`progress.py`** — Emits structured progress events to stderr.

### Prompts (`src/clo/prompts/`)

The experimenter's system prompt and one template per turn kind (`opening`, `check`, `repair`, `evaluation`), loaded with `importlib.resources`. `core/release.py` formats the turn templates; no other module composes feedback text.

---

## Adapters

`PlatformAdapter` is the published adapter contract: the protocol an adapter implements so the loop can run, score and review a platform's plugin without forking the optimizer. An external adapter is built against exactly these members and nothing else in `clo`. Optimus names no adapter consumer; the contract is the whole interface.

| Member | Meaning, and what the loop does with the result |
|---|---|
| `scaffold_check(plugin_dir, manifest) -> list[ValidationError]` | Static plugin-scaffold check (file existence, basic shape) on the plugin's authored layout. Run by `clo scaffold-check`. Distinct from the per-iteration Check stage: it inspects the plugin, never a candidate diff. |
| `run(plugin_dir, manifest, config) -> RunnerOutput` | Execute the plugin in the candidate worktree. The runner owns trace capture: it must fill `RunnerOutput.stdout` and `stderr` with the captured streams (`""` when the process produced none, `None` when the platform cannot expose them). The loop also calls it once, in the baseline worktree, to measure the baseline. |
| `has_comparable_output(output) -> bool` | Whether the run produced output `evaluate` can score. `True` goes to evaluation; `False` starts a repair turn (or abandons when `repair_attempts_cap` is exhausted). Platform-specific. |
| `describe_runner_output(output) -> str` | The platform's account of why a run produced no comparable output. The loop releases it verbatim as the failure description in the `repair` turn. |
| `evaluate(output, plugin_dir, manifest) -> EvaluationResult` | Score a comparable run. The loop commits `aggregate_metrics`, `constraints` and `evidence_ref` and releases the same three to the conversation. `details` is adapter-private: it is not committed, released or printed. |
| `check(diff, context) -> list[CheckObjection]` | The adapter's part of the Check stage. Runs after the framework floor passes (the effective surface and syntax, and a rejection of a candidate unchanged from the measured parent), on the unified diff of the candidate against the measured parent (additions and deletions included). `[]` passes; every returned objection (`severity` of `high`, `medium` or `low`, and a `message`) goes back to the conversation as a `check` turn and counts against `proposer_check_retry_cap`. `context` is a `CheckContext`: worktree path, manifest, policy, run id, experiment id and the attempt number. |
| `prompt_fragment() -> str` | Platform guidance appended to the opening turn. It takes no role; the registry refuses an adapter whose hook requires an argument, or that still defines the retired `proposer_precheck`, before any work. |

The protocol also declares two optional class attributes, `platform_config_schema` and `platform_policy_schema`, for the adapter's own `manifest.platform_config` and `policy.platform_policy` sections.

The layer splits two concerns explicitly:

- **`BasePlatformAdapter`** (`base_adapter.py`) — abstract base every concrete adapter subclasses. It declares the four execution-contract methods (`run`, `evaluate`, `scaffold_check`, `has_comparable_output`) `@abstractmethod`, so a forgotten override fails at class-definition time. It supplies concrete defaults for the rest: `check` returns `[]`, `prompt_fragment` returns `""`, and `describe_runner_output` renders `stdout`/`stderr` and an artifacts summary for adapters whose `RunnerOutput` has no meaningful exit code. Members added to the contract later pick up a default here.
- **`CLISubprocessAdapter`** (`cli_subprocess.py`) — the framework's built-in concrete adapter, used by `examples/invoice-extractor/` and any plugin generated by `clo scaffold`. Implements the two-script plugin contract (`clo/runner.py` + `clo/evaluator.py`) and owns subprocess plumbing for `run` / `evaluate` / `scaffold_check` directly. `has_comparable_output` here is `output.exit_code == 0` — a CLI-subprocess concept, not a framework concept — and `describe_runner_output` adds the exit code.

Adapter discovery is via `registry.py` using `manifest.platform`: a `pkg.mod:Class` string is an explicit import path; a bare name is looked up in the `clo.platforms` entry-point group; unset resolves to `CLISubprocessAdapter`. Every command that needs an adapter (`optimize`, `scaffold-check`, `evaluate`) goes through `load_adapter(manifest, policy)`; nothing instantiates `CLISubprocessAdapter` directly.

An adapter makes no model call of its own through `clo`: the loop reaches the model only through the conversation. A platform that needs a model inside its evaluator brings its own client.

---

## CLI Run Outcomes

`clo optimize` ends in exactly one of the outcomes below. The exit status and the output identify it without reading prose.

| Outcome | Exit | Output | Cause |
|---|---|---|---|
| Completed | 0 | `RunResult` on stdout (JSON object with `--output json`), `status: completed` | A stop condition (`max_iterations`, `target_score`, `no_improvement_after`, `max_abandoned_iterations`), or the conversation's stop decision (`stop_reason: agent_stop`, `completion_reason: converged`, nothing recorded for that iteration). |
| Stopped without a halt | 0 | `RunResult` with `status: aborted` and the reason in `stop_reason` | Secrets that cannot load, a baseline measurement with no metrics, a run branch without a recorded baseline, or an evaluated surface that changed before its commit. Nothing is recorded for the iteration in progress. |
| Refused | 1 | `CLIError` (`code`, `message`, optional `details`) as JSON on stderr, or `Error: <message>` as text | `DIRTY_SURFACE` (`details.paths`), `INVALID_REV`, `RUN_EXISTS`, `ENDPOINT_UNSUPPORTED` (a hosted `optimizer` configuration), `ENDPOINT_UNCONFIGURED` (the credential variable named by `optimizer.api_key_env` is unset or empty), and the plugin-load error codes. Nothing is measured or recorded. |
| Halt | 2 | `CLIError` on stderr (`Error: <code>: <message>` as text) | `conversation_halt` with `details.halt_kind` (`api_error`, `authentication_failed`, `deadline_exceeded`, `interrupted_stream` or `unclassified`), or `observer_halt` when an iteration observer raised after a commit landed. `RunResult` carries the typed `halt`. |
| Interrupt | 130 | `CLIError` with `code: interrupted` on stderr | The engineer pressed Ctrl-C. See Interrupt above. |

A halt and an interrupt never consume an abandoned-iteration slot. An abandoned iteration is not an outcome of the command: it is a recorded marker, and the run continues until `max_abandoned_iterations`.

---

## Layer Boundaries

Enforced by `tests/test_layer_boundaries.py` — a violation fails CI:

| Layer | May import from |
|---|---|
| `models/` | `models/`, stdlib, third-party |
| `messages` | `models/` |
| `adapters/` | `adapters/`, `models/` |
| `core/` | `core/`, `adapters/`, `models/`, `messages`, `prompts/` |
| `cli/` | anything |

The package holds only these layers. `core/conversation.py` is the only module that imports `claude_agent_sdk`. Nothing imports the retired workflow-graph, Azure or OpenAI client libraries or the retired in-package model-client and runner modules, and no test patches them by name.

Two consequences worth calling out: `adapters/` cannot import `core/`, so the contract types an adapter needs (`CheckContext`, `CheckObjection`) live in `models/`; and tests substitute at the SDK boundary (a loopback stub gateway, or a fake client) rather than at a function inside the loop.

---

## Decisions

Consequential decisions and their rationale are recorded in `docs/adr/`. Operative rules live in this document; a superseded decision is history.

---

## Optimization Loop

```mermaid
flowchart TD
    Start([clo optimize]) --> LoadConfig[Load manifest + policy + secrets]
    LoadConfig --> Dirty{"Surface clean?"}
    Dirty -->|No| Refuse["DIRTY_SURFACE\nnothing measured"]
    Dirty -->|Yes| Endpoint{"Endpoint usable?"}
    Endpoint -->|No| RefuseEP["ENDPOINT_*\nnothing measured"]
    Endpoint -->|Yes| Baseline["Run baseline evaluation in\nwt-{run-id}-baseline at the starting tree\nadapter.run() + adapter.evaluate()"]
    Baseline --> RecordBaseline["Remove the baseline worktree; record the baseline\nas the first commit on clo/experiments/{run-id}\n(CLO-From + policy snapshot)"]
    RecordBaseline --> CheckStop{Stop condition met?}

    CheckStop -->|No| CreateWT["Create git worktree at the measured parent\n.clo-worktrees/{exp-id}"]
    CreateWT --> Open["Open one conversation\nopening turn: goal, surface, parent result, prior experiments"]

    subgraph Iteration["One iteration (one conversation)"]
        direction TB
        Propose["Conversation edits files\nreplies: hypothesis or stop"]
        Check{"Check stage\nfloor + adapter.check()"}
        Run["adapter.run()"]
        Comparable{"has_comparable_output?"}
        Eval["adapter.evaluate()\nsnapshot evaluated tree"]
        Lesson["evaluation turn\nreply: lesson"]

        Propose --> Check
        Check -->|objections, within cap| Propose
        Check -->|pass| Run --> Comparable
        Comparable -->|no, within cap| Propose
        Comparable -->|yes| Eval --> Lesson
    end

    Open --> Propose
    Lesson -->|"SuccessEvalOutput"| Commit["Commit experiment\nwith CLO-Outcome trailer"]
    Commit --> CleanWT["Close conversation; remove worktree"]
    CleanWT --> CheckStop

    Check -. proposer_check_burnout .-> AbandonCommit
    Comparable -. repair_burnout .-> AbandonCommit
    Propose -. "proposer_malformed" .-> AbandonCommit
    Lesson -. "lesson_malformed" .-> AbandonCommit
    AbandonCommit["Abandoned marker\nreleased diagnostic\n+ CLO-Abandoned / CLO-Measured-Parent"] --> CleanWT

    Propose -. "stop decision" .-> AgentStop["Run ends: stop_reason agent_stop\nnothing recorded for the iteration"]
    Iteration -. "Ctrl-C" .-> Discard["Interrupt: discard attempt\nnothing committed, exit 130"]
    Iteration -. "halting turn ending" .-> Halt["Halt chain\nexit 2 + structured stderr"]

    CheckStop -->|"max_iterations\ntarget_score\nno_improvement\nmax_abandoned_iterations"| Done([RunResult])
```

---

## The Iteration

An iteration is one experimenter conversation on a candidate worktree created at the measured parent's tree. The conversation edits the candidate with built-in file tools; the loop does everything that decides what is recorded.

1. **Open.** The loop opens the conversation (see Seams for the endpoint) and sends the opening turn: the objective's primary metric and direction, the names of the required constraints, the effective surface, the measured parent's metrics and constraint statuses, a released projection of prior experiments (hypothesis, outcome, metrics, constraint statuses, lesson) and the adapter's `prompt_fragment()`. The conversation has no history tool: the projection is all it learns of prior experiments.
2. **Propose.** The conversation reads and edits the worktree and replies with a structured `TurnReply`: a `hypothesis`, or `stop: true` when no further change is worth trying. A stop decision ends the iteration before any edit is evaluated and ends the run.
3. **Check.** The loop computes the candidate diff against the measured parent and runs the Check stage: the framework floor (surface compliance, then syntax of each changed file), then, if the floor passes, `adapter.check`. The floor is non-suppressible. Any objection goes back as a `check` turn in the same conversation and counts against `proposer_check_retry_cap`; a cap of `N` allows `N + 1` attempts. Exhaustion abandons with `proposer_check_burnout`.
4. **Run.** The loop calls `adapter.run`. Output the adapter calls non-comparable goes back as a `repair` turn carrying `describe_runner_output`, counted against `repair_attempts_cap` (`N` repair turns, then `repair_burnout`). After a repair turn the candidate passes through the Check stage again.
5. **Evaluate.** The loop calls `adapter.evaluate`, snapshots the evaluated surface tree and sends the released result as the `evaluation` turn. The conversation replies with a `lesson`. The loop commits the experiment with the hypothesis and lesson of that attempt and the evaluated tree (ADR-0012), then closes the conversation. The transcript is not kept.

The Check stage runs inline in the iteration; there is no peer validator and no separate validating agent. `clo scaffold-check` is the adapter's static scaffold check and is distinct from the per-iteration Check stage.

The conversation loop commits `success` and `abandoned` records. `revise` stays in the outcome vocabulary and in the terminal types the observer seam delivers, for records already in history; nothing in the loop produces one.

**Tools and permissions.** The conversation has the five file tools (`Read`, `Write`, `Edit`, `Glob`, `Grep`) and the structured reply. It has no shell and no network tools. The client loads no settings, hooks, servers or instruction files from the plugin, and runs in a mode that denies any tool call a rule does not allow. Path-scoped rules allow reads, search and listing anywhere inside the worktree and writes only inside the effective surface (the manifest's surface narrowed by `Policy.surface_constraints`); a symlink whose target leaves the worktree is unreadable and one whose target leaves the surface is unwritable. A denial is returned inside the turn as a tool error: it leaves nothing on disk, does not count against the Check cap, and is bounded only by the turn limit. The permission rules are the first layer of surface enforcement and the diff check is the second: the rules allow every write to the surface, and a change they allow can still fail the floor (invalid syntax, or a change in the diff outside the surface that got past the rules), which comes back as a Check objection. Rules do not rely on a hook, because a hook fails open. One gap remains: `Glob` checks its `path`, not its `pattern`, so an absolute pattern can list the names, never the contents, of files outside the worktree.

---

## Bounds and Exits

Every turn is bounded by a wall-clock deadline (`optimizer.turn_deadline_seconds`) and an SDK turn limit (`optimizer.turn_max_turns`), both from policy. The loop owns the SDK client and can end it at any await point. On every exit the CLI child process is ended, the scratch configuration directory removed, the worktree removed, and the caller's branch and `HEAD` left untouched. An attempt that records nothing also has its output directory removed. Optimus adds no retry on top of the CLI's own.

| Ending | Outcome | Abandoned slot | Recorded |
|---|---|---|---|
| A failed API call after the CLI's own retries (`is_error`, other than the structured-output retry limit), an authentication failure, a deadline exceeded, an interrupted stream (`error_during_execution` with no application cancel), or an ending the loop cannot classify | Halt: exit 2, `conversation_halt`, `halt_kind` names the ending | Not consumed | Nothing |
| A missing or malformed structured reply (no reply object, one that fails validation, an empty `hypothesis` on a turn that did not stop, an empty `lesson`), including a turn that reaches its turn limit without one and a turn the CLI ends at its structured-output retry limit (`error_max_structured_output_retries`, which arrives with `is_error` true) | Abandon: `proposer_malformed` on the opening, `check` and `repair` turns, `lesson_malformed` on the `evaluation` turn | Consumed | Marker |
| The Check retry cap or the repair cap exhausted | Abandon: `proposer_check_burnout` or `repair_burnout` | Consumed | Marker |
| The conversation's stop decision | The run ends, exit 0, `stop_reason: agent_stop` | n/a | Nothing |
| An iteration observer raises after a commit | Halt: exit 2, `observer_halt` | n/a | The committed experiment stays |
| An application cancel (`KeyboardInterrupt`) | Interrupt: exit 130 | Not consumed | Nothing |

A turn is classified from the result's `subtype`, `is_error`, the assistant message's error and whether the application cancelled, never from `subtype` alone: the structured-output retry limit is a malformed reply even though its result sets `is_error`; any other error result is `authentication_failed` when the assistant error says so and `api_error` otherwise; `error_during_execution` is `interrupted_stream`; `success` and `error_max_turns` without a valid reply are a malformed reply; any other subtype is `unclassified`. A halt is never an abandon, so infrastructure failure does not consume `max_abandoned_iterations`, which signals reply quality only. Continuing a halted run with the same run id reuses the experiment id the halt did not consume.

With a structured-output schema the CLI re-prompts after a failed call instead of returning it, and re-prompts a model that answers only in text, so in practice the turn deadline, not the turn limit or `is_error`, ends those turns, as a `deadline_exceeded` halt.

---

## Seams

Three functions are the only path for their data, so a later configuration changes a rule, not its callers.

- **Endpoint** (`core/endpoint.py`). `choose_endpoint(role, optimizer)` decides the base URL, model, credential and scratch configuration directory for each conversation from the conversation's role (`experimenter`) and the policy's `optimizer` settings. The base URL is `optimizer.base_url`, else the caller's `ANTHROPIC_BASE_URL`; the credential is read from the variable `optimizer.api_key_env` names. The child's environment clears inherited switches that would redirect it (cloud-provider modes, other credentials, model overrides). A hosted configuration (`optimizer.hosted`) and a missing credential are refused before anything is measured. The scratch configuration directory is fresh for each conversation and removed when it closes.
- **Release** (`core/release.py`). Every turn the conversation receives is built here from a typed feedback input, and `Released` is built nowhere else. In this release it forwards numbers, constraint statuses, identifiers, `evidence_ref`, the Check objections and the adapter's runner-failure description; `EvaluationResult.details` is not a field of any input type, so it cannot be forwarded by accident. A different rule replaces this module's, not its callers.
- **Audit** (`core/audit.py`). Every conversation turn passes one hook that appends a record of run, experiment, conversation role, endpoint name, outcome (`completed`, `failed` or `cancelled`) and duration, and no prompt, response or file content, to `clo/output/<run-id>/audit.jsonl`. It is a run output and is never committed. A failed append never replaces the cancellation or failure already in flight.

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

**Experiment record.** Each completed experiment is one commit whose tree is the starting tree with the declared surface replaced by the snapshot the adapter evaluated, additions and deletions included. Commits are created by plumbing on the run branch ref (ADR-0012); the primary checkout is never switched to the run branch and nothing is staged outside `manifest.surface`, so run output (`clo/output`), traces and unrelated files cannot enter the record. The iteration takes the snapshot right after `adapter.evaluate`; the run loop snapshots the worktree again before committing and aborts the run if the two differ.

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

**Abandoned marker diagnostic.** An abandoned marker is releasable: it says which experiment stopped, at which stage, why and which measured parent stays in effect, and it holds none of the rejected edit or transcript (ADR-0012). The marker's tree stays the tip's tree. The *stage* is a pure function of the reason (`abandon_stage`): `planner_malformed` is `plan`, `proposer_malformed` is `propose`, `proposer_check_burnout` is `check` (the Check stage), `lesson_malformed` and `success_evaluator_malformed` are `evaluate_success`, `failure_evaluator_malformed` is `evaluate_failure`, `repair_burnout` is `repair`; it is not stored separately, so every old marker has one. The loop writes `proposer_malformed`, `lesson_malformed`, `proposer_check_burnout` and `repair_burnout`; the other reasons are read from markers written earlier. The *measured parent* is recorded by `CLO-Measured-Parent` (its commit: the latest success experiment's, else the baseline record's) and by `CLO-Primary-Before` with `CLO-Primary-Metric` (its score), the same trailers an experiment commit uses. The envelope body is the *released* form of the payload, produced by `release_envelope` before anything is committed or placed on an `ExperimentRecord`: `ProposerCheckBurnoutPayload` keeps `proposer_attempts` and gains `objection_counts`, with `objections` empty and `llm_prose` empty; `RepairBurnoutPayload` keeps `repair_attempts` and `final_failure.repair_target`, with the diagnosis and directions blank; `RoleMalformedPayload` keeps `reason` and `retry_count`, with `last_raw_output` empty. The unreleased payload still travels in memory on the iteration terminal the observers receive, and never reaches a commit, a record or CLI output. The schema change is additive (`objection_counts` defaults to empty), so markers written before it parse unchanged and are released on read.

**Adapter-private commit-body envelope.** Adapters with rich `EvaluationResult.details` (per-replica scores, platform forensic metadata, etc.) MAY round-trip an opaque payload through a fenced ` ```clo-envelope ` JSON block in the success-commit body, parallel to the `clo-abandon-envelope` block on the abandoned path. Optimus does not parse this block — its schema is adapter-defined and consumed only by the producing adapter. The trailer parser tolerates the block's presence: trailers extract correctly and the four prose sections (`Hypothesis` / `Change` / `Result` / `Lesson`) are not polluted, regardless of fence position. If a future need arises for `clo show` to render adapter-specific success metadata, the right shape is an adapter hook (parallel to `describe_runner_output`), not a framework parser.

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

**Interrupt and restart.** An interrupt (`KeyboardInterrupt`, or cancellation of the loop) during an iteration commits nothing: the experiment commit and the marker are each a single compare-and-swap `update-ref`, so an attempt is either recorded whole or not at all, and an interrupt landing after the commit leaves a completed experiment. The loop removes the attempt's worktree (as for any exit) and its output directory `clo/output/<run-id>/<exp-id>`, then re-raises. It never switches the caller's branch: no production code calls `checkout_branch` or `create_branch` (they remain in `git_ops` for fixtures), and a test scans for it. A start discards what an attempt that never reached a commit can leave, including after a kill that ran no cleanup: the registered worktrees `.clo-worktrees/wt-<run-id>-exp-*` and `wt-<run-id>-baseline`, and the output directories `clo/output/<run-id>/exp-*` and `baseline` that no commit names and whose attempt left such a worktree. A start never deletes or overwrites any other existing output location: it refuses the baseline or the next experiment whose directory already exists, before any execution, with a reason naming it. `cleanup_orphaned_worktrees` still spares the active run id, so the discard is a separate step for the run's own leavings. The next experiment id and its `primary_before` come from the committed history alone, which is why a restart leaves no gap, duplicate or trace. A halt is unchanged: it returns a `RunResult` with `halt` set and records nothing, and it discards its own uncommitted output.

The Check stage's diff covers the worktree's edits against the iteration's baseline ref, including untracked added files and excluding framework artifacts under `clo/traces/` and `clo/output/`.

The conversation may **read** any file in the worktree but may only **write** files within the declared optimization surface. Surface compliance is enforced at two layers: the path-scoped permission rules deny an out-of-surface write when it is made, and the Check stage's framework floor validates the candidate diff before the runner executes. Adapters may add their own diff-shape rules via `check`; they cannot suppress the floor.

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

**Execution identity and paths.** The iteration and the baseline measurement hand each
execution to `adapter.run()` through `ExecutionConfig`. Adapters read identity from it and never
infer it from paths or Check counters:

- `project_dir` is the original project; `plugin_dir` (the `run` argument) is the candidate
  worktree the platform executes in. `run_id` and `experiment_id` are stable across corrections
  and repairs (`baseline` names the baseline measurement). `attempt_id` is distinct for each
  actual execution of an experiment; a Check round consumes none. A standalone `clo evaluate`
  supplies `project_dir` only, with no run, experiment, attempt, `experiment_dir` or
  `output_dir`.
- `experiment_dir = <project>/clo/output/<run-id>/<experiment-id>/` is stable and survives
  teardown. `output_dir` is the unclaimed location Optimus assigns to the execution
  (`<experiment_dir>/<attempt_id>/`; the baseline's is its `experiment_dir`). The adapter claims
  it exclusively and refuses, never overwrites, a location already claimed; the built-in adapter
  does so with a `.clo-claimed` marker. A failed attempt's output stays beside the scored one's,
  and the recorded `output_subpath` / `CLO-Output-Dir` names the attempt that supplied the result,
  independently of any `evidence_ref`.
- `policy_path` is a copy of the selected policy made for that execution alone (the bytes the
  baseline commit records), so one execution rewriting it cannot reach the next.
- `trace_dir = <worktree>/clo/traces/` is worktree-scoped and intentionally ephemeral, torn down
  with the worktree.

Executions per experiment are bounded by one plus `repair_attempts_cap`.

**Measured inputs.** The declared surface is captured before each execution (baseline and
candidate) and compared after the runner, after evaluation, after the lesson and immediately
before recording. Any edit, addition or deletion halts the run (exit code 2) with nothing
recorded for that execution; earlier commits, their output and operator files stay.

---

## Error Handling

The exits that end or halt a run are in Bounds and Exits. These conditions complete inside an iteration or abort the run:

| Category | Trigger | Behavior |
|---|---|---|
| **Check failure** | A framework-floor objection (effective surface, syntax, unchanged candidate) or an `adapter.check` objection, within `proposer_check_retry_cap` | Every objection goes back to the conversation as a `check` turn. On burnout: abandoned marker with `CLO-Abandoned: proposer_check_burnout` (stage `check`) and the released `ProposerCheckBurnoutPayload`: attempt and objection counts, no objection text. |
| **Execution failure** | The adapter reports no comparable output (runner timeout, non-zero exit, anything `has_comparable_output` rejects) | A `repair` turn carries `describe_runner_output` back to the conversation, up to `repair_attempts_cap` times. On burnout: abandoned marker with `CLO-Abandoned: repair_burnout` (stage `repair`) and the released `RepairBurnoutPayload`: `repair_attempts` and the final `repair_target`, no diagnosis. |
| **Malformed reply** | A missing or invalid structured reply | Abandoned marker with `CLO-Abandoned: proposer_malformed` or `lesson_malformed` and the released `RoleMalformedPayload`: the reason, no raw output. |
| **Infrastructure failure** | Git error, disk full, evaluated-snapshot mismatch at commit time | Abort run. Last committed experiment is the recovery point. |
| **Integrity halt** | A measured surface file changed during an execution, its evaluation or the lesson | Halt without scoring or recording; earlier commits and operator files are untouched. |

---

## Key Design Principles

1. **Git as state** — experiment history is reconstructed from commit messages. No mutable state files.
2. **The loop decides, the conversation proposes** — one conversation per iteration edits the candidate and replies with a hypothesis and a lesson. The loop runs the Check stage, the runner and the evaluation, and alone decides what is recorded, retried, abandoned or halted. There is no separate validator or critic role, and no role is added for a job the evidence has not shown.
3. **Feedback is released, not forwarded** — everything the conversation receives passes the release function, and every model call passes the audit hook (see Seams).
4. **Surface boundary enforcement** — the conversation can only modify files declared in the manifest's optimization surface (`Manifest.surface`, narrowed by `Policy.surface_constraints`: `allowed_ids` and `allowed_kinds`); the permission rules and the framework-floor check in `core/proposer_precheck.py` both enforce it, and adapters layer on top but cannot suppress the floor.
5. **Endings are classified, never assumed** — a turn ending is classified from its result, error and cancel state, not from `subtype` alone. Infrastructure and interruption halt without consuming an abandoned slot; `max_abandoned_iterations` therefore signals reply quality only.
6. **Evaluation as business language** — all decisions are grounded in metric movement, not code aesthetics.
7. **Resumable by design** — interrupted runs resume from the last committed experiment. No mid-iteration state; an interrupted attempt leaves no trace in the record.
8. **Platform-agnostic** — the `PlatformAdapter` protocol abstracts plugin execution, runner-failure description, the platform's Check objections and prompt guidance. Adapters contribute domain knowledge without forking the optimizer.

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
- **No cost or token-budget enforcement.** Observability and budget enforcement are adapter-side and endpoint-side concerns. The audit record holds durations and outcomes, not tokens or spend; the framework does not aggregate token usage or stop runs on USD spend.
- **No parallel iterations within a run.** The outer loop is strictly sequential — each iteration sees the prior iteration's commit before it begins. Parallelism, if needed, is a multi-run concern handled outside `clo`.
- **No mid-iteration resumability.** Resume granularity is "the last committed experiment." A run interrupted mid-iteration discards that iteration's worktree and output (immediately on an interrupt, and on the next start for anything a kill left behind); it does not attempt to recover partial agent state.
- **No framework memory side-channel.** The conversation learns of prior experiments only from the released projection in its opening turn. The framework writes no durable state directory between iterations and offers no hook for one.
- **No signal handling, concurrency, or pause and resume in the loop.** The loop can end a turn at any await point and treats `KeyboardInterrupt` as an interrupt, but it wires no signals to it, and it does not pause a run mid-iteration.
- **No hosted configuration.** The endpoint seam refuses a hosted `optimizer` configuration; hosted reasoning and its release rule are not part of this release.
