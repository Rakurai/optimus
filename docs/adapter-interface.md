# Adapter interface

## MVP2 responsibilities under design

Both a directed client and an approved search need the following capabilities. Optimus conveys the chosen effect, exact starting version, constraints and authority. The platform supplies the expertise to implement the change. These are required behaviors for the next design review. They do not define new hooks or require an installed adapter to implement them today.

| Capability | Platform contribution |
| --- | --- |
| Discover | Describe available operations, resources, installed models and limitations. Identify which required facts are unknown. |
| Inspect | Explain a version's inputs, outputs, controls, dependencies and bindings in terms the driver can use. |
| Create | Construct a draft from a request and available capabilities, including required slots before their values are supplied. |
| Modify | Apply exact changes or guide the editor through structural changes. Identify affected files, controls, bindings and dependencies. Removing an input may also require replacing an encoder and repairing downstream connections. |
| Validate | Check structure, bindings and resources. Distinguish a valid draft awaiting inputs from an executable candidate. Report errors before dispatch. |
| Execute | Submit the approved version with resolved inputs. Correlate it with platform work and retain status, actual settings and available artifacts even if assessment never runs. |
| Measure | Assess a specified retained execution using the requested criteria. Return values and checks, or an explicit gap. Preserve prior assessments. |

The plugin can describe required changes but cannot expand permission. Optimus checks the actual diff against the authorized operation. For example, removing a slot may authorize coordinated binding changes without granting access to the evaluation criteria. Both drivers must be able to use these operations without understanding the platform's graph encoding.

Before freezing any API or wire representation, Optimus and the platform author must jointly demonstrate structural edit scope, durable output before assessment, lost submission acknowledgment and repeated measurement. Agree how to correlate a submission, locate retained artifacts and report partial or unknown outcomes. If submission cannot be established, expose the uncertainty and withhold automatic resubmission. Optimus records history and controls publication. No platform writes Main.

## Released adapter contract

This document owns what an external platform adapter must do and what `clo` does with the result. The typed owners hold names and signatures: `PlatformAdapter` in `src/clo/adapters/base.py`, `BasePlatformAdapter` and its helpers in `src/clo/adapters/base_adapter.py`, and `ExecutionConfig`, `RunnerOutput` and `EvaluationResult` in `src/clo/models/evaluation.py`. An adapter is trusted local code that runs in the optimizer's process. The loop that calls it is in [the architecture](architecture.md#adapters).

## Discovery and configuration

`registry.load_adapter(manifest, policy)` is the only way to obtain an adapter. `manifest.platform` selects it: a `pkg.mod:Class` string is an explicit import, a bare name is an entry point in the `clo.platforms` group, and unset is the built-in `CLISubprocessAdapter`. The class is constructed with no arguments. Its optional `platform_config_schema` and `platform_policy_schema` validate `manifest.platform_config` and `policy.platform_policy` at load time, before any model call or execution. Platform settings live only in those two sections.

`clo scaffold-check`, `clo evaluate` and `clo optimize` all load the adapter this way and validate the manifest's declarations first (see [Environment](#environment)).

## Hooks

Subclass `BasePlatformAdapter`. It leaves `scaffold_check`, `run`, `has_comparable_output` and `evaluate` abstract and defaults the rest.

- `prompt_fragment()` returns platform guidance for the conversation's opening turn. It is plain domain guidance with no role or persona framing. An empty string is valid.
- `check(diff, context)` runs after the framework floor (effective surface, then syntax) passes, on the unified diff of the candidate against the measured parent, additions and deletions included. Return objections for platform rules the floor cannot know. An empty list passes. The loop sends every objection of a round together, and each round counts once against `check_retry_cap`. The loop blocks an unchanged candidate itself, so `check` never sees an empty diff.
- `scaffold_check(plugin_dir, manifest, env)` inspects the authored layout. `env` holds only the names under `secrets.scaffold` that are set. An unset name is absent, and absence is not a failure.
- `run(plugin_dir, manifest, config)` executes the plugin in `plugin_dir`, which is the execution checkout, not the original project. It claims `config.output_dir` and captures `stdout` and `stderr` (`""` for none, `None` when the platform cannot expose them).
- `has_comparable_output(output)` decides whether `evaluate` can score the run. `False` starts a repair turn with `describe_runner_output(output)` as the released failure description.
- `evaluate(output, plugin_dir, manifest, config)` scores the run. `config` is the context of the execution that produced `output`.

A complete synthetic adapter, loaded as `"platform": "render_platform:RenderAdapter"`. Each execution writes one small text file standing in for media, so the example runs offline:

```python
import hashlib
import tempfile
from collections.abc import Mapping
from pathlib import Path

from clo.adapters import BasePlatformAdapter
from clo.adapters.base import CheckContext, CheckObjection
from clo.adapters.base_adapter import claim_output_leaf
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class RenderAdapter(BasePlatformAdapter):
    def prompt_fragment(self) -> str:
        return "Each execution renders one synthetic file. Keep sampler steps between 1 and 50."

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        if "steps: 0" in diff:
            return [CheckObjection(severity="high", message="steps must be at least 1")]
        return []

    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return []  # probe env["RENDER_URL"] when it is present

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        leaf = claim_output_leaf(config)
        if leaf is None:  # standalone: choose a fresh directory under the project root
            renders = plugin_dir / "renders"
            renders.mkdir(exist_ok=True)
            leaf = Path(tempfile.mkdtemp(prefix="render-", dir=renders))
        run_id = config.run_id or config.env.get("RENDER_RUN_ID", "standalone")
        basis = f"{run_id}/{config.experiment_id}"  # the same for every attempt of an experiment
        seed = int.from_bytes(hashlib.sha256(basis.encode()).digest()[:4], "big")
        render = leaf / "render.txt"
        render.write_text(f"synthetic render, seed {seed}\n")
        root = (config.project_dir or plugin_dir).resolve()
        ref = render.resolve().relative_to(root).as_posix()
        return RunnerOutput(stdout="", stderr="", artifacts={"render": ref})

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return "render" in output.artifacts

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        evidence = output.artifacts["render"]  # relative to the project root, never absolute
        if "ANALYST_KEY" not in config.env:
            return EvaluationResult(aggregate_metrics={}, judgment="unjudged", evidence_ref=evidence)
        return EvaluationResult(aggregate_metrics={"quality": 0.0}, evidence_ref=evidence)
```

Its manifest declares `"secrets": {"optional": ["RENDER_URL"], "scaffold": ["RENDER_URL"], "standalone_run_id": "RENDER_RUN_ID", "evaluator": {"optional": ["ANALYST_KEY"]}}`. The example makes no claim about file names: the platform picks its own, and `clo` only records the `evidence_ref` it is given.

## Starting an empty project

A platform can offer `bootstrap(project_name: str) -> Manifest` (`BootstrapPlatform`, optional and not part of `PlatformAdapter`) so a client can start a project that has no graph yet. `clo direct start` resolves the platform from the explicit name the caller gives, through `registry.load_adapter`, with no policy. Optimus calls the hook once and keeps the returned manifest in memory.

- The hook returns the platform's initial manifest and writes nothing: no platform file and no platform state. Optimus persists only the validated `clo/manifest.json`.
- The manifest must declare the selected platform in `platform`. A different declaration is refused, because the project would later resolve to another adapter.
- The registry, the declared identity and the ordinary declaration checks (see [Environment](#environment)) govern the manifest as they do any other. A raised hook failure is redacted like any other platform failure.
- A platform that omits the hook cannot start an empty project, and `clo direct start` refuses it. Every other hook is unaffected.

## Structural edits

A platform can offer `structural_paths() -> list[str]` (`StructuralPlatform`, optional and not part of `PlatformAdapter`) so a directed change may write files the plugin's editable surface excludes, such as input declarations and image bindings that a new workflow needs. The hook declares repository paths for a structural operation independently of any candidate: never derive them from changed files, inferred targets or an edited manifest.

- **Selection.** Only a caller that passes `--structural` to `clo direct review` gets the paths. The review lists them beside the ordinary editable files and records that it is structural. Ordinary review, unchanged regeneration (which cannot be structural) and search permissions are unchanged, and the hook is not called for them.
- **Grant.** The operator supplies the grant separately from the review. `run` and `retry` re-derive the candidate under the review's mode, from the platform and project as they are, never from the supplied review. The grant must cover every file the candidate changes and every target the platform reports, and may name no path beyond the editable surface plus the declared structural paths. A forged review, a missing permission or an edit outside that set submits nothing.
- **Targets.** A target is an opaque string the platform names. `clo` compares it with the grant by equality and never interprets it.
- **Inputs.** A review shows unresolved inputs, and an unresolved input blocks submission as it does for an ordinary change.
- **Without the hook.** `clo direct review --structural` is refused with `STRUCTURAL_UNSUPPORTED`, and every other command is unaffected.

## Environment

`manifest.secrets` (`SecretsConfig`) declares environment variable names, never values, by recipient.

| Recipient | Declared in | Receives |
| --- | --- | --- |
| Runner | `required`, `optional` | Those values. A standalone runner also receives the variable named by `standalone_run_id`, which carries an operator-chosen run ID. An optimization run never sets it. |
| Evaluator | `evaluator.required`, `evaluator.optional` | Those values only, such as an analyst key. |
| Scaffold probe | `scaffold` | Those values only. A name here may repeat a runner name, such as an endpoint. |

Declarations are validated as structure before any value is read or any expensive work starts. `check_declarations` rejects an invalid name, a name repeated for one recipient (including the same name both required and optional), a name declared for different recipients other than the runner and scaffold pair, and any optimizer credential: the SDK's own variables and the policy's `optimizer.api_key_env`. Standalone evaluation has no validated policy but still reads `optimizer.api_key_env` from the policy file, so a plugin cannot declare that name either. A conflict is refused before anything launches.

Values are read only after validation. An unset or empty required name refuses the command; `"0"` is a value, and an unset optional name stays absent. Each recipient gets its own copy: the runner's `config.env` never holds an evaluator value, and the evaluator's never holds a runner value.

A child process of `CLISubprocessAdapter` receives that recipient's declared values plus the minimum runtime it needs to start: path, home and user, locale and timezone, temporary directories, the active virtual environment and the Windows system variables, as listed in `cli_subprocess.py`. It receives no optimizer credential and no other ambient variable. An adapter that launches its own children owes them the same boundary.

## Execution context

`ExecutionConfig` is the context of one actual execution.

| Field | Optimization (baseline included) | Standalone `clo evaluate` |
| --- | --- | --- |
| `run_id`, `experiment_id`, `attempt_id` | Set. The baseline is `experiment_id="baseline"` and its attempts are numbered from `attempt-001`: each execution, including a retry under the same run id, gets the next number. | `None` |
| `project_dir` | The original project root | The project root |
| `policy_path` | A copy of the run's selected working policy (the `--policy` file when given) | The plugin's `clo/policy.yaml` |
| `experiment_dir` | `<project>/clo/output/<run>/<experiment>/` | `None` |
| `output_dir` | The fresh leaf `<experiment_dir>/<attempt_id>` | `None`; the runner chooses where its media goes |
| `trace_dir` | Worktree-scoped and removed with the checkout | `clo/traces/` of the plugin |
| `env` | The recipient's declared values | The recipient's declared values, with the declared run ID for the runner |

`run_id` and `experiment_id` stay the same across every repair of an experiment. Each actual execution gets its own `attempt_id`, so a repair never overwrites an earlier attempt. A candidate that fails Check consumes no execution and no attempt. A platform that needs a reproducible seed derives it from `run_id` and `experiment_id`, never from `attempt_id` or the leaf, so a repaired candidate differs from its failed predecessor only by the change. The baseline's seed differs from every experiment's because its `experiment_id` is `baseline`. Optimus supplies no seed itself. Optimization uses a linked checkout and a directed execution a detached checkout of the chosen base. In both, `plugin_dir` is the checkout being measured and `project_dir` the original project. Standalone has no selected base, so `plugin_dir` and `project_dir` are both the project root. A directed execution sets `run_id`, `experiment_id` and `attempt_id` to its operation, iteration and attempt identities, and its leaf is `clo/output/<iteration>/<attempt>`. A standalone execution through `prepare` and `run` may name its own evidence root in `ExecutionFacts.standalone_root`, and its reported paths are then relative to that root; a directed run or a search assigns the leaf and refuses a report that names another. Standalone has no run, experiment or attempt, so an adapter that wants a stable seed there takes the operator's declared run ID from `config.env`; the example above does. Each standalone execution still chooses a fresh location, because a fixed file name would overwrite the evidence of the previous run.

## Domain preparation in a search

A platform that also offers `prepare` (`DomainPlatform`; the hook's name and shape are provisional until the consumer comparison settles the boundary) takes its baseline and every candidate through the same steps an exact directed change takes, with one `run` per execution and no second execution path. A platform without `prepare` keeps the behavior described elsewhere in this document.

- **Preparation.** `prepare(candidate_dir, context)` runs nothing. `context.project_dir` is the original project, where inputs live, and `context.base_commit` is the immutable version the candidate changes: the starting commit for the baseline, so the baseline names no effect, and the measured parent for a candidate, never a raw `--from` string. The platform reads that version with Git through `candidate_dir` and names the actual domain effects in `targets`, the inputs it needs, the settings and seed policy it would use and the work it expects. It returns a problem it cannot run past as a blocker and never guesses an alternative. A platform that changes the candidate while preparing it halts the run as a platform failure.
- **Check stage.** After the framework floor passes (effective surface, then syntax), Optimus prepares the candidate and compares what it reports with the caller's grant before it reads any blocker, so a ready candidate is not thereby granted. The platform's own blockers, any input that is missing or outside the project and the adapter's `check` objections join the grant objections, and the loop sends every objection of the round together as one round of `check_retry_cap`. A candidate with any objection submits nothing. The platform's `check` still runs: preparation is its validation of the candidate, not a replacement for its rules on the diff.
- **Grant.** `grant` in the selected policy limits what a search candidate may do beyond its file scope: `targets` lists the domain targets it may affect (an empty list allows none) and `work` bounds `submissions`, `replicas` and `outputs` for one execution. A quantity is a whole number of zero or more. An omitted field imposes no limit and zero is a limit. The grant never comes from the candidate: the policy is read outside the checkout the editor changes, and the framework floor refuses an edit outside the declared surface, which excludes the policy file. A grant on a platform without `prepare` is refused with `GRANT_UNSUPPORTED` before anything runs, because nothing could hold the platform to it. A continued run reads the grant from the checkout's `clo/policy.yaml` like every other policy setting. The grant is optional and only narrows: without one, only the file floor and the platform's own blockers apply, and a grant never permits an edit the floor refuses. Preparation is compared with the grant independently of the platform's readiness, and a platform that reports more targets or work than granted submits nothing.
- **Directed edit.** A platform that also offers `apply_request(request, candidate_dir)` (`RequestEditor`; provisional like `prepare`) makes a directed change in a throwaway checkout of the chosen base. It returns `[]` to proceed, or a safe list of blockers, such as a pinned control, when an explicit constraint prevents the exact edit. Blockers skip preparation and execution and are shown to the operator. An ordinary editor failure is raised and redacted like any other platform failure.
- **Execution.** `run` receives what was approved in `config.domain` (base, verified input digests, targets, settings, seed policy, prepared facts and the planned work) and reports what it did in `RunnerOutput.execution`: outcome, actual settings and seed policy, one receipt per replica, the realized seed of each replica and location, the output slots, and the files. A seed policy entry is a literal, which the platform must realize exactly (an explicit `0` is a value, not a draw), or `"draw"`, which any integer satisfies; each replica reports each declared location once. The report is believed only where it agrees with its own receipts, its output slots, the approved settings and the planned work. A success claim a clear receipt set contradicts (a rejected receipt, an output slot with no file, other settings or a different slot count) and a failure the platform reports are known failures: the output stays, the baseline has no usable result and a candidate is repaired within `repair_attempts_cap`, never resubmitted for the operator. A missing, unknown or mixed acknowledgement, an excess or duplicate receipt, a malformed or missing report and a raised exception are not known outcomes. The run halts with infrastructure as the cause and exit 2, the leaves the execution claimed are retained, nothing is scored and nothing is resubmitted. Scoring uses the platform's own `RunnerOutput`. Whatever the outcome, Optimus writes `.clo-attempt.json` into the attempt's claimed leaf: what was approved (base, candidate identity, input digests, targets, settings, seed policy, planned work) beside the receipts, realized seeds, output slots (a gap is a slot with no file) and digested files it found. A name the platform already wrote there is left alone. An attempt that settled as succeeded or failed is retained at once, so a later interrupt, an agent stop, a failed turn or an orphan cleanup removes neither its files nor its record. It is not a measurement and consumes no experiment slot, and a continuation numbers after it.
- **Settled partial batch.** A platform whose execution holds several members (replicas, or named output slots on one replica) may report `outcome="partial"`: the batch settled, some members have an output and the rest explicitly failed. It is neither success nor a failure to retry, and a file count alone never makes it one. Optimus settles it as `partial` only when every check a success report passes holds as well, every replica has a receipt, at least one output file is verified in the leaf, and every slot without a file carries `OutputSlot.failure`, the platform's own non-blank terminal explanation. A slot never has both a file and a failure. The distinctions below stay separate in the record:
  - *Terminal slot failure.* The platform says the output will never exist. The slot is retained with its failure, whether the replica was acknowledged and failed at runtime or one accepted receipt covers a verified slot and a failed one. The platform owns whether such a result is comparable.
  - *Known rejection.* A `rejected` receipt is believed only in a `partial` report. It carries no job reference, counts against the authorized submissions beside each distinct accepted job, and needs a failed slot on its own replica and no file for it. Elsewhere a rejection beside an accepted receipt is unreliable, and a success claim that includes one is a known failure.
  - *Uncertain acceptance.* A missing, unknown, excess or duplicate receipt, a reference on a rejection, work beyond the grant, output from a rejected replica, or a distinct accepted job with no output slot on any replica it covers (an acknowledgement alone never settles a job; one job may cover several replicas and slots) settles `uncertain` as it does for a success claim: halt in a search, `recover` for a directed attempt, never resubmitted.
  - *Failed execution.* A contradiction with the approved settings, seeds or slot shape, a slot with no file and no failure (or a blank one), a partial claim with no file to compare or in which nothing failed, and a rejected replica with no failed slot settle `failed`, with the same repair or retry behavior as any known failure. A platform failure report stays `failed`.
  - *Unavailable local media.* A verified file that is later missing or changed is reported for its slot when the iteration is reopened and changes neither the settled outcome nor the slot's failure. It is not a failure at execution.

  `OutputSlot.failure` is retained in the attempt record and shown by `clo direct show`, and it is never redacted. Write a fixed one-line reason that holds no process output, credential or absolute path, as for `describe_runner_output`.

## The candidate a directed attempt ran

A directed iteration keeps the exact candidate it ran, so a client can identify the bytes without editing again or inferring them from a diff. The platform needs no hook for it. `apply_request` runs once, while the request is reviewed.

- **One edit, then the reviewed patch.** `run` and `retry` never call `apply_request` again. They apply the review's `difference.diff` to a fresh detached checkout of the selected base commit, then `prepare` sees that candidate. The edit does not start from the checked-out tip, the operator's working copy or the index. At dispatch Optimus still rechecks the expected project head and the input bytes the grant names, which are read from the original project. A patch or file name grants nothing: the rebuilt candidate must match the grant's `candidate_digest` and the reviewed `candidate_tree`. If the patch does not apply (`CANDIDATE_NOT_REBUILT`), the rebuilt tree differs from the reviewed one (`CANDIDATE_CHANGED`) or the review carries a blocker (`BLOCKED`), the command exits 1 and nothing is submitted. An unchanged run applies nothing and its tree is the base's. A review whose patch is not valid UTF-8 (for example a changed or removed Latin-1 file) exits 1 with `PATCH_NOT_UTF8` and submits nothing.
- **What is kept.** `Iteration.candidate_tree` is the Git tree id of the selected parent's tree with only the reviewed changes applied. Files the review leaves alone keep the parent's content and modes, and a reviewed change may add, remove or change a file, including its mode. Job outputs, ignored inputs, logs and unrelated edits are not in it. The tree is written once with the first claim, before dispatch, and placed under `candidate/` in the first commit of `clo/directed/<iteration>`, which keeps it reachable for every later attempt, `recover` and `retry` and for any clone that fetches that branch. No new ref, commit writer or publication is involved. `clo direct review -o json` shows the same field.
- **Opaque identity.** `grant.candidate_digest` stays opaque: the grant copies it from the review and `clo` compares it. The digest covers the base, the request, each changed file's resulting bytes and the tree. A client never recomputes, normalizes or repeats an edit to obtain it.
- **Reopen.** The shared reader `clo.core.directed.reopen(project, iteration_id)`, `clo direct show` and a replayed `run` or `retry` check that the recorded tree and its parent commit exist in the repository and that the recorded identity still matches the grant. A record that fails is refused: `CANDIDATE_TREE_UNAVAILABLE` when either object is absent and `CANDIDATE_TREE_MISMATCH` when the identity contradicts the grant. Both exit 1 with the `CLIError` shape and write nothing. The iteration branch does not carry the parent commit's history on its own, so a clone must also have fetched the parent.
- **What a clone can establish.** With that history present, Git can compare `candidate_tree` against the parent to list added, changed, removed and unchanged files without local media, and the retained files report `missing`. Missing media of an earlier attempt does not by itself bar an unrelated execution, and nothing here publishes.
- **Retry needs.** The review and grant the iteration was authorized with, and the iteration on a local branch `clo/directed/<iteration>`. Retry checks them again as for a first run: the expected project head, the candidate and the input bytes the grant names, and the approvals and limits. A moved head, changed input bytes, a changed candidate or a widened grant exits 1 with nothing submitted. Other edits in the working copy do not change the tree.

## Recovery, retry and repeat of a directed attempt

A platform that offers `run` can also offer `recover(manifest, config)` (`RecoverablePlatform`; provisional like `prepare`). Without it `clo direct recover` is refused with `RECOVERY_UNSUPPORTED`. These rules bind a directed iteration. A search halts on an unknown outcome and never recovers.

- **When it is called.** Only by an explicit `clo direct recover` for the latest attempt of an iteration that is `uncertain`, with no candidate checkout. Reading (`show`, `list`), a repeated `run` and a repeated `retry` are local inspections. They never call the platform, fetch or write a record. A settled attempt is returned as retained and `recover` is not called. `recover` never submits.
- **What it receives.** `config.attempt_id` and `config.output_dir` are the attempt's own identity and claimed leaf, and `config.domain` holds what the operator approved, read from the iteration's recorded grant and reviewed values: base, input digests, targets, settings, seed policy and limits. The iteration records that approval with its first claim, before dispatch, and an attempt's report, whatever its outcome, never replaces it. Each attempt keeps its reported settings and seed beside it. The manifest is the one committed at the selected parent. `policy_path` and `trace_dir` name the project's current files. They are not an immutable record of the approval, so an adapter never derives permission, limits or inputs from them. It relies on `config.domain` and on the job the attempt recorded.
- **Evidence journal.** The platform keeps its own journal in the attempt's leaf, tied to the actual attempt id. It writes its intent before it submits and the job reference only once the platform acknowledged the job. `recover` reads the job from that journal and never from a caller-supplied value, and verifies that the platform's record is the job acknowledged to this attempt. The platform decides the journal's name and format.
- **Cannot establish the job.** A missing, unreadable or foreign journal, a stored job that belongs to another attempt, or an unreachable platform raises `PlatformFailure`. Optimus then leaves the record as it was and the command exits 1 with `RECOVERY_REFUSED`. A journal that holds intent but no acknowledged job is reported as `uncertain` with an `unknown` receipt that carries no reference. The platform makes no lookup and invents no job reference.
- **Bytes.** Retained files are evidence. A lookup writes each file into the attempt's leaf only once and never replaces content already there, across interrupted and overlapping lookups alike. Bytes identical to what the leaf holds are reused, so a repeated or partial lookup converges. Different bytes are refused with `PlatformFailure`. A file appears whole or not at all, so a concurrent reader never sees a half-written one. The mechanism is the platform's choice, and Optimus prescribes no lock.
- **Settlement.** The report is an `ExecutionFacts` settled by the same receipt, slot, file and approved-setting checks as a run, and retained under the same operation, iteration and attempt identities with each file checked against its recorded digest. A success or `partial` claim with settings or a seed policy other than the reviewed ones is a known failure, and the report stays as that attempt's own. A conflicting job, a receipt set that omits an accepted receipt already held, or work beyond the grant keeps the attempt `uncertain`. Output outside the leaf, a success claim with an output slot that has no file, or a failure the platform reports is a known failure, kept as `failed` with its partial output. None can become `succeeded`.
- **Locality.** `recover` needs the iteration on a local branch and the attempt's leaf as a real directory under the original project. `clo` fetches nothing, and it refuses and records nothing when either is absent. It never rebuilds a leaf.
- **Retry.** `clo direct retry` accepts only the latest attempt and only a known `failed` one, never an `uncertain`, `succeeded` or `not_submitted` attempt. The caller supplies the review and grant the iteration was authorized with. Both are checked again against the project head, input bytes, candidate and limits as for a first run. A stale, widened or different grant, or a duplicate command, starts nothing. The new attempt is retained before `run` is called and takes the next attempt id and a fresh leaf. Its `run_id` and `experiment_id` are the operation and iteration identities of the failed attempt, so a platform that derives its seed from them realizes the same seed. Every earlier attempt keeps its identity, receipts and files.
- **Repeat.** A deliberate run of an unchanged version is reviewed with `prepare` on the base as it is. `apply_request` is not called. The review shows no difference and the platform's actual settings and inputs. Each authorized repeat is a new operation, iteration and attempt, so the identities and the seed derivation differ from the earlier result, which is preserved. A request that changes nothing stays blocked as `NO_CHANGE`.

## Output and evidence

The platform owns each output leaf and must create it with `claim_output_leaf(config)`. The helper creates the leaf and its missing parents and refuses a leaf that already exists with `OutputClaimError`, whatever it holds. A refused claim stops the command with the `OUTPUT_CLAIMED` error and deletes nothing: earlier attempts, siblings and unrelated media stay. A claim that succeeds also records an empty file `clo/output/<run-id>/.clo-claims/<experiment>.attempt-NNN`. That record is the only proof an attempt was the producer's own: the next execution of that baseline or experiment takes the number after the highest recorded one, and never skips a leaf that exists without a record, whatever its name or contents. An adapter that bypasses `claim_output_leaf` forfeits this.

Recorded evidence lives in the original project under `clo/output/`, outside the execution checkout, so it survives checkout removal. A recorded experiment that executed, abandoned ones included, references its final attempt as `<run>/<experiment>/<attempt>`, and earlier attempts remain beside it. Evidence is local: `clo/output/` is excluded from every record, so no media enters Git, and a clone retains the reference without the media. `evidence_ref` is an opaque one-line pointer that `clo` records and never reads behind. It reaches commits, so give it a path relative to the project root, never an absolute machine path.

A run that is restarted keeps its recorded baseline and experiments with their evidence. Unrecorded experiment output is discarded only when no halt retains it and no settled prepared-domain attempt (see Execution) owns it: the leaves an experiment's iteration claimed when it stops without a record or is interrupted, and, on restart, the claimed leaves of an interrupted experiment identified by its orphaned git-registered worktree. A directory under `clo/output/` that neither names nor is inside such an experiment, and a leaf with no claim record, is never touched. An experiment whose runner or evaluator fails, or whose surface drifts, halts with exit 2 and keeps every leaf its iteration claimed, partial files and earlier repairs included, with no measurement, abandonment, consumed iteration or branch change. The operator finds them under `clo/output/<run-id>/<experiment>/`, whatever happens to the checkout. Repeating the command with the same run id resumes the same experiment in a fresh conversation. Its first execution takes the number after the highest recorded claim, so earlier attempts keep their bytes and numbers, an occupied leaf at that number with no claim is refused with `OUTPUT_CLAIMED`, and a retry that is interrupted or orphaned leaves the retained attempts alone. The repair limit counts the resumed conversation only, the seed is unchanged, and the recorded measurement references the successful attempt. A baseline whose runner or evaluator fails, or whose surface drifts, halts with exit 2 and keeps the leaf it claimed, partial output included, with no measurement, branch or comparison recorded. An operator can repeat the same command with the same run id once the cause is fixed. Nothing retries by itself, and an outcome that is uncertain is never resubmitted for the operator: the operator decides whether the earlier execution reached the platform. The retry takes the next attempt number, so every earlier attempt keeps its bytes and location, and only the successful one is recorded as evidence. A claimed execution that produced no files keeps an empty leaf directory and its number; no output is invented. A baseline interrupted or killed after its claim is retained the same way, and the orphaned worktree it left is removed on the next start. A leftover worktree alone proves nothing: a killed process that never claimed leaves no record, so an occupied leaf at the next number is still refused with `OUTPUT_CLAIMED` and left alone. The same holds for a leaf, or a platform that skips `claim_output_leaf`, with no record: the operator moves it before the retry. An interrupted experiment restarts in a fresh conversation; nothing resumes mid-attempt. Restart recovery has one limit. If the process stops abruptly after the checkout is removed and before the commit, the attempt is unrecorded and no worktree is registered, so nothing identifies it as interrupted and it is not discarded. Its claim record remains, so the restarted experiment numbers after it and keeps that evidence.

## Measurement and failure behavior

- **Comparable output.** `has_comparable_output` is the platform's judgment, and it must be true only when `evaluate` can score the run. `False` is handled by context: standalone `clo evaluate` fails with `RUN_FAILED`, an optimization baseline aborts the run before any conversation and records nothing, and only a candidate is repairable. A candidate failure is released through `describe_runner_output`, retried within `repair_attempts_cap`, then abandoned once as `repair_burnout`. A settled `partial` batch (see Execution) reaches this hook only in the contexts that measure: standalone `clo evaluate` and a search, which may then evaluate the available subset when the platform returns `True`, and the platform's `evaluate` reports its own metrics, constraints and evidence for what exists. Optimus applies the same objective and constraint rules and invents no value for a missing required metric. A directed execution never calls `has_comparable_output` or `evaluate`, so a partial result stays unscored, is never published and is never assessed implicitly. The author of `describe_runner_output` owns what it releases: the text goes to the conversation and may reach a record, so omit credentials and raw process output the plugin should not see.
- **Usable primary.** Optimization requires a finite number for the configured primary metric, in the baseline as well. Zero is valid. `EvaluationResult` moves a reported non-number (a bool or string) or a nonfinite value out of `aggregate_metrics` into `unusable_metrics`, keeping the other metrics and constraints. A missing, malformed or nonfinite primary is a distinct abandon reason (`primary_missing`, `primary_malformed`, `primary_nonfinite`). It abandons the experiment once and keeps the prior comparison point. A baseline without a usable primary aborts the run before any conversation and records nothing. Its output is kept but its claim is forgotten, so a repeat under the same run id is refused with `OUTPUT_CLAIMED` and executes nothing: fix the plugin and use a new run id.
- **Unjudged media.** Only `judgment="unjudged"`, with its media named in `evidence_ref` and no metrics, says an output is media with no score. Standalone evaluation succeeds on it with exit zero. An empty `aggregate_metrics` without that judgment says nothing and fails standalone with `NO_MEASUREMENT`. In optimization an unjudged result has no primary and abandons.
- **Broken platform.** Raise `PlatformFailure` (`EvaluatorFailure` for the evaluator) with a fixed message that holds no process output or credential. `clo` reduces any other exception from `run`, `has_comparable_output`, `describe_runner_output` and `evaluate` to its type name, because its text may carry process output or a credential. `check`, `scaffold_check` and `prompt_fragment` are not wrapped this way, and `clo` cannot stop adapter code from relaying a raw stream itself, so keep streams out of any message you raise. Standalone it exits 1 with a typed error. In a run it halts, with infrastructure as the cause, without scoring or promoting the candidate. A nonzero evaluator exit, a timeout and a reply that is no `EvaluationResult` are this failure, not an empty result. The built-in adapter does this for its evaluator.
- **Measured tree.** Optimus snapshots the surface that enters execution and compares it with the tree at the commit boundary. A runner, evaluator or lesson that changes the surface, additions and deletions included, halts the run as an integrity failure, and the baseline is held to the same rule. Nothing is recorded for it.

## Released feedback

The conversation sees only what `core/release.py` forwards: metrics, constraint statuses, identifiers, `evidence_ref`, Check objections and the `describe_runner_output` text. `EvaluationResult.details`, raw trace content and credentials are never forwarded or committed, so keep a failure description free of both.
