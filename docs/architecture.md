# Architecture

**Status.** This document describes how the code works today, at the commit tagged `pre-roles-baseline`, and the constraints on its structure. It does not define intended behavior. [The PRD](PRD.md) does, and where the two differ the PRD wins and the difference is a gap, listed at the end. Executable owners hold the details this document omits: `clo --help` for flags, `models/` for record and policy shapes, `tests/test_layer_boundaries.py` for layering.

## Overview

`clo optimize` adds commits to a named, existing local branch. Each commit is one **try**: build, check, execute, repair, evaluate and commit. With an instruction the command makes one try, a **change**. Without one it loops over tries, an **experiment** (the PRD's optimization), until a stop condition in the policy is met. With `--experiment` an instruction instead directs the first try. Each try opens one conversation on the Claude Agent SDK, bound to a worktree at the branch tip. The conversation proposes, edits files and writes the lesson. The loop owns everything else: the Check stage, the execution, the evaluation, the commit, and the decision to retry, abandon or halt. An adapter supplies the platform-specific parts.

Optimus never switches a branch. It creates one only in `clo start` and deletes one only in `clo integrate`.

## Layers

| Layer | May import from | Role |
|---|---|---|
| `models/` | `models/`, stdlib, third-party | Pydantic v2 data shared by every layer. No behavior |
| `adapters/` | `adapters/`, `models/` | The adapter contract, its base class, the built-in subprocess adapter and the registry |
| `core/` | `core/`, `adapters/`, `models/`, `prompts/` | Deterministic orchestration and the conversation driver |
| `cli/` | anything | Thin Typer commands: load the manifest and policy, delegate, print the declared output |
| `prompts/` | | The system prompt and one template per turn kind, as package data |

`core/conversation.py` is the only module that imports `claude_agent_sdk`. Adapters cannot import `core/`, so the types an adapter needs (`CheckContext`, `CheckObjection`) live in `models/`. The core knows no platform file names.

## Commands

| Command | Behavior today | PRD |
|---|---|---|
| `clo start` | Creates an empty project's repository with one setup commit on `main` holding the manifest from the platform's `bootstrap` hook. Refuses before writing anything. | O1 |
| `clo optimize --branch B [--instruction T [--experiment]] [--file DEST=SOURCE]` | A change with an instruction, otherwise the experiment loop, committing on `B` | O2 and O3 |
| `clo run [--project DIR] [--at REVISION] [--count N] [--combine BATCH_ID]… [--events PATH] [--request PATH\|-]` | Executes the project's plugin once on `HEAD`, or on the named revision, for one or more samples that continue the revision's sample sequence, and observes the outputs. Records a batch, can return a combined view of named batches, and writes an event file. Creates no branch or commit and calls no model. See Plugin run. | O4 |
| `clo status [--project DIR]` | Reports the operation that holds the project, if a live process holds it. | O11 |
| `clo history`, `clo show` | Read recorded tries from commit trailers. No manifest, policy or model. `clo show <commit> --view batches [--combine BATCH_ID]… [--project DIR] [--request PATH\|-]` lists the local batches at a revision instead, calling no plugin. | O5 |
| `clo integrate` | Squashes a branch into a target as one commit and deletes the branch. | O6 and O9 replace it |
| `clo scaffold`, `clo init`, `clo scaffold-check` | Create and validate the built-in two-script plugin layout. | open (PRD Q2) |

Every command supports `--output json`. Success prints the typed result on stdout. A failure prints a `CLIError` (`code`, `message`, optional `details`) on stderr. Exit 0 is success, 1 a refusal or an abandoned change, 2 a halt and 130 an interrupt.

A run refuses to start when the branch is missing (`BRANCH_NOT_FOUND`), checked out here with changes (`DIRTY_CHECKOUT`), checked out in another worktree (`BRANCH_IN_USE`), or when another run holds the project lock (`RUN_IN_PROGRESS`, `flock` on `.clo-worktrees/run.lock`, dropped by the operating system when the process dies). The manifest and policy are read from the branch tip. A `--file` source is written into each try's worktree and committed with the try. The built-in `--file` rules refuse destinations outside the repository, in `.git`, `clo/output` or `.clo-worktrees` (`INVALID_FILE`).

## The try

1. **Open.** The loop sends the opening turn: the task (the instruction, or the objective with its metric and direction), the effective surface, a released projection of the latest ten recorded tries (idea, outcome, score, constraints, lesson, a bounded diff, and this process's evaluator feedback) and the adapter's `prompt_fragment`. The conversation has no history tool.
2. **Propose.** The conversation edits the worktree and replies with a structured `TurnReply`: a `hypothesis`, or `stop: true`. A stop ends the try before any evaluation and ends the run.
3. **Check.** The loop diffs the worktree against the tip, minus supplied files, and runs the framework floor (surface compliance, then syntax of each changed file) followed by `adapter.check`. The floor cannot be suppressed. Objections return as a `check` turn and count against `check_retry_cap`, and a cap of `N` allows `N + 1` attempts. Exhaustion abandons with `check_burnout`. An empty diff is an objection in an experiment. With an instruction it passes, because the instruction may ask for no edit.
4. **Execute.** The loop snapshots the declared surface plus the supplied files (the surface tree) and calls `adapter.run`. Output the adapter calls non-comparable returns as a `repair` turn counted against `repair_attempts_cap`, and the repaired candidate passes the Check stage again with a fresh allowance. A repair that leaves the surface tree unchanged spends a repair turn without another execution. Exhaustion abandons with `repair_burnout`.
5. **Evaluate.** The loop calls `adapter.evaluate`, sends the released result as the `evaluation` turn, and the conversation replies with a lesson. The loop commits the surface tree snapshotted before the execution, then closes the conversation. The transcript is not kept.

Output is never discarded because scoring or the lesson failed afterwards. A try with output but no usable primary score commits as `unscored`. A failed evaluation turn commits with no lesson. Only an interrupt, or a failure before usable output, leaves no commit.

**The diff is the record of what changed.** The commit holds the executed tree, and the change description is its diff against the parent. A check or evaluator may not depend on a self-reported file list or change description. Narrative such as hypothesis and lesson is supplementary. The record is built from the try's typed outcome by deterministic code. No model call or conversation state takes part in building it.

## Tools and permissions

The conversation has five file tools (`Read`, `Write`, `Edit`, `Glob`, `Grep`) and the structured reply. It has no shell and no network tools. The client loads no settings, hooks, servers or instruction files from the plugin, because the plugin is the thing being optimized and must not widen its own permissions. The mode denies any call a rule does not allow. Rules allow reads, search and listing anywhere inside the worktree and writes only inside the effective surface. A symlink whose target leaves the worktree is unreadable and one whose target leaves the surface is unwritable. A denial is returned inside the turn as a tool error. It does not count against the Check cap and is bounded only by the turn limit.

Surface enforcement has two layers. The permission rules deny an out-of-surface write when it is made, and the Check floor validates the diff before execution. Rules do not rely on a hook, because a hook fails open. `Glob` checks its `path` and not its `pattern`, so an absolute pattern can list the names, never the contents, of files outside the worktree.

Reads are worktree-wide, so the conversation can read any rubric, policy or history file the branch holds. This is the gap R1 closes. [SDK permission findings](sdk-permissions.md) holds the evidence for scoping tools and reads per role.

## Bounds and failures

Every turn has a wall-clock deadline (`optimizer.turn_deadline_seconds`), an SDK turn limit (`turn_max_turns`) and a per-response token limit (`max_response_tokens`), all from policy. The loop owns the SDK client and ends it at any await point. On every exit the CLI child is ended directly, because the SDK's close has no timeout, and the scratch configuration directory and the worktree are removed. Optimus adds no retry on top of the CLI's own. A try that leaves no commit also has its output removed.

| Ending | Outcome | Abandoned slot |
|---|---|---|
| API error after the CLI's own retries, authentication failure, deadline exceeded, interrupted stream, or an unclassifiable ending | Halt, exit 2, `halt_kind` names it. After output exists, an experiment commits the try and then halts and a change commits and reports the error. | No |
| Missing or malformed structured reply, including the CLI's structured-output retry limit | Abandon `proposal_malformed` | Yes |
| Response cut at `max_response_tokens` | Abandon `response_too_long` | Yes |
| Check retry or repair cap exhausted | Abandon `check_burnout` or `repair_burnout` | Yes |
| No usable primary score | Commit `unscored` | No. It counts as an iteration and a stall. |
| Missing or failed lesson | Commit with no lesson | n/a |
| The adapter cannot run, or an experiment's evaluator raises | Halt `infrastructure_halt`, exit 2. An evaluator failure commits the try as `unscored` first. | No |
| The conversation's stop decision | Experiment ends at exit 0 (`agent_stop`). A change ends `change_abandoned`, exit 1. | n/a |
| Ctrl-C | Interrupt, exit 130, nothing committed | No |

An abandoned experiment try is a recorded marker. An abandoned change leaves no commit. A halt never consumes an abandoned slot: retrying a stage whose input does not change cannot succeed and spends budget, so it is a halt with no candidate to blame, while a quality failure is recoverable because the next try gets a different proposal and context. `max_abandoned_iterations` therefore measures reply quality only.

**How a turn is classified.** From the result's `subtype`, `is_error`, the assistant message's error and whether the application cancelled, never from `subtype` alone. The structured-output retry limit is a malformed reply even though its result sets `is_error`. Any other error result is `authentication_failed` when the assistant error says so and `api_error` otherwise. `error_during_execution` is `interrupted_stream`. A disconnect that raises after a good reply is an `unclassified` halt.

**Known SDK limits** (SDK 0.1.48, CLI 2.1.71):

- With a structured-output schema the CLI re-prompts after a failed call and after text-only answers. A stalled endpoint therefore ends only at the deadline, as a `deadline_exceeded` halt. A turn limit of 2 ended the omission case in a scripted run and 5 did not.
- No setting caps request count.
- Closing concurrent clients in anything but reverse order raises an anyio cancel-scope error. This matters when roles run concurrent clients.

## Seams

Three functions are the only path for their data.

- **Endpoint** (`core/endpoint.py`) chooses the base URL, model and credential from the policy's `optimizer` settings and decides the child's environment. It clears inherited switches that would redirect the child (cloud-provider modes, other credentials, model overrides), and gives each conversation a fresh scratch configuration directory. A missing credential is refused before anything runs. It cannot verify where requests go. Destination and volume are enforced outside `clo`.
- **Release** (`core/release.py`) builds every turn the conversation receives from a typed feedback input. `EvaluationResult.details` is not a field of any input type, so it cannot be forwarded by accident. Evaluator `feedback` reaches the conversation only and is never committed. This is the pattern R1's per-role information limits extend.
- **Audit** (`core/audit.py`) appends one record per turn (run, experiment, role, endpoint label, outcome, duration, never content) to `clo/output/<run-id>/audit.jsonl`. It is a run output and is never committed.

## Git-backed history

Every try is a commit on the named branch. There is no database, state file or run branch.

Parsing and deriving history are pure functions over commit data (`core/experiment_history.py`), so their tests need no repository. Subprocess Git lives in `core/git_ops.py`.

**Advancing the branch.** A try's commit is a child of the branch tip, built by plumbing from an explicit tree (`git commit-tree`), and the ref advances by compare-and-swap `update-ref`, so a try is recorded whole or not at all. When the branch is checked out here, `git merge --ff-only` follows so HEAD and the files match the tip. Otherwise only the ref moves.

**What a try commit holds.** The tip's tree with the declared surface and supplied files replaced by the surface tree, additions and deletions included. Nothing else is staged, so run output, traces and unrelated files cannot enter. The commit message holds a subject, `Request:`, `Hypothesis:`, `Result:` and `Lesson:` sections, `CLO-*` trailers and a fenced `clo-metrics` block. `CLO-Schema: 2` marks the layout. The shapes are owned by `models/experiment.py`, `core/git_ops.py` and `core/metrics_envelope.py`.

**Abandoned try (experiment only).** An empty commit with its parent's tree, the hypothesis, reason, stage and attempt count. It holds no rejected edit, objection text, model output or diagnosis.

**An experiment's history** is the unbroken run of try commits at the branch tip whose `CLO-Goal` equals the current goal, a hash over the policy bytes and every supplied file. A changed goal or any other commit at the tip starts a new experiment. Stop conditions, best, stall and target read only that history, so a restart continues with the tries already committed. The goal hash is the only thing that recognizes an experiment across restarts today.

**What the next try starts from.** The branch tip, whatever its outcome. "Best" is derived at query time from eligible measured tries, where eligible means every constraint passed.

**Isolation.** Each try runs in a git worktree at the tip under `.clo-worktrees/wt-<run-id>-exp-<n>/`. Output leaves are unique per invocation (`clo/output/<run>/<experiment>/<attempt>`) and kept only when the try commits. After a kill the next start, under the lock, removes every registered worktree and its output, and touches nothing else. A restart begins a fresh conversation from the committed branch and recovers no partial attempt.

## Plugin files

`clo/manifest.json` and `clo/policy.yaml` are the only files the framework reads directly. The adapter named by `manifest.platform` defines every other file. [The adapter interface](adapter-interface.md) describes the adapter API as implemented.

## Plugin run

`clo run` is the plugin-run feature's command. It sits beside the adapter commands and shares none of their evaluation path. It is the only way to execute and observe the artifact outside an optimization.

`clo run` loads a plugin that implements `DomainPlugin` (`models/plugin.py`), and it never starts a conversation or calls a model.

- **Naming the plugin.** `clo/manifest.json` carries `plugin`, an import path `package.module:ClassName`. Optimus imports it and constructs the class with no arguments. There is no entry-point lookup. A manifest with no `plugin`, a path that does not import, a class that is not a `DomainPlugin`, or a `describe` hook that fails is refused with `PLUGIN_UNAVAILABLE`. `platform` stays in the manifest for the adapter commands until they are removed.
- **Order of checks.** No project (no repository or no `HEAD`) is `NOT_A_PROJECT` and writes nothing. Then `at`, when given, resolves to a commit (`REVISION_NOT_FOUND` when it names none), and a revision whose tree holds no `clo/manifest.json` is `NOT_A_PROJECT`; both writes nothing and precede the lock, and neither carries a `run_id` or `pinned_revision`, which are assigned once both resolve. Then the `--events` path check (see Not built), then the lock (`RUN_IN_PROGRESS`), the dirty check (`DIRTY_CHECKOUT`, skipped when `at` is given), plugin loading, `describe`, request validation (`INVALID_REQUEST` listing every field error), rubric validation (`INVALID_REQUEST` at `rubric...` paths), a check that each supplied input path is an existing file (`INVALID_FILE`), and only then `execute`, `observe` and `analyze`. The manifest is read from the resolved revision, so the plugin comes from it, not from the tip.
- **Request.** `--request` names a JSON document or `-` for standard input; an absent or empty document is an empty request. The keys are `at`, `count`, `combine`, `execution_controls` and `inputs`; `--at`, `--count` and `--combine` (repeatable) set `at`, `count` and `combine`, and a value given by both a flag and its request key is refused with `FIELD_VALUE`. `--events` is a flag only and has no request key. `combine` names batches at the pinned revision and is validated before anything executes: a batch id that names none at the revision is `ID_UNKNOWN`, duplicates `FIELD_COMBINATION` at `combine[<index>]`, and a value that is not a list of strings `FIELD_TYPE` at `combine`. An unknown key with `FIELD_UNKNOWN`, an `at` that is not a string or a `count` that is not an integer with `FIELD_TYPE`, a `count` below 1 with `FIELD_BOUNDS`, and an execution control the description does not declare with `ID_UNKNOWN`. `inputs` maps each input name to a list of paths. A name the description does not declare is `INPUT_UNDECLARED`, a missing required input `FIELD_REQUIRED`, a value that is not a list of strings `FIELD_TYPE`, a file input without exactly one path or a directory input without a path `FIELD_BOUNDS`, and base names that are not distinct `FIELD_COMBINATION`, each at `inputs.<name>`. A path that is not an existing file is `INVALID_FILE` with `details.paths`. Optimus copies the files under `clo/output/<run_id>/inputs/<name>/` and passes `execute` the frozen paths: the file for a file input, the directory for a directory input. `count` and the controls are passed to `execute` with the first sample index and the earlier answers described under Batches.
- **What runs.** The revision `at` names, in any spelling Git resolves to a commit, or the project's `HEAD` when it is absent. The result reports the commit's full SHA as `at` and `pinned_revision`. A run on `HEAD` with changes in the checkout, untracked files included and `clo/output/` and `.clo-worktrees/` excluded, is refused after the lock is taken with `DIRTY_CHECKOUT`, because the executed revision would not be what the operator sees. A run with `at` skips that check and never reads the operator's working files or branch state beyond resolving the revision. Optimus materializes the revision as a detached worktree at `.clo-worktrees/wt-<run_id>`, makes it read-only, passes it as `project_dir`, and removes it on every exit. Under the lock and before it starts, `clo run` removes the registered `wt-run-*` worktrees a killed run left and leaves worktrees of any other name alone. `remove_worktree` restores owner write permission across the tree first, so Git can remove a read-only orphan, and `clo optimize`'s startup cleanup relies on the same step. The operator's checkout path is never passed to a hook. The tree is not stripped of `clo/rubric.json`: the contract withholds the rubric only from `guidance` and `check`, and `execute` receives its rubric through the request.
- **Counts.** `samples_requested` is the request's `count`, 1 when absent. `samples_actual` is the number of `SampleRecord` entries the plugin returned, which may be fewer than requested. `completed` is the number of distinct samples that produced output, so a run whose failures became warnings counts only the samples that kept output. `attempts` is 1 and `abandoned` is 0. A `sampling_limitation` the plugin reports, such as `single_realization`, is returned as the result key `sampling_limitation`.
- **Where evidence lives.** `clo/output/<run_id>/evidence/<attempt_id>/`, which project setup already keeps out of Git. Optimus creates the run directory with an exclusive `mkdir`, so a run id that exists is never reused and a repeat run, repair or resample cannot overwrite earlier evidence. A reference's `path` stays relative to the attempt directory.
- **The writer record.** While `clo run` holds the project lock it also writes `.clo-worktrees/active.json` with the operation kind, run id, branch, event file path and process id, and removes it last. The event file path is recorded and reported, and `clo run` writes that file (see Event file). `clo status` reads that record and counts it only when its process is alive, so it never probes the lock and a killed run reads as inactive. A refused second writer reports the record's `run_id`, `kind` and `events_file` in `RUN_IN_PROGRESS`. The record is removed after cleanup, so `active` stays true until cleanup finishes. The optimize path takes the same lock and writes no record yet.
- **Hook calls.** Every hook runs in a worker thread under a deadline: 900 seconds for `execute` and 300 each for `observe` and `analyze`, module constants until the policy document owns the N1 deadlines. `describe` has a 60 second deadline. A hook that outlives its deadline, raises, or returns a value of the wrong type is an infrastructure failure. `call_hook` checks the return where it receives it, so every call site handles a wrong type as it handles an exception; a `describe` that returns no description is `PLUGIN_UNAVAILABLE`. Optimus records the exception type or the returned type and never the text or the value, and calls `cancel` best effort when the plugin defines it. A hook's request carries only the environment variables the description declares for it that the process holds. `analyze` is optional and is called once per output, only when the rubric holds a `vlm` question, with that output, its resolved evidence path and those questions. It receives the earlier answers for that output's digest, as Continuation and earlier answers describes.
- **Failure mapping.** A failure fact with infrastructure responsibility, an `execute` exception, a lapsed `execute` deadline or an output whose evidence path is absolute or leaves the attempt's evidence directory halts with `INFRASTRUCTURE_UNAVAILABLE`, `AUTHENTICATION_FAILED` for `authentication_failed`, or `DEADLINE_EXCEEDED`, exit 2. A candidate failure with no output is `EXECUTION_FAILED`, exit 1. Output that remains after any failure is returned with the failure in `warnings`, tagged with its responsibility. When infrastructure and candidate failures coexist without output, the infrastructure failure decides. An `observe` or `analyze` exception or lapsed deadline does not halt: the output is kept, every answer the hook owed is stored unavailable with a reason, and the result warns `infrastructure: <message>`.
- **Rubric and observations.** `clo/rubric.json` is read from the executed revision after `describe`. An absent file is an empty rubric. A rubric that is malformed or inconsistent with the description is refused before anything executes with `INVALID_REQUEST` at `rubric.<json path>` (`models/rubric.py` holds its shape, `core/rubric.py` its checks against the description). `execute` receives every question and `observe` the `run`-source questions; `analyze` answers the `vlm` ones. Optimus stores one observation per question and subject: a pair the plugin did not return, or a value the question cannot take, is stored unavailable with a reason, and an `analyze` answer takes its subject from the output analyzed. `core/summaries.py` computes the rubric's declared summaries from the stored observations; a `count` over no available answer is 0, and the other operations then have no `value`. Each field's spelling is in the caller contract.
- **Batches.** A run that succeeds writes `clo/output/<run_id>/batch.json` once, by writing a temporary file in the run directory and linking it into place, so a reader never sees a partial record and an existing record is never replaced. A run that ends in an error writes none. The record holds the batch entry's keys except `evidence_status`, plus `run_id`, `attempt_id` and the plugin's `samples`. Batches at a revision are found by scanning every `clo/output/*/batch.json` for those whose `at` is the pinned SHA; there is no index. A listing is ordered by `time`, which has fractional seconds, then `batch_id`. `evidence_status` is computed on every listing from the files, because evidence can change after the write: it is `ok` or the first non-`ok` outcome among the batch's outputs. A record that cannot be read or does not parse is skipped, and nothing reports it.
- **Continuation and earlier answers.** `first_sample_index` is one above the highest `SampleRecord.index` among the batches at the revision, 1 when there are none. `earlier_answers` hold one entry per available observation of those batches whose output carries `content_digest` and `measurement_context`, oldest batch first, with source identity `<execution_id>/<sample_id>/<output_id>`. Entries are never merged, so identical bytes keep one entry per earlier output. `execute` and `observe` receive them whole and `analyze` only those for the analyzed output's digest, and only when the description declares `reuse`. Optimus records the measurement context as given and the plugin decides whether it matches; the rubric cannot change within a revision, so no separate question-changed check exists.
- **Combined view.** `combine` returns `combined` computed from the named batches' stored observations. A run's own batch is included, last. A batch whose evidence status is not `ok` is listed under `excluded` with reason `evidence` and its outcome and is not counted. A batch's context for a question is the set of measurement contexts on the outputs its observations of that question carry, and no context is not a context of its own. Two batches agree when those sets are equal for every question both answered at output scope. The reference is the last batch in the order given whose evidence is `ok`, and a batch that disagrees with it is listed with reason `context` and no outcome. Evidence is judged first, so a batch left out for its evidence is not also judged for its context. `recorded` is never a source: the revision holds no try answers until `change` exists. The view is stored nowhere.
- **Event file.** `clo run` appends one JSON line per event to `clo/output/<run_id>/events.jsonl`, or to the path `--events` names, through `core/events.py`. The file appears with the first line, written once the lock is held and the request, rubric and inputs have passed validation, so a refused request writes none. Lines are numbered from 1, flushed one by one, and never rewritten. Stages write `operation_started`, `execution_started`, `sample_available`, `output_available`, `observation_available` and then a terminal line, `operation_finished` (disposition `succeeded`, or `abandoned` for `EXECUTION_FAILED`) or `operation_halted`, which is written after the project is released. Nothing is written to standard output or standard error as an event. [The caller contract](caller-contract.md) spells the lines.
- **Listing batches.** `clo show <commit> --view batches` lists the batches at that revision, and with `combine` (`--combine` or a request document) returns `combined`. It reads files and Git only, calls no plugin and takes no lock, so it works while another operation owns the project. It validates the rubric's summary declarations from the revision by shape only, because no plugin is loaded. `ref`, `view` and `combine` are also request keys: a value given both ways is `FIELD_VALUE` on that key, a missing `ref` is `FIELD_REQUIRED`, `path` is `FIELD_COMBINATION` and any other key `FIELD_UNKNOWN`. Another `--view` value is refused with `FIELD_VALUE`; the card view of `clo show` is unchanged.
- **Not built.** Events are written as each stage returns, not while the plugin works, because `execute_incrementally` is unused. `recorded` is never a source. An unparseable batch record is skipped silently. `--events` refuses, before the project is held and with `INVALID_REQUEST` and `FIELD_VALUE` on `events`, an existing file under `clo/output/*/evidence/`, a `clo/output/<run_id>/batch.json`, or a file Git tracks at `HEAD`, comparing paths after symbolic links resolve and by file identity (each component is matched to the directory entry that is the same file, from one listing per ancestor, so letter case on a case-insensitive filesystem does not bypass it); an earlier run's `events.jsonl` is still appended to. A hard link to an evidence file, and the race between the check and the open, are not guarded. `clo show` answers only the `batches` view and the card view.

## Non-goals that still hold

- No database or mutable promotion state. History and lineage live in Git.
- No parallel tries. The loop is strictly sequential and one run owns a project.
- No mid-try resumability. Resume granularity is the last commit.
- No framework memory side-channel. The conversation learns of earlier tries only from the released projection.
- No memory synthesis, output transform or confidential-data routing abstraction. A plugin that needs one makes its own model call through its own client.
- No shared abstraction for one consumer. Extract a helper only when a second plugin duplicates more than about 100 lines of non-trivial logic.
- No signal wiring beyond treating `KeyboardInterrupt` as an interrupt.

## Gaps against the PRD

These are the places the code differs from intended behavior. Cleanup that depends on a gap closing waits for its replacement.

| PRD | Code today |
|---|---|
| R1 role independence | One conversation proposes, builds and writes the lesson. The evaluator is a plugin scoring script. Reads are worktree-wide. |
| O2, O3, O9 | `optimize --instruction` for a change, `integrate` (squash and delete). No `change` or apply. |
| O4 | `clo run` executes `HEAD` or a named revision, continues the revision's sample sequence, passes earlier answers to a plugin that declares `reuse`, records a batch and returns a combined view on request. `clo show --view batches` lists batches. `recorded` is never a combined source, `excluded` has `evidence` and `context` reasons, and `show` answers no other view. |
| G1 branches and records | Tries commit in place on the caller's branch. No `optimize/<id>`, start, end or selection commit. An experiment is recognized by goal hash. |
| M1, M2, S3 | Primary metric, constraints, eligibility, best, stall and `target_score`. No rubric, typed observations, summaries or target conditions. |
| S1 | `max_iterations` counts non-abandoned tries and `max_abandoned_iterations` counts abandons separately. |
| F3 | A restart continues by goal hash, not by optimization ID. |
| C1, C2, C3 | No JSON Schema export. `clo run` and `clo status` use the caller documents, but the other commands' errors lack stage and guidance. The error documents of `clo run` carry `run_id` and `pinned_revision` once assigned, and `clo show` takes the request keys of the batches view. `clo run` writes the event file that `clo status` reports, with the contract's kinds, sequence and identities, but as each stage returns rather than as the plugin works; every other command writes none. [Caller contract](caller-contract.md) spells the intended shapes. |
| N1, N2 | The built-in adapter has a fixed 300 s timeout, and plugin hook deadlines are constants in `core/plugin_hooks.py`, not policy. The audit record has no tokens, cost or model. |
| G2 | A batch's `evidence_status` checks existence, path containment, digest algorithm and digest on every listing, so a batch has integrity. There is no format version, and `clo evidence` is not built. |
| O11 | `clo status` always reports `unfinished` as empty. The optimize path takes the project lock but writes no writer record, so `clo status` reads it as idle. |
| P1 | Adapters supply one `prompt_fragment`. No per-role advice or typed questions. |
