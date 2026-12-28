# Adapter interface

**Current implementation.** This document describes the adapter API the code supports today. The intended contract is [plugin-contract.md](plugin-contract.md), which replaces this API without a compatibility obligation. This document retires when the implementation catches up.

It owns what an external platform adapter must do and what `clo` does with the result today. The typed owners hold names and signatures: `PlatformAdapter` in `src/clo/adapters/base.py`, `BasePlatformAdapter` and its helpers in `src/clo/adapters/base_adapter.py`, and `ExecutionConfig`, `RunnerOutput` and `EvaluationResult` in `src/clo/models/evaluation.py`. An adapter is trusted local code that runs in the optimizer's process.

## Discovery and configuration

`registry.load_adapter(manifest, policy)` is the only way to obtain an adapter. `manifest.platform` selects it: a `pkg.mod:Class` string is an explicit import, a bare name is an entry point in the `clo.platforms` group, and unset is the built-in `CLISubprocessAdapter`. The class is constructed with no arguments. Its optional `platform_config_schema` and `platform_policy_schema` validate `manifest.platform_config` and `policy.platform_policy` at load time, before any model call or execution. Platform settings live only in those two sections.

`clo scaffold-check`, `clo evaluate` and `clo optimize` all load the adapter this way and validate the manifest's declarations first (see [Environment](#environment)).

## Hooks

Subclass `BasePlatformAdapter`. It leaves `scaffold_check`, `run`, `has_comparable_output` and `evaluate` abstract and defaults the rest.

- `prompt_fragment()` returns platform guidance for the conversation's opening turn. It is plain domain guidance with no role or persona framing. An empty string is valid.
- `check(diff, context)` runs after the framework floor (effective surface, then syntax) passes, on the unified diff of the candidate against the branch tip, additions and deletions included, minus any files supplied with the command. Return objections for platform rules the floor cannot know. An empty list passes. The loop sends every objection of a round together, and each round counts once against `check_retry_cap`. The loop handles an unchanged candidate itself, so `check` never sees an empty diff.
- `scaffold_check(plugin_dir, manifest, env)` inspects the authored layout. `env` holds only the names under `secrets.scaffold` that are set. An unset name is absent, and absence is not a failure.
- `run(plugin_dir, manifest, config)` executes the plugin in `plugin_dir`, which is the execution checkout, not the original project. It claims `config.output_dir` and captures `stdout` and `stderr` (`""` for none, `None` when the platform cannot expose them).
- `has_comparable_output(output)` decides whether `evaluate` can score the run. `False` starts a repair turn with `describe_runner_output(output)` as the failure description.
- `evaluate(output, plugin_dir, manifest, config)` scores the run. `config` is the context of the execution that produced `output`.
- `bootstrap(project_name)` is optional, offered by implementing it (the `BootstrapPlatform` protocol). `clo start` calls it on an empty project and commits the returned `Manifest`, so return it in memory and write nothing: no file and no platform state. The manifest must declare this platform in `platform`, validate, and pass the declaration checks. An adapter without the hook is valid and `clo start` on its platform is refused. A raise is reported as `BOOTSTRAP_FAILED` without its text.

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

| Field | Optimization | Standalone `clo evaluate` |
| --- | --- | --- |
| `run_id`, `experiment_id`, `attempt_id` | Set. `run_id` is a timestamp id of the invocation, and attempts are numbered from `attempt-001` within each experiment. The adapter is never called with `experiment_id="baseline"`. | `None` |
| `project_dir` | The original project root | The project root |
| `policy_path` | A copy of the run's policy: the branch tip's `clo/policy.yaml`, or the one supplied with `--file` | The plugin's `clo/policy.yaml` |
| `experiment_dir` | `<project>/clo/output/<run>/<experiment>/`, unique to the invocation | `None` |
| `output_dir` | The fresh leaf `<experiment_dir>/<attempt_id>` | `None`; the runner chooses where its media goes |
| `trace_dir` | Worktree-scoped and removed with the checkout | `clo/traces/` of the plugin |
| `env` | The recipient's declared values | The recipient's declared values, with the declared run ID for the runner |

`run_id` and `experiment_id` stay the same across every repair of an experiment. Each actual execution gets its own `attempt_id`, so a repair never overwrites an earlier attempt. A candidate that fails Check consumes no execution and no attempt. A platform that needs a reproducible seed derives it from `run_id` and `experiment_id`, never from `attempt_id` or the leaf, so a repaired candidate differs from its failed predecessor only by the change. Optimus supplies no seed itself. Only optimization uses a linked checkout: there `plugin_dir` is the checkout being measured and `project_dir` the original project. Standalone, `plugin_dir` and `project_dir` are both the project root. Standalone has no run, experiment or attempt, so an adapter that wants a stable seed there takes the operator's declared run ID from `config.env`; the example above does. Each standalone execution still chooses a fresh location, because a fixed file name would overwrite the evidence of the previous run.

## Output and evidence

The platform owns each output leaf and must create it with `claim_output_leaf(config)`. The helper creates the leaf and its missing parents and refuses a leaf that already exists with `OutputClaimError`, whatever it holds. A refused claim stops the command with the `OUTPUT_CLAIMED` error and deletes nothing: earlier attempts, siblings and unrelated media stay. An adapter that bypasses the helper must still never write into an existing leaf.

Output is unique to the invocation: `clo/output/<run>/<experiment>/<attempt>` in the original project, outside the execution checkout. It is kept only when the try commits. A try that ends with no commit (an interrupt, a halt, a failed change) has its experiment directory deleted, and a killed run's directory is deleted at the next start. A directory under `clo/output/` that no orphaned worktree names is never touched. A commit that executed, abandoned ones included, references its final attempt as `<run>/<experiment>/<attempt>` in `CLO-Output-Dir`, and earlier attempts of the same try remain beside it. Output that exists is committed even when scoring fails afterwards.

Evidence is local: `clo/output/` is excluded from every record, so no media enters Git, and a clone retains the reference without the media. `evidence_ref` is an opaque one-line pointer that `clo` records and never reads behind. It reaches commits, so give it a path relative to the project root, never an absolute machine path.

## Measurement and failure behavior

- **Comparable output.** `has_comparable_output` is the platform's judgment, and it must be true only when `evaluate` can score the run. `False` is handled by context: standalone `clo evaluate` fails with `RUN_FAILED`, and in optimization the candidate is repairable. A candidate failure is described by `describe_runner_output`, retried within `repair_attempts_cap`, then abandoned once as `repair_burnout`. The author of `describe_runner_output` owns what it says: the text goes to the conversation and may reach a record, so omit credentials and raw process output the plugin should not see.
- **Usable primary.** Optimization needs a finite number for the configured primary metric to score a try. Zero is valid. `EvaluationResult` moves a reported non-number (a bool or string) or a nonfinite value out of `aggregate_metrics` into `unusable_metrics`, keeping the other metrics and constraints. A try with a missing, malformed or nonfinite primary is committed as `unscored`: its edit, `CLO-Output-Dir` and any evidence are kept, and it is never eligible, so it never wins "best". It counts as an iteration and as a stall. A result with no usable primary is a commit, not an abandon.
- **Unjudged media.** Only `judgment="unjudged"`, with its media named in `evidence_ref` and no metrics, says an output is media with no score. Standalone evaluation succeeds on it with exit zero. An empty `aggregate_metrics` without that judgment says nothing and fails standalone with `NO_MEASUREMENT`. In optimization an unjudged result commits as `unscored`.
- **Evaluator feedback.** `EvaluationResult.feedback` is optional text that tells the conversation why the result scored as it did. The conversation sees it bounded to 4000 characters, and the try's commit holds it whole. Keep credentials and raw process output out of it. `details` stays out of prompts and commits.
- **Broken platform.** Raise `PlatformFailure` (`EvaluatorFailure` for the evaluator) with a message that names the cause. `clo` reports any other exception from `run`, `has_comparable_output`, `describe_runner_output` and `evaluate` as `the <runner or evaluator> raised <Type>: <message>`. A message passes through cut to 500 characters, with the optimizer credential, where `clo` knows it, replaced by `***` before the cut; nothing else is masked, so keep raw process streams and any other value you hold secret out of it. `check`, `scaffold_check` and `prompt_fragment` are not wrapped this way. Standalone it exits 1 with a typed error. A runner failure in optimization halts the run (exit 2) with no commit. An evaluator failure after the runner produced output commits the try as `unscored`, because the output exists: an experiment then halts with infrastructure as the cause, and a change exits 0 and reports the scoring error in its JSON. A nonzero evaluator exit, a timeout and a reply that is no `EvaluationResult` are this failure, not an empty result. The built-in adapter does this for its evaluator.

## What the conversation sees

The turn functions in `core/turns.py` render metrics, constraint statuses, `evidence_ref`, Check objections, the evaluator's `feedback` and the `describe_runner_output` text. `EvaluationResult.details` reaches no turn. The commit record holds the feedback and the cause of an abandoned try, so keep credentials and raw process output out of the feedback and failure descriptions.
