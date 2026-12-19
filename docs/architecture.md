# Architecture

## System Overview

`clo optimize` adds commits to a named, existing local branch. Each commit is one **try**: one pass of build, check, render, repair, evaluate and commit. With an instruction the command makes one try, a **change**. Without one it loops over tries, an **experiment**, until a stop condition in the policy is met. With `--experiment` an instruction instead directs the experiment's first try. Each try opens one experimenter conversation on the Claude Agent SDK, bound to a worktree at the branch tip. The conversation edits files and replies with structured output. The loop owns everything else: the Check stage, the runner, the evaluation, the commit, and the decision to retry, abandon or halt. The adapter supplies the platform-specific parts through the published contract (see Adapters).

Optimus never switches a branch. It creates one only when `clo start` starts an empty project, and deletes one only when `clo integrate` integrates it. Otherwise the operator names the branch and chooses what to do with its commits.

```mermaid
graph TB
    subgraph CLI["CLI Layer (Typer)"]
        optimize["clo optimize"]
        evaluate["clo evaluate"]
        scaffold_check["clo scaffold-check"]
        history["clo history / show"]
        startcmd["clo start / integrate"]
    end

    subgraph Core["Core Layer"]
        runloop["run_loop.optimize()"]
        iteration["iteration (one conversation per try)"]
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
    history --> exphistory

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

Thin Typer commands. Each command loads the manifest and policy, delegates to core or adapter functions, and prints structured output. All commands support `--output json`. The CLI never contains business logic. Output contract: exit 0 = success with the bare typed result as JSON on stdout; non-zero exit = a `CLIError` (`code`, `message`, optional `details`) as JSON on stderr; exit code 2 is reserved for halts (see CLI Run Outcomes). `CLIError` is declared in `src/clo/models/cli.py`.

**`clo optimize`.** `clo optimize --branch NAME [--instruction TEXT [--experiment]] [--file DEST=SOURCE]... [--plugin-dir DIR]`.
- `--branch` is required and names an existing local branch (`BRANCH_NOT_FOUND` otherwise). The manifest and the policy are read from the branch tip, not from the caller's checkout.
- `--instruction` present means one try, a change. Absent means the experiment loop under the policy's stop conditions. With `--experiment` the instruction does not make a change: the experiment runs, and its first try follows the instruction. The instruction applies to each try until the experiment's history holds a try that was not abandoned, so an abandoned first try is recorded as a marker and tried again within the abandon limit, and a restart after the first try does not apply it twice. The first try behaves as an instructed change (an empty edit is allowed, and the opening turn carries the instruction), counts as an iteration, and the stop conditions are checked as usual. The instruction is not part of the goal hash. `--experiment` without `--instruction` changes nothing.
- `--file DEST=SOURCE` is repeatable. SOURCE's bytes, binary included, are written to the repository-relative DEST in each try's worktree and included in that try's commit. A DEST that is absolute, leaves the repository, or lies in `.git`, `clo/output` or `.clo-worktrees` is refused. The conversation may edit a supplied file only when the manifest surface already contains it, and the empty-candidate check compares against the supplied state. A `clo/policy.yaml` supplied this way is the policy for the run, and it is the `policy_path` the runner and evaluator receive. The core knows no platform file names.
- A run refuses to start when the branch is checked out in this repository with tracked or untracked changes (`DIRTY_CHECKOUT`), or checked out in another worktree (`BRANCH_IN_USE`; detached worktrees do not count). `clo/output` and `.clo-worktrees` are output and do not count.
- One run at a time per project: a lock (`flock` on `.clo-worktrees/run.lock`) refuses a second run with `RUN_IN_PROGRESS`. The operating system drops the lock when the process dies.

**Reading history.** `clo history --branch NAME` lists the recorded tries on a branch, and `clo show SHA` prints one. Both read the commit trailers and need no manifest or policy. `clo show` prints the try's facts: outcome, metrics, `Constraints:`, `Eligible:`, `Evidence:` (which says whether the reference is available in this checkout) and its diff. For an abandoned try it prints the stage, the reason and the attempt count, and no objection text, model output or diagnosis. With `--output json` the object is the `ExperimentRecord` dump plus `diff`; `abandon_stage` is read from `CLO-Stage`. `clo history` prints one line per try and its JSON is a list of the same record dump. The `RunResult` printed by `clo optimize --output json` carries the same records. A missing local evidence file never invalidates a recorded metric. These renderings live in `cli/constraint_render.py` and `cli/evidence.py`.

| Command file | Subcommand |
|---|---|
| `init_cmd.py` | `clo init` |
| `scaffold_cmd.py` | `clo scaffold` |
| `scaffold_check_cmd.py` | `clo scaffold-check` |
| `evaluate_cmd.py` | `clo evaluate` |
| `optimize_cmd.py` | `clo optimize` |
| `history_cmd.py` | `clo history` |
| `show_cmd.py` | `clo show` |
| `start_cmd.py` | `clo start` |
| `integrate_cmd.py` | `clo integrate` |

**`clo start`.** `clo start --platform NAME --project TEXT [--plugin-dir DIR]` creates the Git repository of an empty project with one setup commit on `main` that holds only `clo/manifest.json`, which the platform's optional `bootstrap(project_name)` hook supplies in memory. The commit has no CLO trailers and is not a card. Everything that can refuse runs before the first write: a platform without the hook, an invalid manifest, a blank name, and an existing `.git` or `clo` leave the directory as it was (`START_REFUSED`). A failed Git step removes what it made, so the command can be run again. `clo/output/` and `.clo-worktrees/` are listed in the new repository's `.git/info/exclude`, so the first `clo optimize --branch main` finds a clean checkout.

**`clo integrate`.** `clo integrate --branch NAME --into NAME --message TEXT [--plugin-dir DIR]` is for a branch the operator approved. It involves no model, render, evaluation or policy and runs under the project lock. It refuses with exit 1 and changes nothing when the message is blank (`MESSAGE_REQUIRED`), when either branch is missing (`BRANCH_NOT_FOUND`), when the branch is the target or adds nothing (`NOTHING_TO_INTEGRATE`), when the target's tip is not an ancestor of the branch (`TARGET_MOVED`), when the target is checked out here with uncommitted work (`DIRTY_CHECKOUT`), when the branch is checked out anywhere or the target in another worktree (`BRANCH_IN_USE`), and when the latest non-abandoned card with output among the commits the branch adds does not have exactly the branch tip's tree, so the result was never rendered (`NOT_RENDERED`). The new commit has the target's tip as its only parent and the branch tip's tree. Its subject is `clo-integrate: <first line of the message, at most 60 characters>` and the whole message is the `Hypothesis:` section. The metrics, constraints, evidence, output directory, run and experiment trailers are those of that latest card, and there is no `CLO-Goal`, so `clo history` and `clo show` read it as a card. A checked-out target follows the commit as it does for a change. The branch is deleted only after the target moved, by compare-and-swap on its tip; when the target cannot move the command reports `BRANCH_MOVED` and keeps the branch. The JSON result is `commit_sha`, `into`, `deleted_branch` and `output_subpath`.

### Models (`src/clo/models/`)

Pydantic v2 data models shared across all layers. No behavior, no imports from other `clo` modules.

| Model module | Contents |
|---|---|
| `manifest.py` | `Manifest` — plugin identity, runtime, optimization surface, secrets, platform config |
| `policy.py` | `Policy`, `ObjectiveConfig`, `StopConditions`, `SurfaceConstraints`, `OptimizerConfig` (the endpoint, the per-turn deadline and the per-turn SDK turn limit) |
| `experiment.py` | `ExperimentRecord` — a try parsed from git commit trailers; `outcome: measured \| unscored \| abandoned`. It carries `constraints`, `evidence_ref` and an `eligible` property (see Git-Backed History). An abandoned record carries `abandon_reason`, `abandon_attempts` and `abandon_stage`. `evaluator_feedback` is held in memory for tries of the running process and is never written to a commit. |
| `evaluation.py` | `EvaluationResult` (metrics, `constraints`, `evidence_ref`, `feedback`, adapter-private `details`), `ConstraintStatus`, `RunnerOutput`, `ExecutionConfig`, `ValidationError` |
| `conversation.py` | `TurnReply` — the one structured reply shape the conversation returns (`hypothesis`, `stop`, `lesson`); `CheckContext` — what the loop tells an adapter's `check` about the candidate; `CheckObjection` — one objection an adapter's `check` returns |
| `cli.py` | `CLIError` |

### Core (`src/clo/core/`)

Deterministic orchestration and the conversation driver. `core/` may import `models/`, `adapters/` and `prompts/`; it never imports `cli/`.

- **`run_loop.py`** — `optimize()` takes the project lock and the dirty-checkout refusal, then drives the tries. Each try: read the branch tip, create a worktree at it, write the supplied files, run one iteration, build an `ExperimentRecord` from the terminal, commit the tree the iteration snapshotted before the render (ADR-0012). It maps a halting turn to `ConversationHalt` on `RunResult.halt`. Any exit that leaves no commit removes the try's output directory. At startup, under the lock, every registered worktree in `.clo-worktrees` is an orphan: it is removed along with its `clo/output/<run>/<exp>` directory, and nothing else is touched.
- **`iteration.py`** — One try as one conversation (`run_conversation_iteration`): the opening turn, the Check stage and its `check` turns, the runner and its `repair` turns, the evaluation and the `evaluation` turn. Returns an iteration terminal (`SuccessEvalOutput | AbandonSignal`) or `AgentStop`; a halting turn propagates as `TurnFailed`.
- **`conversation.py`** — The only module that imports `claude_agent_sdk`. `open_conversation` opens the SDK client for one worktree and closes it on every exit; `Conversation.send` accepts only a `Released` turn, bounds it with the turn deadline, classifies a failed turn and passes the audit hook around it.
- **`endpoint.py`**, **`release.py`**, **`audit.py`** — The three seams (see Seams).
- **`permission_scope.py`** — Derives the path-scoped permission rules from the worktree, the effective surface and the symlinks in the worktree.
- **`proposer_precheck.py`** — The Check stage's framework floor: surface compliance and syntax (`check_surface_compliance`, `check_syntax`) and the effective surface (`resolve_effective_surface`).
- **`git_ops.py`** — All git calls: worktree lifecycle, the surface snapshot, plumbing commits with CLO trailers (ADR-0012), branch advance, raw commit retrieval, and the diff helpers the Check stage and the history projection use.
- **`experiment_history.py`** — Pure parsing and derivation. Parses commit messages into `ExperimentRecord`s, derives the experiment's history, the best try and the stall count. No I/O. A commit with no `CLO-Outcome` is not a try and is skipped, so commits written by other tools and by older releases are ignored.
- **`stop_check.py`** — `check_stop` decides from the experiment's history whether a stop condition is met and names the typed completion reason (`converged`, `budget_exhausted`); `target_reached` is the predicate behind the target-score stop.
- **`plugin_context.py`** — Loads the manifest and policy from a revision of the repository (`git show rev:path`) or a supplied policy file, and resolves plugin paths.
- **`secrets.py`** — Loads the manifest's declared env vars and scopes them for the plugin subprocess.
- **`progress.py`** — Emits structured progress events to stderr.

### Prompts (`src/clo/prompts/`)

The experimenter's system prompt and one template per turn kind (`opening`, `check`, `repair`, `evaluation`), loaded with `importlib.resources`. The opening template takes the task: an instruction block for a change ("apply it; if it asks for no edit, make none") or the experiment text. `core/release.py` formats the turn templates; no other module composes feedback text.

---

## Adapters

`PlatformAdapter` is the published adapter contract: the protocol an adapter implements so the loop can run, score and review a platform's plugin without forking the optimizer. An external adapter is built against exactly these members and nothing else in `clo`. Optimus names no adapter consumer; the contract is the whole interface.

The members, their meaning, the execution context, environment scoping, output and failure behavior are owned by [the adapter interface](adapter-interface.md); the typed definitions are `PlatformAdapter` and `ExecutionConfig`. The loop calls `scaffold_check` from `clo scaffold-check`; `run` once per attempt; `has_comparable_output` and `describe_runner_output` to start a repair turn; `evaluate` on a comparable run; `check` as the adapter's part of the Check stage; and `prompt_fragment` for the opening turn.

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
| Completed | 0 | `RunResult` on stdout (JSON object with `--output json`), `status: completed`, with `branch` | A change was committed (`completion_reason: changed`); or an experiment met a stop condition (`max_iterations`, `target_score`, `no_improvement_after`, `max_abandoned_iterations`); or the conversation's stop decision (`stop_reason: agent_stop`, `completion_reason: converged`, nothing recorded for that try). |
| Refused | 1 | `CLIError` (`code`, `message`, optional `details`) as JSON on stderr, or `Error: <message>` as text | `BRANCH_NOT_FOUND`, `DIRTY_CHECKOUT`, `BRANCH_IN_USE` (the branch is checked out in another worktree), `BRANCH_MOVED` (a try's commit could not reach the branch, for example because the operator edited an overlapping file or the tip moved: the commit and the try's output are kept and both are named in the message), `RUN_IN_PROGRESS`, `missing_inputs` (a value the manifest declares as required for the runner or evaluator is unset or empty), `change_abandoned` (a change ended with no commit: the Check retries or repair turns ran out, a reply was malformed, or the conversation stopped), `ENDPOINT_UNCONFIGURED` (the credential variable named by `optimizer.api_key_env` is unset or empty), `OUTPUT_CLAIMED` (an adapter refused an output leaf that already exists), `DECLARATION_CONFLICT`, and the plugin-load error codes. The preflight refusals fire before anything is measured or recorded. |
| Halt | 2 | `CLIError` on stderr (`Error: <code>: <message>` as text) | `conversation_halt` with `details.halt_kind` (`api_error`, `authentication_failed`, `deadline_exceeded`, `interrupted_stream` or `unclassified`); `infrastructure_halt` (the adapter could not run, or an experiment's evaluator is broken: see Bounds and Exits). In process, the loop returns a `RunResult` with the typed `halt`, `status: aborted` and `completion_reason: halted`; the CLI prints the error above at exit 2, not that `RunResult`. |
| Interrupt | 130 | `CLIError` with `code: interrupted` on stderr | The engineer pressed Ctrl-C. |

A halt and an interrupt never consume an abandoned-iteration slot. Neither commits anything for the try in flight, and its output is removed. Earlier commits stay. In an experiment an abandoned try is not an outcome of the command: it is a recorded marker, and the loop continues until `max_abandoned_iterations`. A change has no marker: with an instruction and no `--experiment`, an abandon or the conversation's stop decision ends the command at exit 1 with no commit. In an experiment's instructed first try, an abandon is a marker, and the conversation's stop decision ends the command as it does for a change.

A run that exits 1, 2 or 130 can be repeated as is: the branch holds only what was committed, and nothing else is left behind. The message names what happened and says nothing was recorded for the try in flight. A halt says to fix the cause first. The message holds no raw SDK or process text.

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
    Start([clo optimize --branch]) --> Refuse{"Branch exists,\nlock free,\ncheckout clean?"}
    Refuse -->|No| Refused["BRANCH_NOT_FOUND / RUN_IN_PROGRESS /\nDIRTY_CHECKOUT / BRANCH_IN_USE, exit 1"]
    Refuse -->|Yes| Cleanup["Remove orphaned worktrees and their output"]
    Cleanup --> CheckStop{"Experiment: stop\ncondition met?"}

    CheckStop -->|No| CreateWT["Create worktree at the branch tip\nwrite supplied files"]
    CreateWT --> Open["Open one conversation\nopening turn: task, surface, recent cards"]

    subgraph Iteration["One try (one conversation)"]
        direction TB
        Propose["Conversation edits files\nreplies: hypothesis or stop"]
        Check{"Check stage\nfloor + adapter.check()"}
        Run["snapshot surface tree\nadapter.run()"]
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
    Lesson --> Commit["Commit the snapshot tree on the tip\nmeasured, or unscored"]
    Commit --> CleanWT["Close conversation; remove worktree"]
    CleanWT --> More{"Instruction?"}
    More -->|"yes: one try"| Done
    More -->|no| CheckStop

    Check -. check_burnout .-> Failed
    Comparable -. repair_burnout .-> Failed
    Propose -. "proposal_malformed" .-> Failed
    Failed{"Instruction?"} -->|no| AbandonCommit["Empty marker commit\nCLO-Abandoned / CLO-Stage"]
    Failed -->|yes| NoCommit["change_abandoned, exit 1\nno commit, output removed"]
    AbandonCommit --> CleanWT

    Propose -. "stop decision" .-> AgentStop["agent_stop\nnothing recorded for the try"]
    Iteration -. "Ctrl-C" .-> Discard["Interrupt: nothing committed,\noutput removed, exit 130"]
    Iteration -. "halting turn ending" .-> Halt["Halt: exit 2 + structured stderr"]

    CheckStop -->|"max_iterations\ntarget_score\nno_improvement\nmax_abandoned_iterations"| Done([RunResult])
```

---

## The Try

A try is one experimenter conversation on a worktree created at the branch tip. The conversation edits the worktree with built-in file tools; the loop does everything that decides what is recorded.

1. **Open.** The loop opens the conversation (see Seams for the endpoint) and sends the opening turn: the task (the instruction, or the experiment's objective with the primary metric and direction), the effective surface, a released projection of the latest 10 recorded tries on the branch and the adapter's `prompt_fragment()`. The projection holds, for each try, the idea, outcome, failure reason and stage, score, constraint statuses, lesson, a bounded diff (4000 characters) and, for a try made in this process, the evaluator's feedback. Whatever made a card, a change or an experiment, it is projected the same way. The conversation has no history tool: the projection is all it learns of earlier tries. Constraint names are not announced up front, because without a baseline they are unknown until the first evaluation.
2. **Propose.** The conversation reads and edits the worktree and replies with a structured `TurnReply`: a `hypothesis`, or `stop: true` when no further change is worth trying. A stop decision ends the try before any edit is evaluated and ends the run.
3. **Check.** The loop computes the candidate diff against the branch tip, minus the supplied files, and runs the Check stage: the framework floor (surface compliance, then syntax of each changed file), then, if the floor passes, `adapter.check`. The floor is non-suppressible. Any objection goes back as a `check` turn in the same conversation and counts against `check_retry_cap`; a cap of `N` allows `N + 1` attempts. Exhaustion abandons with `check_burnout`. An empty diff is an objection in an experiment. With an instruction (a change, or an experiment's instructed first try) it passes without calling `adapter.check`: the instruction may ask for no edit, and the try is a re-run that commits an unchanged tree with new output.
4. **Run.** After the Check stage passes, the loop snapshots the declared surface plus the supplied files (the *surface tree*) and calls `adapter.run`; a repaired attempt is snapshotted again. Output the adapter calls non-comparable goes back as a `repair` turn carrying `describe_runner_output`, counted against `repair_attempts_cap` (`N` repair turns, then `repair_burnout`). After a repair turn the candidate passes through the Check stage again with a fresh Check retry allowance. A repair reply that leaves the surface tree identical to the execution that just failed spends no new execution. It takes no attempt identity, creates no output leaf and still counts as a repair turn. When no repair turns remain the try abandons once with `repair_burnout`, and a changed candidate after an unchanged reply executes once and is measured even when its score is flat. The cap bounds repair turns, so the candidate produced by the last repair turn still executes when it changed.
5. **Evaluate.** The loop calls `adapter.evaluate` and sends the released result as the `evaluation` turn. The conversation replies with a `lesson`. The loop commits the surface tree snapshotted before the render, with the hypothesis and lesson of that attempt (ADR-0012), then closes the conversation. The transcript is not kept.

Output is never thrown away because scoring or the lesson failed afterwards. Once the runner produced usable output the try is committed. An evaluation with no usable primary score (missing, malformed, nonfinite or `unjudged`) commits as `unscored`. A failed, malformed or timed-out evaluation turn commits with no lesson. Only an interrupt, or a failure before usable output, leaves no commit.

The Check stage runs inline in the try; there is no peer validator and no separate validating agent. `clo scaffold-check` is the adapter's static scaffold check and is distinct from the per-try Check stage.

**Tools and permissions.** The conversation has the five file tools (`Read`, `Write`, `Edit`, `Glob`, `Grep`) and the structured reply. It has no shell and no network tools. The client loads no settings, hooks, servers or instruction files from the plugin, and runs in a mode that denies any tool call a rule does not allow. Path-scoped rules allow reads, search and listing anywhere inside the worktree and writes only inside the effective surface (the manifest's surface narrowed by `Policy.surface_constraints`); a symlink whose target leaves the worktree is unreadable and one whose target leaves the surface is unwritable. A denial is returned inside the turn as a tool error: it leaves nothing on disk, does not count against the Check cap, and is bounded only by the turn limit. The permission rules are the first layer of surface enforcement and the diff check is the second: the rules allow every write to the surface, and a change they allow can still fail the floor (invalid syntax, or a change in the diff outside the surface that got past the rules), which comes back as a Check objection. Rules do not rely on a hook, because a hook fails open. One gap remains: `Glob` checks its `path`, not its `pattern`, so an absolute pattern can list the names, never the contents, of files outside the worktree.

---

## Bounds and Exits

Every turn is bounded by a wall-clock deadline (`optimizer.turn_deadline_seconds`) and an SDK turn limit (`optimizer.turn_max_turns`), both from policy. The loop owns the SDK client and can end it at any await point. On every exit the CLI child process is ended, the scratch configuration directory removed and the worktree removed. The branch moves only by a commit. A try that leaves no commit also has its output directory removed: no commit means the work did not happen. Optimus adds no retry on top of the CLI's own.

| Ending | Outcome | Abandoned slot | Recorded |
|---|---|---|---|
| A failed API call after the CLI's own retries (`is_error`, other than the structured-output retry limit), an authentication failure, a deadline exceeded, an interrupted stream (`error_during_execution` with no application cancel), or an ending the loop cannot classify | Halt: exit 2, `conversation_halt`, `halt_kind` names the ending | Not consumed | Nothing before output exists. After output exists the try is committed first, then the run halts |
| A missing or malformed structured reply on the opening, `check` or `repair` turn (no reply object, one that fails validation, an empty `hypothesis` on a turn that did not stop), including a turn that reaches its turn limit without one and a turn the CLI ends at its structured-output retry limit (`error_max_structured_output_retries`, which arrives with `is_error` true) | Abandon: `proposal_malformed` | Consumed | Marker (experiment); no commit and exit 1 (change) |
| The Check retry cap or the repair cap exhausted | Abandon: `check_burnout` or `repair_burnout` | Consumed | Marker (experiment); no commit and exit 1 (change) |
| An evaluation with no usable primary score (missing, malformed, nonfinite or `unjudged`; zero is usable) | Commit as `unscored` | Not abandoned. It counts as an iteration and as a stall, and is never the best | Commit with the edit, `CLO-Output-Dir` and any evidence |
| A missing or malformed reply on the `evaluation` turn, or one that halts or times out | Commit with no lesson | n/a | Commit |
| An evaluator that raises (`EvaluatorFailure`) | Experiment: commit the try as `unscored`, then halt (`infrastructure_halt`, exit 2). Change: commit it and report the scoring error in the JSON, exit 0 | n/a | Commit |
| The conversation's stop decision | The run ends, exit 0 for an experiment (`stop_reason: agent_stop`), exit 1 `change_abandoned` for a change | n/a | Nothing |
| An application cancel (`KeyboardInterrupt`) | Interrupt: exit 130 | Not consumed | Nothing |

A usable reply is not a complete conversation. If the SDK client's disconnect raises after a good reply, the loop ends the child process and halts as `unclassified` (`sdk_disconnect_failed`) without the raw exception text, and, when the try has usable output, commits that try first; before output exists nothing is recorded. If the disconnect instead exceeds its grace period, the loop force-ends the child and the reply stands.

A turn is classified from the result's `subtype`, `is_error`, the assistant message's error and whether the application cancelled, never from `subtype` alone: the structured-output retry limit is a malformed reply even though its result sets `is_error`; any other error result is `authentication_failed` when the assistant error says so and `api_error` otherwise; `error_during_execution` is `interrupted_stream`; `success` and `error_max_turns` without a valid reply are a malformed reply; any other subtype is `unclassified`. A halt is never an abandon, so infrastructure failure does not consume `max_abandoned_iterations`, which signals reply quality only.

With a structured-output schema the CLI re-prompts after a failed call instead of returning it, and re-prompts a model that answers only in text, so in practice the turn deadline, not the turn limit or `is_error`, ends those turns, as a `deadline_exceeded` halt.

---

## Seams

Three functions are the only path for their data, so a later configuration changes a rule, not its callers.

- **Endpoint** (`core/endpoint.py`). `choose_endpoint(optimizer)` decides the base URL, model and credential for each conversation from the policy's `optimizer` settings, and the endpoint decides the child's environment; the scratch configuration directory is chosen per conversation. The base URL is `optimizer.base_url`, else the caller's `ANTHROPIC_BASE_URL`; the credential is read from the variable `optimizer.api_key_env` names. The child's environment clears inherited switches that would redirect it (cloud-provider modes, other credentials, model overrides). A missing credential is refused before anything is measured. The scratch configuration directory is fresh for each conversation and removed when it closes. These settings are local requests to the Claude CLI child and enforce nothing about the network. The seam sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` and passes the base URL, but it cannot verify where requests go. `endpoint_name` is a label for the audit record and is never checked against the real destination. `turn_max_turns` bounds a turn's steps, and a step can involve more than one request, so no setting caps request count. Destination and volume are enforced outside `clo`.
- **Release** (`core/release.py`). Every turn the conversation receives is built here from a typed feedback input, and `Released` is built nowhere else. It forwards numbers, constraint statuses, identifiers, `evidence_ref`, the Check objections, the adapter's runner-failure description and the evaluator's `feedback` (bounded to 4000 characters), and the history projection's diffs (bounded to 4000 characters each). `EvaluationResult.details` is not a field of any input type, so it cannot be forwarded by accident. The evaluator's `feedback` goes to the conversation only: it is never committed. A different rule replaces this module's, not its callers.
- **Audit** (`core/audit.py`). Every conversation turn passes one hook that appends a record of run, experiment, conversation role, endpoint name, outcome (`completed`, `failed` or `cancelled`) and duration, and no prompt, response or file content, to `clo/output/<run-id>/audit.jsonl`. The role field is a fixed label, always `experimenter`, naming the one conversation that calls the model. It carries no configuration. It is a run output and is never committed. A failed append never replaces the cancellation or failure already in flight.

---

## Git-Backed History

Every try is a git commit on the named branch. No database, no state file, no run branch.

```mermaid
gitGraph
    commit id: "main work"
    commit id: "clo-change: Lower CFG to 5"
    commit id: "clo-exp: field_f1 0.812 measured"
    commit id: "clo-exp: field_f1 0.846 measured"
    commit id: "clo-abandoned: exp-003 (check_burnout)"
    commit id: "clo-exp: field_f1 0.839 measured"
```

**Advancing the branch.** Each try's commit is a child of the branch tip. It is created by plumbing from an explicit tree (`git commit-tree`, ADR-0012), and the ref is advanced by compare-and-swap `update-ref`. When the branch is checked out in this repository (the run requires it clean), the commit is followed by `git merge --ff-only`, which refuses to overwrite local changes, so HEAD, the index and the files match the tip. Otherwise only the ref moves and no checkout changes. No production code switches a branch; `clo start` and `clo integrate` are the only code that creates or deletes one.

**What a try commit holds.** Its tree is the tip's tree with the declared surface and the supplied files replaced by the surface tree, additions and deletions included. Nothing outside those paths is staged, so run output (`clo/output`), traces and unrelated files cannot enter the record. The plain `git show` of the commit is the edit. Subject and sections: `clo-change: <instruction line 1>` for a change or an experiment's instructed first try and `clo-exp: <hypothesis line 1>` for another experiment try, an instructed first try also carrying `CLO-Goal`, then `Request:` (the instruction, when the try applied one, cut at 2,000 characters), `Hypothesis:`, `Result:` and `Lesson:` sections, one trailer paragraph and a fenced `clo-metrics` block with the metric vector. A hypothesis or lesson is written only when the try has one. A trailer-less or older commit is not a try. `CLO-Schema: 2` marks this layout.

**Trailers.** `CLO-Run`, `CLO-Experiment`, `CLO-Outcome` (`measured`, `unscored` or `abandoned`), `CLO-Primary-Metric`, `CLO-Primary-After` (absent when unscored), `CLO-Check-Retries`, `CLO-Repairs`, `CLO-Constraint: <name>=<status>` (one per constraint), `CLO-Evidence: <ref>` when the evaluator gave one, `CLO-Output-Dir`, and on every experiment try `CLO-Goal`. A trailer whose constraint status is outside the closed set reads as `unverified`, and one without a name is ignored, so damage never makes a result eligible. Unknown trailers are ignored.

**Unscored try.** Output exists but there is no usable primary: the same commit with `CLO-Outcome: unscored`. The edit, `CLO-Output-Dir` and `CLO-Evidence` are kept and usable metrics stay in the block. It is never eligible, so it never wins "best".

**Abandoned try (experiment only).** An empty commit with its parent's tree: subject `clo-abandoned: exp-004 (check_burnout)`, a `Hypothesis:` section with the idea, and trailers `CLO-Run`, `CLO-Experiment`, `CLO-Outcome: abandoned`, `CLO-Abandoned: <reason>`, `CLO-Stage: <stage>`, `CLO-Attempts` (the Check attempts or repairs that ran out, absent for a malformed reply), `CLO-Check-Retries`, `CLO-Repairs`, `CLO-Goal`, and `CLO-Evidence`/`CLO-Output-Dir` if any. It holds no rejected edit, objection text, log or evaluator text. Reasons: `proposal_malformed`, `check_burnout`, `repair_burnout`. A reason outside this set, such as one a later release wrote, is read as recorded and is never mapped to an active one.

**The experiment's history.** `CLO-Goal` is a short hash over the policy bytes and every file supplied with the command. An experiment's history is the unbroken run of try commits at the branch tip whose `CLO-Goal` equals the current one; it stops at the first other commit, so any commit that is not a try with the same goal ends the history. Stop conditions, best, stall, target and both limits read only that history, so a re-run after a restart continues with the tries already committed, and an earlier experiment's cards on the branch, a changed goal or policy, or a change in between start a new experiment. `CLO-Run` lets a reader group the tries of one invocation.

**What the next try starts from.** The branch tip, whatever its outcome. A regression, an ineligible result and an unscored try are all carried forward; the operator, not the loop, chooses what to keep, by choosing the branch and what to do with its commits. "Best" is derived at query time from the experiment's eligible measured tries; there is no `best.json`.

**Evaluation constraints.** `EvaluationResult` carries `constraints` (a mapping from constraint name to `passed`, `failed` or `unverified`, empty by default), `evidence_ref` (an opaque single-line adapter pointer, `None` by default) and `feedback` (the evaluator's written note for the conversation, `None` by default) beside `aggregate_metrics`. `details` stays adapter-private: it is neither committed nor forwarded. A malformed constraint name or `evidence_ref` makes the evaluation invalid at the existing validation seam, so a malformed result is never silently feasible. A record has an eligibility check: eligible when every status is `passed`, and when there are none. An ineligible result is still a measured try: it is committed with its metrics and statuses. Eligibility is then checked before score everywhere a score is compared: `best` considers only eligible measured tries, so `target_score` is reached only by an eligible best, and an ineligible measured result or an unscored one counts as a non-improving iteration that increments the stall count and never resets it. An eligible improving result resets it.

---

## Candidate Isolation

Each try runs in an isolated git worktree at the branch tip:

```
repo/
├── .clo-worktrees/
│   ├── run.lock              ← one run at a time
│   └── wt-<run-id>-exp-001/  ← isolated copy, detached at the tip
│       ├── plugin/       ← agent writes changes here
│       └── clo/
│           └── traces/   ← evaluator dumps traces
├── clo/output/<run-id>/exp-001/attempt-001/   ← the adapter's output leaf
├── src/                  ← optimizer code (untouched)
└── clo/                  ← plugin metadata
```

`run_id` is a per-invocation timestamp id. It is not a flag and not a branch. Output leaves are unique to the invocation (`clo/output/<run>/<experiment>/<attempt>`), created fresh by the adapter, and kept only when the try commits; the commit's `CLO-Output-Dir` names the final attempt, and earlier attempts of the same try remain beside it.

**Interrupt, halt and kill.** An interrupt or a halt commits nothing: the loop removes the worktree and `shutil.rmtree`s the try's experiment output directory, then re-raises or returns; a run that ends with no try output also removes its `clo/output/<run>` directory, the audit log included. A kill runs no cleanup, so the next start does it. Under the lock, every registered worktree in `.clo-worktrees` is an orphan of a dead process: it is removed, and so is `clo/output/<run>/<exp>` parsed from the worktree name `wt-<run>-<exp>`. Nothing else is touched, so an unregistered directory under `.clo-worktrees` and a foreign directory under `clo/output` survive. The commit is one compare-and-swap `update-ref`, so a try is recorded whole or not at all. A restart begins a fresh conversation from the committed branch; no partial attempt is recovered.

The Check stage's diff covers the worktree's edits against the branch tip, including untracked added files and excluding the supplied files and framework artifacts under `clo/traces/` and `clo/output/`.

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
    └── traces/                 ← per-try evaluator output
```

`clo/manifest.json` and `clo/policy.yaml` are the only files the framework
reads directly (the registry uses `manifest.platform` to resolve the
adapter). Everything else under `clo/` is an adapter convention.

Manifest metadata has a stated purpose. The surface entries' `id`, `kind`, `path`, `directory` and `description` drive permissions, `surface_constraints` and the opening turn. `runtime.entrypoint` is what the built-in runner executes. The plugin `id` and `name` and `runtime.type` (set by `--runtime` on `clo init` and `clo scaffold`) are labels for readers and records. They select no behavior.

**Framework-imposed path conventions.** Two paths the try constructs
unconditionally and passes into `adapter.run()` via `ExecutionConfig` —
adapters inherit these whether they want to or not:

- `policy_path` — a copy of the run's policy inside the execution
  checkout (`<worktree>/clo/policy.yaml`): the branch tip's file, or the
  one supplied with `--file clo/policy.yaml=…`. The location is
  framework-driven (`core/iteration.py`), not adapter-derived. Adapters
  that scaffold their own plugin layout MUST keep `policy.yaml` at this
  path. If a future external adapter wants policy elsewhere, this becomes
  an adapter hook.
- `trace_dir = <worktree>/clo/traces/` — worktree-scoped and intentionally
  ephemeral, torn down with the worktree. Distinct from the plugin-rooted
  `ExecutionConfig.experiment_dir`, `<plugin>/clo/output/<run-id>/<exp-id>/`,
  which survives checkout removal and holds each attempt's output leaf.

---

## Error Handling

The exits that end or halt a run are in Bounds and Exits. These conditions complete inside a try or end the command:

| Category | Trigger | Behavior |
|---|---|---|
| **Check failure** | A framework-floor objection (surface, syntax) or an `adapter.check` objection, within `check_retry_cap` | Every objection goes back to the conversation as a `check` turn. On burnout: abandoned marker with `CLO-Abandoned: check_burnout` (stage `check`) and `CLO-Attempts`; no objection text. A change ends `change_abandoned` with no commit. |
| **Execution failure** | The adapter reports no comparable output (runner timeout, non-zero exit, anything `has_comparable_output` rejects) | A `repair` turn carries `describe_runner_output` back to the conversation, up to `repair_attempts_cap` times. A reply that leaves the candidate unchanged spends a repair turn and no execution. On burnout: `repair_burnout` (stage `repair`) and `CLO-Attempts`; no diagnosis. |
| **Malformed reply** | A missing or invalid structured reply before output exists | Abandoned marker with `CLO-Abandoned: proposal_malformed`; no raw output. |
| **Unusable measurement** | The evaluation has no usable primary score | The try commits as `unscored`; its output and edit are kept. |
| **Infrastructure failure** | The adapter cannot run (`infrastructure_halt`); in an experiment, an evaluator that raises | Halt, exit 2. The last commit is the recovery point. A change whose evaluator raises commits and reports the error with exit 0. |

---

## Key Design Principles

1. **Git as state** — history is reconstructed from commit messages on the named branch. No mutable state files.
2. **The loop decides, the conversation proposes** — one conversation per try edits the candidate and replies with a hypothesis and a lesson. The loop runs the Check stage, the runner and the evaluation, and alone decides what is recorded, retried, abandoned or halted. There is no separate validator or critic role, and no role is added for a job the evidence has not shown.
3. **Feedback is released, not forwarded** — everything the conversation receives passes the release function, and every model call passes the audit hook (see Seams).
4. **Surface boundary enforcement** — the conversation can only modify files declared in the manifest's optimization surface (`Manifest.surface`, narrowed by `Policy.surface_constraints`: `allowed_ids` and `allowed_kinds`); the permission rules and the framework-floor check in `core/proposer_precheck.py` both enforce it, and adapters layer on top but cannot suppress the floor.
5. **Endings are classified, never assumed** — a turn ending is classified from its result, error and cancel state, not from `subtype` alone. Infrastructure and interruption halt without consuming an abandoned slot; `max_abandoned_iterations` therefore signals reply quality only.
6. **Evaluation as business language** — all decisions are grounded in metric movement, not code aesthetics.
7. **Output survives only with its commit** — usable output is committed even when scoring fails; output with no commit is removed. An interrupted try leaves no trace in the record.
8. **Platform-agnostic** — the `PlatformAdapter` protocol abstracts plugin execution, runner-failure description, the platform's Check objections and prompt guidance. Adapters contribute domain knowledge without forking the optimizer.

---

## Non-Goals

Explicit non-goals — things `clo` deliberately does not attempt and which a design review should not flag as gaps:

- **No mutable promotion state.** The "best" try is derived from history at query time. There is no `best.json` or `current.txt`.
- **No database.** History and lineage live entirely in git commits.
- **No general branch management.** Optimus never switches a branch and has no command that installs a result into a checkout. It creates a branch only in `clo start` and deletes one only in `clo integrate`, which squashes the branch into a named target. It never merges, rebases or pushes.
- **No regression detection across non-surface files.** The optimizer only reasons about files declared in `manifest.surface`. Behavioral regressions in protected files (schemas, contracts) are out of scope by design — surface boundary is a hard constraint.
- **No cost or token-budget enforcement.** Observability and budget enforcement are adapter-side and endpoint-side concerns. The audit record holds durations and outcomes, not tokens or spend; the framework does not aggregate token usage or stop runs on USD spend.
- **No parallel tries and one run per project.** The loop is strictly sequential — each try sees the previous commit before it begins — and the lock admits one run at a time.
- **No mid-try resumability.** Resume granularity is the last commit. A restart begins a fresh conversation from the branch and never recovers a partial conversation or agent state.
- **No framework memory side-channel.** The conversation learns of earlier tries only from the released projection in its opening turn. The framework writes no durable state directory between tries and offers no hook for one.
- **No signal handling, concurrency, or pause and resume in the loop.** The loop can end a turn at any await point and treats `KeyboardInterrupt` as an interrupt, but it wires no signals to it, and it does not pause a run mid-try.
- **No hosted configuration.** Hosted reasoning and its release rule are not part of this release.
