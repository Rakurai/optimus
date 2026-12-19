# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that autonomously optimizes LLM-based plugins by running a closed evaluation loop: **propose → check → run → evaluate → commit**. Experiment history lives in structured git commits — there is no database.

## How it works

An optimization run creates a dedicated branch (`clo/experiments/{run-id}`) and records one experiment per iteration. Each iteration is one conversation with a model, which edits a candidate copy of the plugin (an isolated git worktree) with file tools:

1. **Propose** — the model reads the plugin's surface and the results of earlier experiments, edits the candidate, and replies with a hypothesis. It can instead reply that no further change is worth trying.
2. **Check** — `clo` checks the candidate's diff: first the framework's own checks (surface compliance, syntax), then the adapter's `check`. Objections go back to the model for another attempt, within a bounded retry budget. A first candidate with no edits is also an objection.
3. **Run** — the adapter runs the candidate. Only output the adapter reports as not comparable (a timeout or a nonzero exit, for example) goes back to the model as a repair turn, within a bounded budget. Each repair turn counts against the budget and passes through Check again. A repair that leaves the candidate identical to the execution that just failed does not run again, so it takes a changed candidate to spend a new execution. The last repair turn can still produce a changed candidate that executes. When no repair turns are left after a failure, or after an unchanged reply, the iteration is abandoned once with `repair_burnout`. Any other runner or evaluator failure halts the run, as does a platform execution whose outcome is unknown, such as an excess or unacknowledged submission. It is never resubmitted.
4. **Evaluate** — the adapter scores the run, and the model replies with a lesson.
5. **Commit** — `clo` commits the experiment with structured `CLO-*` git trailers.

An iteration ends in one of two recorded outcomes. A **measured** experiment has a usable primary score, which can be unchanged, lower, or zero, and it is committed with its metrics and lesson. An **abandoned** iteration is committed as an empty marker with a `CLO-Abandoned: <reason>` trailer. It happens when a retry budget runs out, a reply is malformed, or the evaluation has no usable primary score. A **halt** or an **interrupt** is a command outcome and records nothing for the iteration in flight. See [Ending a run from the conversation](#ending-a-run-from-the-conversation).

The best experiment is derived from history at query time. No mutable promotion state exists. See [Reading results](#reading-results) for how eligibility, comparison and `clo apply` fit together.

See [docs/architecture.md](docs/architecture.md) for diagrams and detailed layer descriptions.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- A `python` executable on the `PATH` of the shell that runs `clo`. The built-in adapter starts `clo/runner.py` and `clo/evaluator.py` with the first `python` it finds there, which can be a different interpreter from the one `clo` runs on
- A model endpoint for `clo optimize` only: an Anthropic-compatible API reachable with the credential in the environment variable named by `optimizer.api_key_env` (default `ANTHROPIC_API_KEY`). See [Optimizer settings](#optimizer-settings). `clo evaluate` needs no optimizer credential, but a plugin can need its own credentials, which its manifest declares.

## Installation

Install `clo` from a local checkout so the `clo` command is on your `PATH`:

```bash
git clone <repo-url>
cd optimus
uv tool install .
```

If `clo` is not found afterwards, run `uv tool update-shell` and open a new shell. To work on `clo` itself, run `uv sync --dev` instead and call `uv run clo` from the checkout.

## Quick start

### 1. Create a project

Work outside the `clo` source checkout, in a directory of your own. Start a new plugin with the built-in runner and evaluator layout, then make it its own Git repository:

```bash
clo scaffold my-plugin
cd my-plugin                  # run every later command from the plugin root
git init
printf 'clo/output/\n' > .gitignore
git add .
git commit -m "Initial plugin"
```

Or add `clo/` to an existing plugin repo, from its root:

```bash
clo init
```

`clo scaffold` writes a sample plugin, its prompt and config as the surface, and `clo/manifest.json`, `clo/policy.yaml`, `clo/runner.py` and `clo/evaluator.py`. It refuses and writes nothing when any of those paths exists. `clo init` writes the same `clo/` files with an empty surface and keeps any file that exists. `--runtime` only sets the `runtime.type` label in the manifest. The command that runs your plugin is `runtime.entrypoint`.

### 2. Configure your plugin

Edit `clo/manifest.json` to declare your optimization surface, the files the optimizer is allowed to change:

```json
{
  "id": "my-plugin",
  "name": "My Plugin",
  "runtime": { "type": "cli", "entrypoint": "python plugin/run.py" },
  "surface": [
    { "id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md" },
    { "id": "config.runtime", "kind": "json_config", "path": "plugin/config/runtime.json" }
  ]
}
```

Each surface entry's `id`, `kind`, `path` and `description` are shown to the model, and `surface_constraints` select entries by `id` and `kind`. The plugin's `id` and `name` and `runtime.type` are labels that do not change behavior.

Edit `clo/policy.yaml` to set your optimization objective:

```yaml
objective:
  primary_metric: field_f1
  direction: maximize
stop_conditions:
  max_iterations: 20
  max_abandoned_iterations: 5
  check_retry_cap: 2
  repair_attempts_cap: 3
```

`objective.primary_metric` is the name of a metric the evaluator reports. Its value must be a finite number, and zero is a valid score. The generated policy names `accuracy`, so rename it to match your evaluator.

**Adapt the generated plugin before you optimize.** A generated plugin only echoes its sample input. Its prompt and config are not read, so editing the surface changes nothing and the model has nothing useful to try. Replace `plugin/run.py` with your plugin, the sample input in `clo/runner.py` with representative input, and the placeholder score in `clo/evaluator.py` (1.0 when the plugin prints back the sample, 0.0 otherwise) with a score for what your plugin should produce. Then commit the changes.

### 3. Check the layout and measure once

```bash
clo scaffold-check    # check manifest, surface, runner, evaluator and secrets declarations
clo evaluate          # run the plugin and score it once
```

`clo scaffold-check` exits 1 and lists the problems it found when the layout is invalid, in text and in JSON. It loads the manifest's adapter and calls the adapter's own scaffold check, which a platform adapter can use to probe its platform, so it may need that platform's endpoint access. The built-in adapter probes nothing. `clo evaluate` needs no optimizer credential or experiment commit, but it runs your plugin, which can need its own values and can produce media that `clo evaluate` reports with the score and leaves in place. The sample plugin and the invoice example run offline. A runner or evaluator that fails makes `clo evaluate` exit nonzero with the reason, and it never turns a failure into a score. Relative and absolute `--plugin-dir` values name the same plugin.

### 4. Optimize

Commit your surface first, in the plugin's own Git repository. A run starts from the committed surface and refuses with `DIRTY_SURFACE` while a declared surface path has uncommitted changes.

```bash
export ANTHROPIC_API_KEY=...   # or the variable named by optimizer.api_key_env
clo optimize                   # run the optimization loop
```

Read `status` and `stop_reason` in the result. An aborted run exits 0. See [Exit codes of `clo optimize`](#exit-codes-of-clo-optimize).

### 5. Read the results and apply the best

```bash
clo runs              # runs and their recorded baselines
clo status            # current run state, best metrics, experiment count
clo history           # every experiment and abandoned marker on the run
clo show exp-001      # one experiment's facts and its diff against its comparison commit
clo apply             # install the best eligible experiment's surface (see Reading results for when)
```

## Reading results

- **Measured.** An experiment with a usable primary score is recorded as measured, including an unchanged score, a regression and a result that fails a constraint. `clo history` and `clo show` list it either way.
- **Eligibility.** An experiment or baseline is eligible when every constraint the platform reported is `passed`, and when it has none. A `failed` or `unverified` constraint makes it ineligible. Eligibility is checked before any score comparison.
- **Comparison.** The next iteration compares against and starts from the latest eligible measured experiment, or the measured baseline when there is none. The "best" experiment is the best eligible one under the objective's direction.
- **Application.** `clo apply` installs the best eligible experiment only when it strictly beats an eligible baseline. When the baseline is ineligible it installs the best eligible experiment whatever its score. Otherwise it reports that nothing improved and changes nothing.
- **Your choice.** `clo apply` takes no experiment argument. To use a different experiment, including an ineligible one, inspect it with `clo show` and take its commit with Git. Clo never selects it for you.

## Review and run one exact change (provisional)

`clo direct` reviews one exact edit on a starting revision you choose, runs it once under a grant you write, and reopens the retained result later from another process. It also resolves a lost reply, retries a known failure and repeats an unchanged version, each only when you ask. It makes no model call, scores nothing and starts no search. It never writes Main or the checked-out branch. The command spelling, JSON field names and the platform hooks behind them are provisional. No external API is settled, and only the offline reference platform exercises them. A platform that does not offer `prepare` and `run` is refused with `DIRECTED_UNSUPPORTED`. Reviewing an edit also needs `apply_request`, and `recover` needs the platform's optional `recover` (`RECOVERY_UNSUPPORTED` without it).

Every command answers two questions: is this attempt complete, and would asking again start more work? Only `run` with a new operation, `retry` and a deliberate repeat can start work. `list`, `show`, a repeated `run` and a repeated `retry` never do, and `recover` only asks the platform about a job it already recorded.

- **Review.** `clo direct review --base REV --request FILE` re-creates the candidate from `REV` in temporary storage, however old `REV` is, and shows the requested change beside the actual difference, the protected files, the domain targets the change affects, input digests, resolved settings, seed policy, expected work and blockers. It submits nothing and leaves the checkout, refs and ignored files as they were. `-o json` prints the review document, including `candidate_tree`, the Git tree of the reviewed candidate.
- **Grant.** You write the grant yourself, outside the proposal: candidate digest, base commit, expected project head, allowed paths, targets, input digests, replicas and outputs, and the submission budget. An unknown field is refused.
- **Run.** `clo direct run --review FILE --grant FILE --operation ID` rebuilds the reviewed candidate from the review's patch on the base without editing again, and checks it against the grant. A grant's `candidate_digest` is copied from the review and stays opaque. A changed base, project head, candidate, input bytes, scope, target, resources or a blocker exits 1 with nothing submitted. Otherwise it commits the operation, iteration and attempt identities to the branch `clo/directed/<iteration id>`, then dispatches once. Exit 0 returns an iteration whose outcome is `succeeded`, `partial`, `failed` or `uncertain`. An `uncertain` outcome means the platform may have accepted the submission, and it is never resubmitted. Repeating the same request is a local inspection: it returns the retained iteration, its files checked as they are now, and neither submits nor asks the platform anything, so an `uncertain` iteration stays `uncertain` until you run `recover`. A different request under the same operation is refused with `OPERATION_REUSED`.
- **Reopen.** `clo direct list` and `clo direct show --iteration ID` read refs already in the repository. They fetch nothing, write no branch, local or remote, and make no platform query, so a clone without the iteration's ref shows nothing until you fetch it yourself. `show` prints the operation, iteration and attempt identities, the parent, the outcome and every earlier attempt, and checks each retained file against its recorded digest, reporting it as `verified`, `missing` or `changed` without losing the other facts. Neither command starts work or writes a record. `show -o json` (and the shared reader `clo.core.directed.reopen`) returns `candidate_tree`, the exact Git tree that ran: the parent's tree with only the reviewed changes. It is kept under `candidate/` in the first commit of `clo/directed/<iteration id>`, so it survives checkout removal and any clone that fetched that branch's history. With the history and no media, `git diff-tree -r --name-status <parent> <candidate_tree>` lists the added, changed and removed files, and the retained files show `missing`. Such a clone cannot execute or publish. A record whose tree or parent is not in the repository, or whose identity contradicts its grant, is refused instead of shown as verified: `CANDIDATE_TREE_UNAVAILABLE` (fetch the iteration's history) or `CANDIDATE_TREE_MISMATCH`, exit 1. To retry, keep the review and grant files, the `clo/directed/<iteration id>` branch, the input bytes the grant names and `clo/output/<iteration id>/`. Uncommitted edits elsewhere in the working copy are safe: they never enter the tree. The iteration keeps what you approved (the request and the grant) apart from what actually happened (the settings and seed the platform reported for each attempt, the realized seeds and the receipts), so a difference between them is visible. The approval, including the reviewed settings and seed, is retained with the first claim before dispatch and no report replaces it, so `recover` and `retry` always judge a report against what you approved. The attempt records the platform's submission receipts, the seed each replica realized at each location beside the requested seed policy, and one entry per output slot, with a gap shown as no file and, when the platform explained it, the slot's terminal failure. A success report that contradicts its receipts, slots, settings or authorized work is not accepted as success: a missing, unknown, unidentified, duplicate, excess or mixed receipt, or a platform that reports its own uncertainty, is `uncertain` and keeps every job reference it gave, and a rejected receipt, changed setting or slot with no file is `failed`. A platform that reports failure before it submitted anything is `failed`. Reopening and a repeated `run` read the files as they are now, so media that moved away is `missing` and is never reported as verified.
- **Partial batch.** A platform that ran several members may explicitly settle a batch in which some outputs exist and each missing one has its own terminal failure. The outcome is `partial`: not `succeeded`, not a failure `retry` accepts, and unscored, because `run` assesses nothing and a partial result is never a publishable success. `show` lists each failed slot with the platform's reason after a restart, a rejected replica (known refusal, no job reference) beside a replica that failed at runtime, and the files that exist as `verified`. A file that later goes `missing` or `changed` is a local loss and does not alter the slot's recorded failure. A claim of `partial` that has a missing acknowledgement, work beyond the grant or output from a rejected replica is `uncertain`, and one with an unexplained gap or a slot holding both a file and a failure is `failed`. Only `clo evaluate` or a search can assess the available subset, and only when the platform says it is comparable.
- **Recover.** `clo direct recover --iteration ID` resolves an `uncertain` latest attempt after a lost reply. It asks the platform what it recorded for that attempt's own job, never submits and needs no candidate checkout. The iteration must be on a local branch and the attempt's output location `clo/output/<iteration>/<attempt>` must exist as a real directory; otherwise it exits 1 with `RECOVERY_REFUSED` and records nothing. It does not fetch and cannot rebuild a missing location. The lookup uses the manifest at the selected parent and the approval recorded in the iteration. The current `policy_path` and `trace_dir` are still passed in the recovery config, but they grant nothing: permission, limits and inputs come only from the recorded approval. The platform's report passes the same receipt, slot and file checks as a run and is retained under the same operation, iteration and attempt identities with each file checked against its digest. A settled attempt is returned as retained and the platform is not asked. Three cases stay uncertain or refuse. If the platform journaled its intent to submit but no acknowledged job, the iteration stays `uncertain`, keeps the journal as evidence and no job reference is invented. If the platform cannot establish the job (it is unreachable, the journal is missing or belongs to another attempt, or the stored job is not the one acknowledged to this attempt), `recover` exits 1 with `RECOVERY_REFUSED` and the record is unchanged. A report that names a job conflicting with a receipt already held keeps the attempt `uncertain`. A report of output outside the attempt's location or of a success with a slot that has no file is retained as `failed`, and so is a failure the platform reports, with its partial output. None of these becomes `succeeded`, and a `failed` attempt can then be retried.
- **Retry.** `clo direct retry --iteration ID --attempt ATTEMPT --review FILE --grant FILE` authorizes one more attempt after a known failure. It accepts only the latest attempt and only when it is `failed`; an `uncertain`, `succeeded` or `not_submitted` attempt is refused with `RETRY_REFUSED`, so resolve an uncertain one with `recover` first. The review and grant must be the documents the iteration was authorized with (`RETRY_REQUEST_CHANGED` otherwise), and they are checked again against the project as it is, so a moved head, changed input bytes or changed candidate exits 1 with nothing submitted (a grant that no longer holds is stale; write a new one under a new operation). The new attempt gets its own identity under the same iteration and is retained before the platform is called. Every earlier attempt and its files stay. If dispatch is then refused because the new attempt's output location was already claimed (`OUTPUT_CLAIMED`), the new attempt is retained as `not_submitted`. Nothing was submitted, but that attempt is now the latest, so `retry` refuses it with `RETRY_REFUSED`; start again with a new `run` under a new operation. Repeating the command, or running it twice at once, starts nothing more: it returns the retained iteration.
- **Repeat.** `clo direct review --base REV --unchanged` reviews `REV` as it is, with no request and no edit. It shows no difference and the settings and inputs `REV` would actually run with, so you review what will run and not an invented change. Authorize it with a grant and a new `--operation`. Each authorized repeat gets a new operation, iteration and attempt, and the earlier result stays as it was. A `--request` that changes nothing is still blocked as `NO_CHANGE`, and a search still rejects an unchanged automatic proposal.

To try it offline, work from a checkout of this repository. The reference platform and project builder live under `tests/reference_platform/`. `jq` writes the grant here only to keep the steps short; the grant is yours to author.

```bash
uv tool install .                                           # puts clo on PATH
uv run python -m tests.reference_platform.project ../ref-project
export PYTHONPATH="$PWD/tests/reference_platform"           # lets clo import the reference platform
export REFERENCE_LEDGER="$PWD/../ref-ledger.jsonl"          # the platform's own count of submitted jobs
cd ../ref-project                                           # a project outside the checkout; HEAD~1 is the older base
echo '{"set": {"tint.strength": 0.2}}' > ../request.json
clo direct review --base HEAD~1 --request ../request.json -o json > ../review.json
jq '{candidate_digest, base_commit: .base.commit, expected_head: .project_head,
     allowed_paths: .scope.allowed_paths, targets: .targets, inputs: (.inputs | map({(.slot): .sha256}) | add),
     resources: {replicas: 1, outputs: 1}, budget: {submissions: 1}}' ../review.json > ../grant.json
clo direct run --review ../review.json --grant ../grant.json --operation op-1 -o json > ../run.json
clo direct list
clo direct show --iteration "$(jq -r .iteration_id ../run.json)"
grep -c '"kind": "submit"' "$REFERENCE_LEDGER"              # 1 job submitted; repeating the run command adds none
```

Then lose a reply, recover it, retry a failure and repeat the unchanged version. Each `grep` is the platform's own count, independent of `clo`.

```bash
REFERENCE_FAULT=die_after_ack clo direct run --review ../review.json --grant ../grant.json --operation op-2
ITER2="$(clo direct list -o json | jq -r '.[] | select(.operation_id == "op-2") | .iteration_id')"
clo direct show --iteration "$ITER2"                        # uncertain: a local read that asks the platform nothing
grep -c '"kind": "lookup"' "$REFERENCE_LEDGER"              # 0: reading asked the platform nothing
clo direct recover --iteration "$ITER2"                     # succeeded, same identities, no new submission
grep -c '"kind": "submit"' "$REFERENCE_LEDGER"              # 2 in all: op-1 and op-2, recovery added none

REFERENCE_FAULT=fail_with_partial clo direct run --review ../review.json --grant ../grant.json --operation op-3
ITER3="$(clo direct list -o json | jq -r '.[] | select(.operation_id == "op-3") | .iteration_id')"
clo direct retry --iteration "$ITER3" --attempt "$ITER3-attempt-001" --review ../review.json --grant ../grant.json
clo direct show --iteration "$ITER3"                        # two attempts: the failed one is kept

clo direct review --base HEAD~1 --unchanged -o json > ../same.json
jq '{candidate_digest, base_commit: .base.commit, expected_head: .project_head, allowed_paths: .scope.allowed_paths,
     targets: .targets, inputs: (.inputs | map({(.slot): .sha256}) | add), resources: {replicas: 1, outputs: 1},
     budget: {submissions: 1}}' ../same.json > ../same-grant.json
clo direct run --review ../same.json --grant ../same-grant.json --operation op-4    # a new iteration; op-1's result is untouched
```

Set `REFERENCE_FAULT` for one `run` to `die_after_submit` (the job is submitted, then the process ends before any job reference is journaled: `uncertain`, and `recover` keeps it uncertain), `die_after_ack` (the job reference is journaled first, so `recover` can establish it), `fail_with_partial` (a partial file is kept: `failed`), `widen_scope` (the edit also touches a protected file: refused) or `resource_blocked` (a blocker: refused). For one `recover`, `lookup_unreachable` (refused, record unchanged), `lookup_conflict` (a second accepted job: stays `uncertain`), `lookup_foreign` (output outside the attempt's location: `failed`), `lookup_incomplete` (a slot without a file: `failed`) and `lookup_failed` (the job failed: `failed`) show that no lookup becomes `succeeded` unless the platform's report agrees with its receipts. Reopening works after the temporary storage is removed and the checked-out branch has moved on.

## Optimizer settings

`clo optimize` runs each iteration as one conversation with a model, which edits the candidate worktree with file tools. The `optimizer` section of `clo/policy.yaml` selects the endpoint and bounds each turn. Every key is optional:

```yaml
optimizer:
  base_url: null              # endpoint URL; falls back to ANTHROPIC_BASE_URL, then the provider default
  model: null                 # model name; null leaves the choice to the endpoint's default
  api_key_env: ANTHROPIC_API_KEY
  config_dir: null            # parent for each conversation's scratch directory; null uses the system temp dir
  endpoint_name: default      # label written to the audit log, not checked against the real endpoint
  hosted: false
  turn_max_turns: 30
  turn_deadline_seconds: 900
```

- **Credential.** Export the variable named by `api_key_env` before running `clo optimize`. If it is unset or empty the command fails with `ENDPOINT_UNCONFIGURED` before any iteration starts. The key reaches only the conversation's child process; it is never written to the audit log or to a commit.
- **Model.** `model` names the model the conversation requests. When it is `null` the endpoint's default applies.
- **Endpoint limits.** `base_url` (or `ANTHROPIC_BASE_URL`) chooses where the conversation's requests are sent, and `clo` asks the Claude CLI child to skip nonessential traffic. `clo` cannot verify the destination, so `endpoint_name` is only a label. It also cannot count or cap requests. `turn_max_turns` bounds the model's steps within a turn, and one step can make more than one request. Run `clo optimize` only against an endpoint you trust with the plugin's files, and enforce destination and request volume at the endpoint or network.
- **Hosted configuration.** `hosted: true` is not supported in this release; `clo optimize` refuses it with `ENDPOINT_UNSUPPORTED`. Leave it `false`.
- **Turn bounds.** `turn_max_turns` caps the model's steps within one turn (default 30). `turn_deadline_seconds` (default 900) is enforced: a turn that has not ended when it elapses is cut off, its CLI child is ended and the run halts with the halt kind `deadline_exceeded`. Both must be positive integers.
- **Scratch configuration.** Each conversation gets a fresh scratch configuration directory (under `config_dir` when set) that is removed when the conversation closes, so nothing from your own Claude configuration leaks in.
- **What the conversation can touch.** The model reads and searches files only inside the candidate worktree, and writes only inside the declared surface, narrowed by `surface_constraints` when the policy sets it. It has no shell or network tool, and it loads no settings, hooks, skills or MCP servers from the plugin or the environment. A call outside these limits is refused and returns to the model as a tool error; a refusal does not count against `check_retry_cap`. The diff check after each turn is the backstop: a change outside the permitted surface is rejected whatever the tools allowed. One gap remains: `Glob` can list the names, never the contents, of paths outside the worktree.

### The audit log

Each run appends one JSON line per model call (one conversation turn) to `clo/output/<run-id>/audit.jsonl`:

| Field | Meaning |
|-------|---------|
| `run_id` | the run |
| `experiment_id` | the iteration's experiment |
| `role` | always `experimenter`, the label of the one conversation that calls the model |
| `endpoint` | the `endpoint_name` setting, a label you choose |
| `outcome` | `completed`, `failed` or `cancelled` |
| `duration_seconds` | wall-clock time of the call |

The log holds identifiers, outcome and timing only, never prompt, response or file content. It lives under `clo/output/`, which is never committed.

### Ending a run from the conversation

- **`agent_stop`.** When the model replies that no further change is worth trying, the run ends cleanly with stop reason `agent_stop`. That iteration records nothing and does not count as abandoned.
- **A turn that ends badly.** A turn that has no valid reply ends in one of two ways. A **halt** stops the run with exit code 2 and error code `conversation_halt`. The JSON error's `details.halt_kind` and the text message name the kind: `api_error` (the model call failed after the CLI's own retries), `authentication_failed`, `deadline_exceeded` (the turn outlived `turn_deadline_seconds`), `interrupted_stream` (the response stream was cut) or `unclassified` (an ending that is not understood, including a failed SDK disconnect after a good reply). A halt records nothing for that iteration and does not use a `max_abandoned_iterations` slot. Continue with `clo optimize --run-id <id>`.
- **Abandoned iterations.** An **abandon** records a marker commit and uses a slot. The reason says what happened and the stage says where. `proposal_malformed` (stage `propose`) covers an opening, Check or repair turn that ended at the turn limit or the CLI's structured-output retry limit, or returned a reply that fails validation or is empty. `lesson_malformed` (stage `evaluate`) is the same for the evaluation turn that writes the lesson. `check_burnout` (stage `check`) means the Check retries ran out. `repair_burnout` (stage `repair`) means the repair cap was reached. `primary_missing`, `primary_malformed` and `primary_nonfinite` (stage `evaluate`) mean the evaluation had no usable primary score. A marker written under a reason this release does not recognize is shown with that reason as recorded and a stage of `not recorded`.
- **Interrupt.** Ctrl-C exits 130, records nothing for the iteration in flight and uses no slot.
- **Before the baseline is recorded.** A halt or an interrupt then leaves no run branch. When you gave `--from` or `--policy`, the message says to start the run again with them, because they apply only to a new run.

### Continuing a run

`clo optimize --run-id <id>` continues a run from its committed history.

- **Which policy applies.** A new run uses one policy for everything: the selected file, `clo/policy.yaml` or the `--policy` file, sets the criteria and is read by the runner, and its bytes are stored in the baseline commit. A continuation takes its criteria (objective, stop conditions, retry caps, surface constraints, optimizer settings) from the `clo/policy.yaml` in the current checkout, and `clo apply` reads the same file. The runner still reads the `clo/policy.yaml` inside each candidate checkout, which holds the policy stored when the run began. The two differ when the checkout's file changed after the run began or the run began with `--policy`. `--policy` cannot be given on a continuation.
- **Keeping the same objective.** The commands below use `run-123` as an example run id; substitute the real one. `git diff clo/experiments/run-123 -- clo/policy.yaml` shows how the checkout's policy differs from the stored one, and `git show clo/experiments/run-123:clo/policy.yaml` prints the stored file. Changing only the direction of the primary metric changes how experiments rank, not their units. Changing the primary metric can mix units: the recorded previous score comes from the measured parent under the original objective, so a continuation pairs it with the new metric. For example, changing the primary from `score` (0.7) to `latency` (5) can record the continued experiment as latency 0.7 to 6, not 5 to 6. `clo` does not refuse either change. Start a new run for any changed objective.
- **Halted experiments.** A platform failure, evaluator failure or change to the measured files halts the experiment with exit 2. No measurement or abandonment is recorded. The run keeps its iteration slot. Inspect the attempts under `clo/output/<run-id>/<experiment>/attempt-NNN/`, for example `clo/output/run-123/exp-001/attempt-001/`. Partial files and earlier repairs stay there after the checkout is removed. Once safe, use `clo optimize --run-id <id>` to resume. Omit `--from` and `--policy` on a continuation. The same experiment starts a fresh conversation with its own repair allowance. Its executions take new attempt numbers. Only a successful measurement names the output that produced it.
- **Interrupted experiments.** Ctrl-C removes the current worktree and the files claimed during that interrupted retry. Earlier halted attempts stay intact. On a platform that prepares candidates, an attempt that already settled (its `.clo-attempt.json` is written) also stays, and it is not a measurement: the continuation takes the next attempt number. After a kill, restart removes an orphaned worktree and only its claimed, unretained output. If the worktree disappeared before the commit, the claimed output stays and the next execution takes a new number. An occupied location with no recorded claim blocks execution with `OUTPUT_CLAIMED` (exit 1). Inspect it before moving your own files.
- **Halted or interrupted baselines.** Look in `clo/output/<run-id>/baseline/attempt-NNN/`. An infrastructure failure or a change to the measured surface halts with exit 2. Ctrl-C during baseline execution exits with 130 once the platform call returns. The discard message refers to the measurement. Claimed output stays local, even after a process kill. An empty attempt keeps its number.
- **Retry after a halt or interruption.** Resolve any uncertain submission with the platform first. Only an explicit command starts another attempt. For an unrecorded baseline, repeat the original new-run command with the same run ID and starting options. After success, `clo runs --output json` shows the recorded reference when supplied.
- **Unusable baseline.** No comparable output or a missing or invalid primary metric ends the run with `baseline_unusable` (exit 0). This includes a nonzero runner exit with the built-in subprocess adapter. Fix the plugin and use a new run ID. A repeat that encounters the retained leaf refuses with `OUTPUT_CLAIMED`.
- **When a new run id is needed.** A run branch with no usable baseline record cannot be continued and ends `aborted` with `run_not_continuable`. Use a new run id there, and also to start over with a different `--from` or `--policy`.

## CLI reference

| Command | Purpose |
|---------|---------|
| `clo init` | Add `clo/` metadata to an **existing** plugin repo. Keeps files that exist |
| `clo scaffold` | Generate a **new** complete example plugin (code + `clo/` metadata) from scratch. Refuses to overwrite |
| `clo scaffold-check` | Plugin-scaffold check: manifest, surface, runner, evaluator, secrets. Loads the adapter and calls its scaffold check, which may probe its platform. Exits 1 when invalid |
| `clo evaluate` | Run the plugin and score it once. Needs no optimizer credential or experiment commit. Exits nonzero on a failed runner or evaluator |
| `clo optimize` | Run the optimization loop. Refuses to start while the surface has uncommitted changes (`DIRTY_SURFACE`). `--run-id <id>` names or continues a run; `--from <rev>` starts a new run from the surface at that revision (default `HEAD`); `--policy <file>` starts a new run under that policy file instead of `clo/policy.yaml`. `--from` and `--policy` on an existing run id fail with `RUN_EXISTS`. See [Continuing a run](#continuing-a-run) for the policy a continuation uses |
| `clo apply` | Install the best eligible experiment's surface into the working tree when it strictly beats an eligible baseline, or whatever its score when the baseline is ineligible; otherwise report that nothing improved and change nothing. Refuses a run branch that has no baseline record |
| `clo runs` | List every run with its recorded baseline |
| `clo status` | Current run state, best metrics, experiment count |
| `clo history` | List all experiments on a run's branch; `--run <id>` selects a run (default: the latest), including one still in progress |
| `clo show` | Full details + diff for one experiment; `--run <id>` selects the run (default: the latest). An unknown run is `RUN_NOT_FOUND` |
| `clo direct` | Provisional. `review` (or `review --unchanged`), `run`, `show`, `list`, `recover` and `retry` one exact change on a chosen starting revision, with no search or scoring. Only `run` and `retry` can submit. See [Review and run one exact change](#review-and-run-one-exact-change-provisional) |

All commands support `--output json`. Exit 0 = success with bare typed JSON on stdout; non-zero exit = `CLIError` JSON on stderr.

### Exit codes of `clo optimize`

| Exit | Meaning |
|------|---------|
| 0 | The run ended. `status: completed` means a stop condition was met or the model chose to stop. `status: aborted` means it stopped before iterating (`missing_inputs`, `baseline_unusable` or `run_not_continuable`) with the reason in `stop_reason`. `missing_inputs` means a value the manifest declares as required for the runner or the evaluator is unset or empty, which `clo` finds after the declaration, dirty-surface and endpoint refusals and before any measurement. Check `status` even at exit 0 |
| 1 | The command refused to start (for example `DIRTY_SURFACE`, `RUN_EXISTS`, `DECLARATION_CONFLICT` or `ENDPOINT_UNCONFIGURED`), or an adapter refused an output leaf already claimed (`OUTPUT_CLAIMED`). Nothing was measured or recorded for the refused step |
| 2 | **Halted**: the run stopped on a conversation, integrity or infrastructure failure, with nothing recorded for that iteration. This is not the exit-0 `aborted` status. Fix the cause and continue with `--run-id` |
| 130 | **Interrupted** with Ctrl-C, which is neither aborted nor halted. Nothing is recorded for the iteration in progress. Continue with `--run-id` |

See [Ending a run from the conversation](#ending-a-run-from-the-conversation) for halts and abandons, and [CLI Run Outcomes](docs/architecture.md#cli-run-outcomes) for the full table.

## Writing an adapter

An adapter connects `clo` to a platform: it runs the plugin, scores a run, and can object to a candidate diff. The adapter contract is the `PlatformAdapter` protocol. Subclass `BasePlatformAdapter` for defaults of the optional members, name the class in `manifest.platform`, and let `clo` load it through the registry. The hooks, a working example, environment scoping, run and output identity, and failure behavior are in the [adapter interface](docs/adapter-interface.md); the loop that calls them is in [Adapters](docs/architecture.md#adapters). The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`.

## Development

```bash
uv sync --dev                                    # install in editable mode
make setup                                       # install and enable the pre-commit hook
make check                                       # lint + types + tests
uv run pytest                                    # run tests (no LLM calls)
uv run ruff check src/ tests/ examples/          # lint
```

### Test layers

- **Unit tests** — deterministic logic, no LLM, no subprocess. Run in CI.
- **Integration tests** — full loop against a stub model endpoint, real git, real adapter.
- **Smoke tests** (`pytest -m smoke`) — real LLM calls, not run in CI.

## Project structure

```
src/clo/
├── cli/          # Typer commands
├── core/         # Run loop, iteration and conversation, Check stage, endpoint, release and audit seams, git ops
├── adapters/     # PlatformAdapter protocol + BasePlatformAdapter (abstract) + CLISubprocessAdapter (built-in) + registry
├── models/       # Pydantic v2 data models 
└── prompts/      # Externalized prompt templates for the conversation's turns
```

## Documentation

- [Intent](docs/intent.md) — who `clo` is for and what it guarantees
- [Architecture](docs/architecture.md) — system diagrams, layer responsibilities, data flow
- [Glossary](docs/GLOSSARY.md) — canonical terms
- [Code standards](docs/CODE_STANDARDS.md) and [test standards](docs/TEST_STANDARDS.md) — engineering conventions
- [Future work](docs/FUTURE.md) — planned enhancements beyond v1
- [ADRs](docs/adr/) — architecture decision records
- [Delivery primer](docs/agents/workflow.md) — branch, planning and validation choices for delivery

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, runner, evaluator and plugin code. Its README explains what the deterministic example can and cannot demonstrate.
