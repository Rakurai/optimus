# Architecture

## MVP2 target architecture

Optimus owns project history. It is the sole writer of iteration records, branch ancestry and Main revisions, including first acceptance and Integration. A client such as Trellis holds drafts, conversation and operator approval, requests operations and presents records. The platform owns domain behavior and local artifacts. Neither client nor platform writes project history.

### Two drivers, one set of operations

A directed client supplies a chosen change, starting revision and properties to preserve. A search driver supplies the same decision from an approved objective and released evidence. It alone owns hypotheses, ranking, lesson requests, budgets for further choices and stopping rules. Establish a decision before enabling edits. One SDK conversation can submit the choice and continue with scoped tools. An exact control change can bypass the model. The editor can ask for clarification but cannot change the goal or grant itself permission.

Both drivers use the same domain operations. Search calls them in process. The CLI exposes them independently for clients. These responsibilities define a target, with command names and data formats still open.

| Operation | What Optimus must make possible |
| --- | --- |
| Discover and inspect | Query the platform for capabilities and inspect a revision, its controls, dependencies and input requirements. |
| Prepare and validate | Start from an exact version or an empty project. Create or modify through platform capabilities. Return a reviewable candidate, actual diff, required inputs, validation results and any blocking question. Explain an ineffective edit before spending compute. |
| Execute | Bind the reviewed candidate to exact inputs, seed policy, permitted effects, limits and authority. Check scope, cost, resources and expected revision independently before submission. An intentional rerun can reuse the candidate. |
| Inspect and recover | Resolve an operation after reconnect. Read an iteration by stable identity, including status, attempts, ancestry, actual diff, resolved values, outputs and unavailable evidence. Browsing has no write effect. |
| Measure | Request a separate assessment of a retained execution. Append the result or explicit gap with its criteria and provenance. Never silently execute again. |
| Publish | Verify the authorized result and expected Main head, then advance Main once. No editing, rendering or evaluation occurs during publication. |

### Recording an execution

Persist operation identity before submitting work. Associate each actual attempt with the iteration and its resolved inputs, including realized random values when available. Keep the plugin's submission reference and evidence location. An unknown submission outcome requires reconciliation with the platform. A reconnect or timeout never authorizes a second job. A bounded repair within an approved experiment consumes its allowance and adds an attempt to that iteration. A deliberate new run of the same workflow is a new iteration with its own authority. A repair that changes a human-approved candidate requires fresh review.

Verify the exact executed version against its prepared inputs. Persist execution status and available evidence before requesting any assessment. Keep failed and unverifiable attempts inspectable without treating them as successful or publishing them. Local media can be absent in a clone. An unavailable file is distinct from a missing measurement. A search lacking a required score cannot use that execution for a comparison requiring the score. Establishing a search baseline on unscored material needs disclosed authorization and creates no extra Main iteration.

### Publication and recovery

| Authority | Effect |
| --- | --- |
| First execution | Record the result. Separate acceptance of that exact result establishes Main 1 only if Main holds no accepted result. |
| Apply and run on established Main | A successful verified execution advances the approved Main head automatically. Each deliberate rerun gets a distinct commit, even with an empty workflow diff. |
| Approve exploration | Branch at the selected revision and append only within that run. Preserve its own baseline, budgets and comparison ancestry. |
| Approve adaptation | Start a new Integration session on current Main. Keep the selected source revision and requested effect separate from the edit base. Record candidates in that session. |
| Accept Integration candidate | Publish the exact selected candidate against the reviewed Main head. Retain links to the source idea and candidate and preserve Main ancestry. |

Check Main before launch and compare and swap at publication. If Main moves after execution, retain the result and expose its old base and the current head for review. A moved head cannot inherit an earlier approval. After a lost response, reconcile the stored operation and published revision before returning or retrying. The operation must resolve to at most one publication. Preserve the actual comparison revision separately from chronological order. Installing a search result in a checkout with `clo apply` conveys no publication authority.

## Released runtime

The sections below describe the shipped search implementation. Its mandatory baseline scoring, combined edit and proposal turn, terminal experiment records and unrecorded-output cleanup are specific to that implementation. MVP2 requires the boundaries above before directed publication can ship.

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
        status["clo status / history / show / runs"]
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
    cli_sub --> evalres
    cli_sub --> runout
    conversation --> reply
```

---

## Layer Responsibilities

### CLI (`src/clo/cli/`)

Thin Typer commands. Each command loads the manifest/policy, delegates to core or adapter functions, and prints structured output. All commands support `--output json`. The CLI never contains business logic. Output contract: exit 0 = success with the bare typed result as JSON on stdout; non-zero exit = a `CLIError` (`code`, `message`, optional `details`) as JSON on stderr; exit code 2 is reserved for halts (see CLI Run Outcomes). `CLIError` is declared in `src/clo/models/cli.py`.

**`clo apply` outcomes.** Three outcomes, each readable from the exit status and the output. *Applied*: exit 0 and `{"applied": true, "experiment", "commit", "branch", "primary_metric", "baseline_score", "primary_after", "written": [...], "deleted": [...]}`. *Nothing improved*: exit 0 and `{"applied": false, "reason": "no_improvement", "branch", "primary_metric", "baseline_score", "best_experiment", "best_score", "detail"}` with `best_experiment` and `best_score` `null` when no experiment has a feasible comparable score, and `detail` the one-line reason (it names the infeasible experiments when a comparable measurement was withheld for not passing every constraint, and says so when the baseline is infeasible; the text output prints it after the standard line in either case); the working tree is byte-identical and the text output says `No experiment improved on the baseline`. *Refused or failed*: the `CLIError` path, exit 1. `NO_BASELINE_RECORD` is the refusal for a run branch with no recorded baseline (its message tells the engineer so, because strict improvement cannot be established). `NO_EXPERIMENTS` (no run branch locally or remote-tracking) and `APPLY_FAILED` keep their codes. `NO_BEST` is retired: absence of an improvement is not an error.

**Abandoned diagnostic output.** `clo show <exp>` on an abandoned marker prints, from the marker alone: `Experiment`, `Outcome: abandoned`, `Stage: <abandon_stage>`, `Reason: <CLO-Abandoned reason>`, `Measured parent: <commit sha> (score <primary_before>)` (the sha is printed in full so it can be passed to Git) and one `Detail:` line built from the attempt count (Check attempts or repair attempts; `no counts recorded` for a malformed reply or an unusable primary score). It prints no objection text, model output, diagnosis or diff. With `--output json` the object is the `ExperimentRecord` dump plus `diff`; `abandon_stage` is derived from `abandon_reason` and is `null` for a reason this release does not recognize (text shows `Stage: not recorded` and the reason as recorded), `abandon_attempts` is the count, and `primary_metric` and `primary_before` hold the measured parent's score. `clo history` prints `[!] <exp>: abandoned at <stage> (<reason>), measured parent <sha7> (<score>) — <detail>`; its JSON is a list of the same record dump. The `RunResult` printed by `clo optimize --output json` carries the same records.

**Run start.** `clo optimize` starts a new run from a committed surface and never from the engineer's uncommitted edits.
- *Dirty surface.* Before anything else, a start (new or continued) refuses when a declared `manifest.surface` path has uncommitted changes (modified, staged or deleted tracked files, and untracked files Git does not ignore). The refusal is `DIRTY_SURFACE` (exit 1) and its `details` carry `paths`, the sorted repo-relative paths; nothing is measured or committed. Edits outside the surface and ignored files do not count.
- *`--from <rev>`.* A new run starts from the surface as it is at `<rev>` (default `HEAD`): the starting tree is `HEAD`'s tree with every declared surface path replaced by its state at `<rev>`, files `<rev>` lacks removed and files it adds added. A `<rev>` that names no commit is `INVALID_REV` (exit 1).
- *`--policy <file>`.* A new run takes its policy from this file instead of `clo/policy.yaml`. The baseline is measured under it, and its bytes are stored as `clo/policy.yaml` in the baseline commit's tree, so every candidate worktree, created from the measured parent, carries the policy the run began with. The baseline's runner reads a temporary copy of the same bytes. A continuation does not read that stored copy for its criteria. See *Continuation policy* below.
- *Continuation policy.* `clo optimize --run-id <id>` on an existing run loads `clo/policy.yaml` from the current checkout, and that policy decides the objective, stop conditions, retry and repair caps, surface constraints and optimizer settings for the continued iterations. `clo apply` reads the same file. The `policy_path` an adapter receives for a continued iteration is `clo/policy.yaml` inside the candidate checkout, which holds the policy stored at the start of the run. The two differ when the checkout's file changed after the run began or the run began with `--policy`, which a continuation cannot repeat (`RUN_EXISTS`). The recorded previous score comes from the measured parent under the objective the run began with. Changing only the direction changes ranking, not units. Changing the primary metric can pair values of different metrics: a switch from `score` 0.7 to `latency` 5 can record latency 0.7 to 6. The loop applies no check or restriction to either change; any changed objective takes a new run. With the example run id `run-123`, `git diff clo/experiments/run-123 -- clo/policy.yaml` shows how the checkout's file differs from the stored one.
- *`RUN_EXISTS`.* `--from` and `--policy` apply only to a new run. Given with a run id whose experiment branch already exists, the command exits 1 with `RUN_EXISTS` and changes nothing; continue such a run without them.
- *Baseline measurement.* The baseline is measured in a worktree `.clo-worktrees/wt-<run-id>-baseline` created at the starting tree and removed before the first iteration, so the engineer's checkout is neither read for the surface nor written. A start discards a leftover baseline worktree of its own run id, as it does leftover candidate worktrees. The baseline's output directory is `clo/output/<run-id>/baseline`; each execution claims its own leaf `attempt-NNN` there, numbered after the highest claim recorded under `clo/output/<run-id>/.clo-claims/`, and a baseline's output is never discarded; an experiment's executions claim and number their leaves the same way under `clo/output/<run-id>/<experiment>` (see Interrupt and restart).
- *Recorded start.* The baseline commit's parent is `HEAD`; its tree is the starting tree plus the policy snapshot. It carries `CLO-From: <sha>`, the full commit `--from` resolved to (`HEAD` when the flag is absent), beside the baseline trailers.

**`clo direct accept` and `clo direct receipt`.** `clo direct accept --iteration <id> --attempt <id> --expected-main <commit> --acceptance first|advance` advances Main once to the exact result a successful attempt retained, and `clo direct receipt --iteration <id> --attempt <id>` reads the publication back. Both print the receipt, `{"commit", "parent", "tree", "iteration_id", "attempt_id"}` with `--output json` and the same facts on lines in text. No tree is an input: the commit holds the iteration's own retained candidate tree once the producer's check of that record passes, so a record whose tree is absent or contradicts its grant is refused (`CANDIDATE_TREE_UNAVAILABLE`, `CANDIDATE_TREE_MISMATCH`). The approval is the iteration, attempt and expected Main, and the expected Main must be both the actual Main and the iteration's starting commit (`STALE_BASE` otherwise). `first` is allowed only while Main holds no accepted result (`ALREADY_ESTABLISHED` otherwise) and `advance` only once it does (`NOT_ESTABLISHED` otherwise). A replay of a published identity returns its receipt and creates no commit or job, whatever Main has become since, but only for the same expected Main and acceptance; another approval for that identity is `IDENTITY_CONFLICT`. `receipt` only reads Main's first-parent history, and an identity it does not record is `RECEIPT_NOT_FOUND`. Every other refusal exits 1 with its own code and moves nothing: a non-successful attempt (`NOT_SUCCEEDED`), an unknown iteration or attempt (`ITERATION_NOT_FOUND`, `ATTEMPT_NOT_FOUND`), and local work in the checkout that the publication would overwrite or Main checked out in another worktree (`CHECKOUT_CONFLICT`). If Main advances but the checkout cannot follow, the exit is 1 with `CHECKOUT_OBSTRUCTED` and a message naming the published commit and every obstructed path. Main has moved, nothing is rerun, and `receipt` returns that commit. Neither command submits, edits, evaluates or writes any record other than Main's publication commit.

**`clo direct start`.** `clo direct start --platform <name> --project <name>` starts an empty local project from the named platform's `bootstrap` hook (see the adapter interface). With `--output json` stdout carries `{"commit", "platform", "project"}`; text prints `Started project <project> on platform <platform> at commit <sha>`. The directory must hold no Git repository and no `clo/` directory, and every refusal (blank name, unknown platform, a platform without the hook, a manifest that declares another platform or fails validation, an existing repository or `clo/`) exits 1 before any write. A repeat therefore changes nothing. The starting commit is the only commit on a checked-out `main` and holds only `clo/manifest.json`, with no policy, evaluator, objective or credentials. It carries no accepted-publication trailer, so it is where the project begins and not an accepted result: Main stays unestablished until the first result is accepted: that first acceptance is allowed on the starting commit, and an acceptance that advances established Main is refused. Starting submits, executes and assesses nothing.

**Reading a named run.** `clo history` and `clo show` accept `--run <run-id>` and default to the latest run without it. The run is found among local `clo/experiments/*` heads and remote-tracking refs (see Git-Backed Experiment Lineage), so a clone that only tracks a run reads it. An unknown run id is `RUN_NOT_FOUND` (exit 1, message `Run not found: <run-id>`). `clo show --run` looks up the experiment within that run, and `NOT_FOUND` names an experiment the run lacks. A run that is still executing reads whole: each experiment or marker is recorded by one atomic ref update, so a read between iterations lists exactly the completed experiments, each as a complete record, and never a partial one.

**Interrupt.** `clo optimize` exits with status 130 when interrupted (Ctrl-C) and writes `Interrupted: the current iteration was discarded and nothing was recorded for it.` and the continuation command (see Recovering from a halt or interrupt) to stderr; with `--output json` stderr carries a `CLIError` with `code: interrupted` and the same message. The command generates the run id up front when none is given so the message can name it. Exit 2 stays reserved for halts, and an interrupt is neither a halt nor an abandon: `RunResult` is not produced. During baseline execution, a pending interrupt takes effect after the synchronous call and temporary checkout cleanup, before recording. The discard message refers to the measurement. The baseline keeps its claimed files.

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
| `runs_cmd.py` | `clo runs` |
| `show_cmd.py` | `clo show` |

### Models (`src/clo/models/`)

Pydantic v2 data models shared across all layers. No behavior, no imports from other `clo` modules.

| Model module | Contents |
|---|---|
| `manifest.py` | `Manifest` — plugin identity, runtime, optimization surface, secrets, platform config |
| `policy.py` | `Policy`, `ObjectiveConfig`, `StopConditions`, `SurfaceConstraints`, `OptimizerConfig` (the endpoint, the per-turn deadline and the per-turn SDK turn limit) |
| `experiment.py` | `ExperimentRecord` and `BaselineRecord` — records parsed from git commit trailers; `outcome: measured \| abandoned`. Both carry `constraints` and `evidence_ref` and an `eligible` property (see Git-Backed Experiment Lineage). A measured record also carries `measured_parent` and `check_retries` and `repairs` when recorded. An abandoned record carries `abandon_reason`, `abandon_attempts`, `abandon_stage` (derived from the reason: `propose`, `check`, `evaluate` or `repair`) and `measured_parent`; its `primary_metric` and `primary_before` are the measured parent's score. |
| `evaluation.py` | `EvaluationResult` (metrics, `constraints`, `evidence_ref`, adapter-private `details`), `ConstraintStatus`, `RunnerOutput`, `ExecutionConfig`, `ValidationError` |
| `conversation.py` | `TurnReply` — the one structured reply shape the conversation returns (`hypothesis`, `stop`, `lesson`); `CheckContext` — what the loop tells an adapter's `check` about the candidate; `CheckObjection` — one objection an adapter's `check` returns |
| `cli.py` | `CLIError` |

### Core (`src/clo/core/`)

Deterministic orchestration and the conversation driver. `core/` may import `models/`, `adapters/` and `prompts/`; it never imports `cli/`.

- **`run_loop.py`** — Outer loop driver. Derives run state from git history, checks stop conditions, creates worktrees, runs one iteration, builds an `ExperimentRecord` from the iteration's terminal, commits the result (or writes the abandoned marker with its reason, attempt count and the measured parent). An interrupt is not a terminal: the loop discards the attempt's unsettled output and re-raises, and a start discards the stale attempts of its own run id (see Candidate Isolation). It maps a halting turn to `ConversationHalt` on `RunResult.halt`. The conversation reads the released projection of history, never a prior terminal.
- **`iteration.py`** — One iteration as one conversation (`run_conversation_iteration`): the opening turn, the Check stage and its `check` turns, the runner and its `repair` turns, the evaluation and the `evaluation` turn. Returns an iteration terminal (`SuccessEvalOutput | AbandonSignal`) or `AgentStop`; a halting turn propagates as `TurnFailed`.
- **`conversation.py`** — The only module that imports `claude_agent_sdk`. `open_conversation` opens the SDK client for one worktree and closes it on every exit; `Conversation.send` accepts only a `Released` turn, bounds it with the turn deadline, classifies a failed turn and passes the audit hook around it.
- **`endpoint.py`**, **`release.py`**, **`audit.py`** — The three seams (see Seams).
- **`permission_scope.py`** — Derives the path-scoped permission rules from the worktree, the effective surface and the symlinks in the worktree.
- **`proposer_precheck.py`** — The Check stage's framework floor: surface compliance and syntax (`check_surface_compliance`, `check_syntax`) and the effective surface (`resolve_effective_surface`).
- **`git_ops.py`** — All git calls: branch refs, worktree lifecycle, the measured-tree snapshot, plumbing commits with CLO trailers (ADR-0012), raw commit retrieval, and the diff helpers the Check stage uses.
- **`experiment_history.py`** — Pure parsing and derivation logic. Parses commit messages into `ExperimentRecord`s and the baseline record into a `BaselineRecord`, derives best experiment from history (filtering abandoned commits out of selection), derives the measured parent (commit and score), computes stall count. No I/O. A commit whose `CLO-Outcome` is not `measured` or `abandoned` is not an experiment and is skipped.
- **`stop_check.py`** — `check_stop` decides from history whether a stop condition is met and names the typed completion reason (`converged`, `budget_exhausted`); `target_reached` is the predicate behind the target-score stop.
- **`plugin_context.py`** — Loads manifest/policy from disk, resolves plugin paths, finds experiment branches. Used by CLI commands and the run loop.
- **`secrets.py`** — Loads the manifest's declared env vars and scopes them for the plugin subprocess.
- **`progress.py`** — Emits structured progress events to stderr.

### Prompts (`src/clo/prompts/`)

The experimenter's system prompt and one template per turn kind (`opening`, `check`, `repair`, `evaluation`), loaded with `importlib.resources`. `core/release.py` formats the turn templates; no other module composes feedback text.

---

## Adapters

`PlatformAdapter` is the published adapter contract: the protocol an adapter implements so the loop can run, score and review a platform's plugin without forking the optimizer. An external adapter is built against exactly these members and nothing else in `clo`. Optimus names no adapter consumer; the contract is the whole interface.

The members, their meaning, the execution context, environment scoping, output claims and failure behavior are owned by [the adapter interface](adapter-interface.md); the typed definitions are `PlatformAdapter` and `ExecutionConfig`. The loop calls `scaffold_check` from `clo scaffold-check`; `run` once in the baseline worktree and once per attempt; `has_comparable_output` and `describe_runner_output` to start a repair turn; `evaluate` on a comparable run; `check` as the adapter's part of the Check stage; and `prompt_fragment` for the opening turn.

The layer splits two concerns explicitly:

- **`BasePlatformAdapter`** (`base_adapter.py`) — abstract base every concrete adapter subclasses. It declares the four execution-contract methods (`run`, `evaluate`, `scaffold_check`, `has_comparable_output`) `@abstractmethod`, so a forgotten override fails at class-definition time. It supplies concrete defaults for the rest: `check` returns `[]`, `prompt_fragment` returns `""`, and `describe_runner_output` renders `stdout`/`stderr` and an artifacts summary for adapters whose `RunnerOutput` has no meaningful exit code. Members added to the contract later pick up a default here.
- **`CLISubprocessAdapter`** (`cli_subprocess.py`) — the framework's built-in concrete adapter, used by `examples/invoice-extractor/` and any plugin generated by `clo scaffold`. Implements the two-script plugin contract (`clo/runner.py` + `clo/evaluator.py`) and owns subprocess plumbing for `run` / `evaluate` / `scaffold_check` directly, starting each script with the first `python` on the `PATH` it passes to the child, which can differ from the interpreter `clo` runs on. `has_comparable_output` here is `output.exit_code == 0` — a CLI-subprocess concept, not a framework concept — and `describe_runner_output` adds the exit code.

Adapter discovery is via `registry.py` using `manifest.platform`: a `pkg.mod:Class` string is an explicit import path; a bare name is looked up in the `clo.platforms` entry-point group; unset resolves to `CLISubprocessAdapter`. Every command that needs an adapter (`optimize`, `scaffold-check`, `evaluate`) goes through `load_adapter(manifest, policy)`; nothing instantiates `CLISubprocessAdapter` directly.

An adapter makes no model call of its own through `clo`: the loop reaches the model only through the conversation. A platform that needs a model inside its evaluator brings its own client.

---

## CLI Run Outcomes

`clo optimize` ends in exactly one of the outcomes below. The exit status and the output identify it without reading prose.

| Outcome | Exit | Output | Cause |
|---|---|---|---|
| Completed | 0 | `RunResult` on stdout (JSON object with `--output json`), `status: completed` | A stop condition (`max_iterations`, `target_score`, `no_improvement_after`, `max_abandoned_iterations`), or the conversation's stop decision (`stop_reason: agent_stop`, `completion_reason: converged`, nothing recorded for that iteration). |
| Stopped before iterating | 0 | `RunResult` with `status: aborted`, the typed `completion_reason` and the explanation in `stop_reason` | `missing_inputs` (a value the manifest declares as required for the runner or evaluator is unset or empty, found after the declaration, dirty-surface and endpoint refusals and before any measurement), `baseline_unusable` (the baseline measurement has no usable primary score; nothing is recorded, its output is kept, and a repeat of the run id is refused with `OUTPUT_CLAIMED`) or `run_not_continuable` (the run branch has no usable baseline record; use a new run id). Exit 0 alone does not mean completion: read `status`. |
| Refused | 1 | `CLIError` (`code`, `message`, optional `details`) as JSON on stderr, or `Error: <message>` as text | `DIRTY_SURFACE` (`details.paths`), `INVALID_REV`, `RUN_EXISTS`, `ENDPOINT_UNSUPPORTED` (a hosted `optimizer` configuration), `ENDPOINT_UNCONFIGURED` (the credential variable named by `optimizer.api_key_env` is unset or empty), `DECLARATION_CONFLICT`, the plugin-load error codes, and `OUTPUT_CLAIMED` (an adapter refused an output leaf that already exists). The preflight refusals fire before anything is measured or recorded. `OUTPUT_CLAIMED` fires when an execution claims its leaf and deletes nothing. |
| Halt | 2 | `CLIError` on stderr (`Error: <code>: <message>` as text) | `conversation_halt` with `details.halt_kind` (`api_error`, `authentication_failed`, `deadline_exceeded`, `interrupted_stream` or `unclassified`); `integrity_halt` (the surface that entered a measurement differs from the one to record, for the baseline or an experiment); `infrastructure_halt` (the adapter could not run or score). In process, the loop returns a `RunResult` with the typed `halt`, `status: aborted` and `completion_reason: halted`; the CLI prints the error above at exit 2, not that `RunResult`. |
| Interrupt | 130 | `CLIError` with `code: interrupted` on stderr | The engineer pressed Ctrl-C. See Interrupt above. |

A halt and an interrupt never consume an abandoned-iteration slot, and neither records anything for the iteration in flight. The earlier recorded experiments and markers stay. An abandoned iteration is not an outcome of the command: it is a recorded marker, and the run continues until `max_abandoned_iterations`. A *measured* experiment and an *abandoned* marker are the two recorded outcomes of an iteration. An iteration that ends in a halt, an interrupt or the conversation's stop decision has neither.

**Recovering from a halt or interrupt.** The message names what happened, says nothing was recorded for the iteration in flight, and gives the command to continue: `clo optimize --run-id <run-id>` (plus `--plugin-dir` when one was given), shell-quoted. A halt says to fix the cause first. A baseline halt, and an experiment halt from a platform failure or a measured-surface change, keeps the output its executions claimed, and the same command takes the next attempt number, resuming the same experiment; nothing resubmits itself. `--from` and `--policy` apply only to a new run, so when the run has no branch yet (the baseline failed before recording one) the message instead says to start again with those arguments. The message holds no raw SDK or process text.

---

## Layer Boundaries

Enforced by `tests/test_layer_boundaries.py` — a violation fails CI:

| Layer | May import from |
|---|---|
| `models/` | `models/`, stdlib, third-party |
| `adapters/` | `adapters/`, `models/` |
| `core/` | `core/`, `adapters/`, `models/`, `prompts/` |
| `cli/` | anything |

The package holds only these layers. `core/conversation.py` is the only module that imports `claude_agent_sdk`.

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
        Run["snapshot measured tree\nadapter.run()"]
        Comparable{"has_comparable_output?"}
        Eval["adapter.evaluate()"]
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

    Check -. check_burnout .-> AbandonCommit
    Comparable -. repair_burnout .-> AbandonCommit
    Propose -. "proposal_malformed" .-> AbandonCommit
    Lesson -. "lesson_malformed" .-> AbandonCommit
    Eval -. "primary_missing / malformed / nonfinite" .-> AbandonCommit
    AbandonCommit["Abandoned marker\nCLO-Abandoned / CLO-Attempts\n+ CLO-Measured-Parent"] --> CleanWT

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
3. **Check.** The loop computes the candidate diff against the measured parent and runs the Check stage: the framework floor (surface compliance, then syntax of each changed file), then, if the floor passes, `adapter.check`. A platform with [domain preparation](adapter-interface.md#domain-preparation-in-a-search) also prepares the candidate after the floor and its actual targets and work are compared with the policy's optional `grant`, whatever the platform reports as ready; the grant is never the candidate's and cannot override the floor. The floor is non-suppressible. Any objection goes back as a `check` turn in the same conversation and counts against `check_retry_cap`; a cap of `N` allows `N + 1` attempts. Exhaustion abandons with `check_burnout`.
4. **Run.** After the Check stage passes, the loop snapshots the declared surface (the measured tree) and calls `adapter.run`; a repaired attempt is snapshotted again. A platform with domain preparation runs through the same execution steps an exact directed change uses, and its report is settled against its own receipts, seeds per replica and location, slots and the approved settings and work: an outcome that is not known (missing, unknown, mixed, excess or duplicate receipts, a malformed report, a raised exception) halts and is never resubmitted, and a success claim that clear receipts contradict is a failure to repair. Output the adapter calls non-comparable goes back as a `repair` turn carrying `describe_runner_output`, counted against `repair_attempts_cap` (`N` repair turns, then `repair_burnout`). After a repair turn the candidate passes through the Check stage again with a fresh Check retry allowance. A repair reply that leaves the candidate's measured tree identical to the execution that just failed spends no new execution. It takes no attempt identity, creates no output leaf and still counts as a repair turn. The initial Check still objects to a first candidate with no changes. When no repair turns remain the iteration abandons once with `repair_burnout`, and a changed candidate after an unchanged reply executes once and is measured even when its score is flat. The cap bounds repair turns, so the candidate produced by the last repair turn still executes when it changed.
5. **Evaluate.** The loop calls `adapter.evaluate` and sends the released result as the `evaluation` turn. The conversation replies with a `lesson`. The loop snapshots the worktree again; if it differs from the measured tree the run halts (`integrity_halt`). Otherwise it commits the experiment with the hypothesis and lesson of that attempt and the measured tree (ADR-0012), then closes the conversation. The transcript is not kept.

The Check stage runs inline in the iteration; there is no peer validator and no separate validating agent. `clo scaffold-check` is the adapter's static scaffold check and is distinct from the per-iteration Check stage.

**Tools and permissions.** The conversation has the five file tools (`Read`, `Write`, `Edit`, `Glob`, `Grep`) and the structured reply. It has no shell and no network tools. The client loads no settings, hooks, servers or instruction files from the plugin, and runs in a mode that denies any tool call a rule does not allow. Path-scoped rules allow reads, search and listing anywhere inside the worktree and writes only inside the effective surface (the manifest's surface narrowed by `Policy.surface_constraints`); a symlink whose target leaves the worktree is unreadable and one whose target leaves the surface is unwritable. A denial is returned inside the turn as a tool error: it leaves nothing on disk, does not count against the Check cap, and is bounded only by the turn limit. The permission rules are the first layer of surface enforcement and the diff check is the second: the rules allow every write to the surface, and a change they allow can still fail the floor (invalid syntax, or a change in the diff outside the surface that got past the rules), which comes back as a Check objection. Rules do not rely on a hook, because a hook fails open. One gap remains: `Glob` checks its `path`, not its `pattern`, so an absolute pattern can list the names, never the contents, of files outside the worktree.

---

## Bounds and Exits

Every turn is bounded by a wall-clock deadline (`optimizer.turn_deadline_seconds`) and an SDK turn limit (`optimizer.turn_max_turns`), both from policy. The loop owns the SDK client and can end it at any await point. On every exit the CLI child process is ended, the scratch configuration directory removed, the worktree removed, and the caller's branch and `HEAD` left untouched. An experiment attempt that records nothing also has the output leaves it claimed removed, unless a platform, evaluator or surface-drift halt retains them or a prepared-domain platform settled the attempt. A baseline's claimed leaf is kept. Optimus adds no retry on top of the CLI's own.

| Ending | Outcome | Abandoned slot | Recorded |
|---|---|---|---|
| A failed API call after the CLI's own retries (`is_error`, other than the structured-output retry limit), an authentication failure, a deadline exceeded, an interrupted stream (`error_during_execution` with no application cancel), or an ending the loop cannot classify | Halt: exit 2, `conversation_halt`, `halt_kind` names the ending | Not consumed | Nothing |
| A missing or malformed structured reply (no reply object, one that fails validation, an empty `hypothesis` on a turn that did not stop, an empty `lesson`), including a turn that reaches its turn limit without one and a turn the CLI ends at its structured-output retry limit (`error_max_structured_output_retries`, which arrives with `is_error` true) | Abandon: `proposal_malformed` on the opening, `check` and `repair` turns, `lesson_malformed` on the `evaluation` turn | Consumed | Marker |
| The Check retry cap or the repair cap exhausted | Abandon: `check_burnout` or `repair_burnout` | Consumed | Marker |
| An evaluation with no usable primary score (missing, malformed or nonfinite; zero is usable) | Abandon: `primary_missing`, `primary_malformed` or `primary_nonfinite` | Consumed | Marker |
| The conversation's stop decision | The run ends, exit 0, `stop_reason: agent_stop` | n/a | Nothing |
| An application cancel (`KeyboardInterrupt`) | Interrupt: exit 130 | Not consumed | Nothing |

A usable reply is not a complete conversation. If the SDK client's disconnect raises after a good reply, the loop ends the child process and halts as `unclassified` (`sdk_disconnect_failed`) without the raw exception text, and the reply is not recorded. If the disconnect instead exceeds its grace period, the loop force-ends the child and the reply stands, because the tree comparison, not the close, decides whether it may be recorded. A disconnect that fails while a halt or an interrupt is propagating never replaces it.

A turn is classified from the result's `subtype`, `is_error`, the assistant message's error and whether the application cancelled, never from `subtype` alone: the structured-output retry limit is a malformed reply even though its result sets `is_error`; any other error result is `authentication_failed` when the assistant error says so and `api_error` otherwise; `error_during_execution` is `interrupted_stream`; `success` and `error_max_turns` without a valid reply are a malformed reply; any other subtype is `unclassified`. A halt is never an abandon, so infrastructure failure does not consume `max_abandoned_iterations`, which signals reply quality only. Continuing a halted run with the same run id reuses the experiment id the halt did not consume.

With a structured-output schema the CLI re-prompts after a failed call instead of returning it, and re-prompts a model that answers only in text, so in practice the turn deadline, not the turn limit or `is_error`, ends those turns, as a `deadline_exceeded` halt.

---

## Seams

Three functions are the only path for their data, so a later configuration changes a rule, not its callers.

- **Endpoint** (`core/endpoint.py`). `choose_endpoint(optimizer)` decides the base URL, model and credential for each conversation from the policy's `optimizer` settings, and the endpoint decides the child's environment; the scratch configuration directory is chosen per conversation. The base URL is `optimizer.base_url`, else the caller's `ANTHROPIC_BASE_URL`; the credential is read from the variable `optimizer.api_key_env` names. The child's environment clears inherited switches that would redirect it (cloud-provider modes, other credentials, model overrides). A hosted configuration (`optimizer.hosted`) and a missing credential are refused before anything is measured. The scratch configuration directory is fresh for each conversation and removed when it closes. These settings are local requests to the Claude CLI child and enforce nothing about the network. The seam sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` and passes the base URL, but it cannot verify where requests go. `endpoint_name` is a label for the audit record and is never checked against the real destination. `turn_max_turns` bounds a turn's steps, and a step can involve more than one request, so no setting caps request count. Destination and volume are enforced outside `clo`.
- **Release** (`core/release.py`). Every turn the conversation receives is built here from a typed feedback input, and `Released` is built nowhere else. In this release it forwards numbers, constraint statuses, identifiers, `evidence_ref`, the Check objections and the adapter's runner-failure description; `EvaluationResult.details` is not a field of any input type, so it cannot be forwarded by accident. A different rule replaces this module's, not its callers.
- **Audit** (`core/audit.py`). Every conversation turn passes one hook that appends a record of run, experiment, conversation role, endpoint name, outcome (`completed`, `failed` or `cancelled`) and duration, and no prompt, response or file content, to `clo/output/<run-id>/audit.jsonl`. The role field is a fixed label, always `experimenter`, naming the one conversation that calls the model. It carries no configuration. It is a run output and is never committed. A failed append never replaces the cancellation or failure already in flight.

---

## Git-Backed Experiment Lineage

Every experiment is a git commit on a dedicated branch. No database, no state file.

```mermaid
gitGraph
    commit id: "main"
    branch clo/experiments/run-20260511-143022
    commit id: "baseline (policy snapshot)"
    commit id: "exp-001: field_f1 0.780→0.812 measured"
    commit id: "exp-002: field_f1 0.812→0.846 measured ★ best"
    commit id: "exp-003: abandoned (check_burnout)"
    commit id: "exp-004: field_f1 0.846→0.839 measured"
```

`clo apply` does not merge the branch. It installs exp-002's surface into the engineer's working tree, for the engineer to review and commit.

**Experiment record.** Each completed experiment is one commit whose tree is the starting tree with the declared surface replaced by the measured tree, the snapshot taken before the adapter ran, additions and deletions included. Commits are created by plumbing on the run branch ref (ADR-0012); the primary checkout is never switched to the run branch and nothing is staged outside `manifest.surface`, so run output (`clo/output`), traces and unrelated files cannot enter the record. The iteration takes the snapshot after the Check stage passes, before each `adapter.run`; the run loop snapshots the worktree again before committing and halts the run (`integrity_halt`) if the two differ.

**Baseline record.** The first commit on the run branch carries the baseline measurement (`CLO-Baseline: measured`, the primary score and the full metrics block). It is not an experiment: `derive_experiment_log` skips it. A restart reads it instead of measuring again. A run branch without it cannot be continued. The baseline is measured in a worktree at the starting tree (see Run start), so what is measured is what is recorded: uncommitted surface edits are refused rather than measured. The baseline commit also stores `CLO-From` and a snapshot of the run's policy.

**Reading a run branch.** `find_latest_experiment_branch` considers local `clo/experiments/*` heads and remote-tracking `refs/remotes/<remote>/clo/experiments/*` refs, so a fresh clone with no local branch works. The latest run is the greatest run id (ids embed a timestamp). A local head wins over a remote-tracking ref of the same run id; among remotes `origin` comes first, then alphabetical. `history`, `show`, `runs` and the search commands share this discovery; `history` and `show` can also select a run by id with `--run`. Reading needs no manifest or policy and adopts nothing: a clone continues a remote run only after the engineer creates the local `clo/experiments/<run-id>` branch from its remote-tracking ref, and then `clo optimize --run-id <run-id>` and `clo apply` use it under the checkout's own policy.

**Listing runs.** `clo runs` lists every run id found by that discovery, sorted by run id, each read from its preferred ref. Text prints one line per run; JSON is a list of `{run_id, ref, measured, abandoned, baseline}`. `measured` and `abandoned` count the run's experiment records. `baseline` is the run's baseline record (`commit_sha`, `primary_metric`, `primary_score`, `metrics`, `constraints`, `eligible`, `evidence_ref`, `evidence_available`), or `null` and `no baseline record` in text for a branch with none; it is never filled in from experiments. A recorded score of `0.0` is shown as `0.0`. `evidence_available` is the same local check `show` and `history` use: it asks whether the recorded relative path exists in this checkout, never reads its contents, and never changes a score.

**`clo apply` selection and install.** The baseline is a candidate: `derive_apply_target(history, baseline, policy)` in `experiment_history` returns the best eligible measured experiment under the objective's direction only when its primary score is strictly better than the baseline's, with no `improvement_epsilon`; when the baseline is infeasible, any feasible best is returned whatever its score. A score of `0.0` is compared as a score. A missing baseline record is a refusal, decided before the working tree is touched. Installing makes each declared `manifest.surface` path equal to the winning commit's tree: files are written from the commit, and files under the surface path that are absent from it are deleted unless Git ignores them. File contents, the executable bit and symlinks follow the commit; a working-tree symlink is replaced, never written through, and a file or directory that blocks a path inside the surface is replaced. An install that fails part-way raises `APPLY_FAILED` naming the paths already written and deleted. Nothing outside the surface is read or written, so run output, traces and the engineer's other edits stay. The manifest and policy come from the working tree being applied to.

**Measured parent.** The most recent eligible measured experiment with a score, or the baseline when there is none. Its tree is the next iteration's starting tree: the candidate worktree is created at the measured parent's commit, so an ineligible result is not carried forward. Its score and metric vector are the next experiment's `primary_before` and `metrics_before`, including `0.0`; a regression is carried forward. Every experiment records its measured parent's full commit id in `CLO-Measured-Parent`; this is independent of Git ancestry, because each commit's Git parent is the branch tip, which after an ineligible experiment is not the measured parent. To compare an experiment with its input, diff `CLO-Measured-Parent` against the experiment's commit; `clo show` does this. Abandoned commits are empty commits with their parent's tree. The starting-tree rule is provisional.

**Evaluation constraints.** `EvaluationResult` carries `constraints` (a mapping from constraint name to `passed`, `failed` or `unverified`, empty by default) and `evidence_ref` (an opaque single-line adapter pointer, `None` by default) beside `aggregate_metrics`. `details` stays adapter-private: it is not committed to a trailer or shown by `clo` beyond today's output, and nothing added to the result holds prose. A malformed constraint name or `evidence_ref` makes the evaluation invalid at the existing validation seam, so a malformed result is never silently feasible. `ExperimentRecord` and `BaselineRecord` carry the same two fields, and each of the three models has an eligibility check: eligible when every status is `passed`, and when there are none. A result without constraints behaves exactly as before.

*Eligibility before score.* An ineligible result (any status other than `passed`, `unverified` included) is a measured experiment: it is committed with its metrics and statuses, and its outcome is `measured`, as for any usable result. Eligibility is then checked before score everywhere a score is compared:

- The measured parent is the most recent eligible measured experiment with a score, else the baseline.
- `derive_best_experiment` considers only eligible measured experiments, so `target_score` is reached only by an eligible best.
- `derive_apply_target` installs the best eligible experiment when it is strictly better than an eligible baseline, and installs it regardless of score when the baseline is ineligible. Otherwise it returns `NoImprovement`, whose one-line `detail` contains the word "infeasible" exactly when a measured experiment or the baseline is ineligible.
- `derive_stall_count` counts an ineligible measured result as a non-improving iteration: it increments the stall count and never resets it. An eligible improving result resets it.

*Commit record.* Experiment and baseline commits carry one `CLO-Constraint: <name>=<status>` trailer per constraint, and `CLO-Evidence: <ref>` when `evidence_ref` is set; with neither, no trailer is written. A commit without them parses as having no constraints. A trailer whose status is outside the closed set reads as `unverified`, and one without a name is ignored, so damage never makes a result eligible. `clo history` appends ` [name=status, ...]` to an experiment's line, `clo show` prints `Constraints:`, `Eligible:` and `Evidence:` lines (`Evidence:` says whether the reference is available in this checkout), and the JSON output carries `constraints`, `eligible`, `evidence_ref` and `evidence_available` on each record. A missing local file never invalidates a recorded metric. These renderings live in `cli/constraint_render.py` and `cli/evidence.py`.

Commit messages carry structured CLO trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Outcome`, `CLO-Primary-Metric`, `CLO-Primary-Before`, `CLO-Primary-After`, `CLO-Measured-Parent`, `CLO-Check-Retries`, `CLO-Repairs`, `CLO-Output-Dir`) for machine-parseable history queries, and a fenced `clo-metrics` block with the full metric vectors before and after. A hypothesis or lesson is written only when the experiment has one. The "best" experiment is derived at query time from eligible `outcome == "measured"` commits; abandoned commits are filtered out of selection.

**Abandoned marker.** An abandoned marker says which experiment stopped, at which stage, why and which measured parent stays in effect, and it holds none of the rejected edit or transcript (ADR-0012). It has no body: its tree is the tip's tree and its facts are trailers. `CLO-Abandoned: <reason>` names the reason (`proposal_malformed`, `lesson_malformed`, `check_burnout`, `repair_burnout`, or `primary_missing`, `primary_malformed`, `primary_nonfinite` when the evaluation has no usable primary score); `CLO-Attempts: <n>` is the number of Check attempts or repairs that ran out, absent for a malformed reply or an unusable primary score. The *stage* is a pure function of the reason, not stored: `proposal_malformed` is `propose`, `check_burnout` is `check`, `lesson_malformed` and the `primary_*` reasons are `evaluate`, `repair_burnout` is `repair`. A reason outside this set, such as one a later or earlier release wrote, is read as recorded with no stage and is never mapped to an active one. The *measured parent* is recorded by `CLO-Measured-Parent` (its commit: the latest eligible measured experiment's, else the baseline record's) and by `CLO-Primary-Before` with `CLO-Primary-Metric` (its score), the same trailers an experiment commit uses.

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

**Interrupt and restart.** An interrupt (`KeyboardInterrupt`, or cancellation of the loop) during an iteration commits nothing. The experiment commit and the marker are each a single compare-and-swap `update-ref`, so an attempt is recorded whole or not at all, and an interrupt after the commit leaves a completed experiment. The loop removes the attempt's worktree, as for any exit, and only the output leaves the attempt claimed that neither a halt nor a settled prepared-domain attempt retains, plus its experiment directory `clo/output/<run-id>/<exp-id>` if that leaves it empty, then re-raises. It never switches the caller's branch. No production code checks out or creates a branch, and a test scans for it.

A restart works from committed history alone and begins a fresh conversation. The next experiment id and its `primary_before` come from the commits, so a restart leaves no gap, duplicate or trace. A start first discards what an unrecorded attempt left behind a registered worktree, including after a kill that ran no cleanup. That covers the registered worktrees `.clo-worktrees/wt-<run-id>-exp-*` and `wt-<run-id>-baseline`, and the claimed leaves of each such worktree's experiment when no commit records it and neither a halt nor a settled prepared-domain attempt retained them. A registered orphaned worktree is the only evidence that identifies an unrecorded experiment, so an output directory that no commit names is never removed on registration alone. `cleanup_orphaned_worktrees` spares the active run id, so discarding the run's own leavings is a separate step.

A halt returns a `RunResult` with `halt` set and records nothing. A platform or evaluator failure, or a drift of the measured surface, retains every leaf the experiment's iteration claimed, partial files and earlier repairs included, and a refused claim protects the leaves claimed before it. A conversation halt and an agent stop discard that iteration's claims, as an interrupt does, except an attempt a prepared-domain platform settled as succeeded or failed, which stays with its record and takes no experiment slot. A repeat under the same run id resumes the retained experiment in a fresh conversation and numbers its attempts after the highest recorded claim, so retained attempts keep their bytes and numbers. A baseline's leaf, partial output included, is kept after a halt, an interrupt or a kill, with the same numbering. A leaf with no recorded claim is never skipped, moved or deleted.

**Limits of that cleanup.** Cleanup removes only the leaves an exiting iteration claimed and the claimed leaves of an experiment a registered orphaned worktree names. A process lost abruptly after its worktree was removed and before its commit leaves no registered worktree, so nothing identifies the attempt as interrupted and its output is not discarded. When the attempt had recorded its claim, the output and the claim stay and the restarted experiment numbers after them. A leaf with no recorded claim belongs to no known producer. That includes a baseline leaf and one an adapter made without `claim_output_leaf`. Claiming it is refused with `OUTPUT_CLAIMED`, which deletes nothing, and the engineer moves it before repeating the command. A run branch without a usable baseline record needs a new run id (`run_not_continuable`).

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

Manifest metadata has a stated purpose. The surface entries' `id`, `kind`, `path`, `directory` and `description` drive permissions, `surface_constraints` and the opening turn. `runtime.entrypoint` is what the built-in runner executes. The plugin `id` and `name` and `runtime.type` (set by `--runtime` on `clo init` and `clo scaffold`) are labels for readers and records. They select no behavior.

**Framework-imposed path conventions.** Two paths the iteration constructs
unconditionally and passes into `adapter.run()` via `ExecutionConfig` —
adapters inherit these whether they want to or not:

- `policy_path` — a copy of the run's selected policy inside the execution
  checkout (`<worktree>/clo/policy.yaml`; the baseline gets a temporary
  snapshot of the same bytes). The location is framework-driven
  (`core/iteration.py`), not adapter-derived; in a run
  started with `--policy` it holds that file's snapshot. Adapters
  that scaffold their own plugin layout MUST keep `policy.yaml` at this
  path. If a future external adapter wants policy elsewhere, this becomes
  an adapter hook.
- `trace_dir = <worktree>/clo/traces/` — worktree-scoped and intentionally
  ephemeral, torn down with the worktree. Distinct from the plugin-rooted
  `ExecutionConfig.experiment_dir`, `<plugin>/clo/output/<run-id>/<exp-id>/`,
  which survives checkout removal and holds each attempt's output leaf.

---

## Error Handling

The exits that end or halt a run are in Bounds and Exits. These conditions complete inside an iteration or abort the run:

| Category | Trigger | Behavior |
|---|---|---|
| **Check failure** | A framework-floor objection (surface, syntax), a domain objection (grant, input or platform blocker) or an `adapter.check` objection, within `check_retry_cap` | Every objection goes back to the conversation as a `check` turn. On burnout: abandoned marker with `CLO-Abandoned: check_burnout` (stage `check`) and `CLO-Attempts`; no objection text. |
| **Execution failure** | The adapter reports no comparable output (runner timeout, non-zero exit, anything `has_comparable_output` rejects) | A `repair` turn carries `describe_runner_output` back to the conversation, up to `repair_attempts_cap` times. A reply that leaves the candidate unchanged spends a repair turn and no execution. On burnout: abandoned marker with `CLO-Abandoned: repair_burnout` (stage `repair`) and `CLO-Attempts`; no diagnosis. |
| **Malformed reply** | A missing or invalid structured reply | Abandoned marker with `CLO-Abandoned: proposal_malformed` or `lesson_malformed`; no raw output. |
| **Unusable measurement** | The evaluation has no usable primary score | Abandoned marker with `CLO-Abandoned: primary_missing`, `primary_malformed` or `primary_nonfinite`, stage `evaluate`; the prior measured parent stays in effect. A baseline with no usable primary score aborts the run before a conversation opens (`baseline_unusable`), keeps its output and refuses a repeat of that run id. |
| **Infrastructure failure** | The adapter cannot run or score, or a domain execution's outcome is not known (`infrastructure_halt`), or the surface at commit time differs from the measured tree (`integrity_halt`) | Halt, exit 2. Last committed experiment is the recovery point. |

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

## Non-Goals

Explicit non-goals — things `clo` deliberately does not attempt and which a design review should not flag as gaps:

- **No mutable promotion state.** The "best" experiment is derived from history at query time. There is no `best.json` or `current.txt`.
- **No database.** Experiment history, baselines, and lineage live entirely in git commits.
- **No regression detection across non-surface files.** The optimizer only reasons about files declared in `manifest.surface`. Behavioral regressions in protected files (schemas, contracts) are out of scope by design — surface boundary is a hard constraint.
- **No cost or token-budget enforcement.** Observability and budget enforcement are adapter-side and endpoint-side concerns. The audit record holds durations and outcomes, not tokens or spend; the framework does not aggregate token usage or stop runs on USD spend.
- **No parallel iterations within a run.** The outer loop is strictly sequential — each iteration sees the prior iteration's commit before it begins. Parallelism, if needed, is a multi-run concern handled outside `clo`.
- **No mid-iteration resumability.** Resume granularity is the last committed experiment. A restart begins a fresh conversation from committed history and never recovers a partial conversation or agent state.
- **No framework memory side-channel.** The conversation learns of prior experiments only from the released projection in its opening turn. The framework writes no durable state directory between iterations and offers no hook for one.
- **No signal handling, concurrency, or pause and resume in the loop.** The loop can end a turn at any await point and treats `KeyboardInterrupt` as an interrupt, but it wires no signals to it, and it does not pause a run mid-iteration.
- **No hosted configuration.** The endpoint seam refuses a hosted `optimizer` configuration; hosted reasoning and its release rule are not part of this release.
