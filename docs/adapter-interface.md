# Adapter interface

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

A complete adapter, loaded as `"platform": "render_platform:RenderAdapter"`:

```python
import hashlib
from collections.abc import Mapping
from pathlib import Path

from clo.adapters import BasePlatformAdapter
from clo.adapters.base import CheckContext, CheckObjection
from clo.adapters.base_adapter import claim_output_leaf
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class RenderAdapter(BasePlatformAdapter):
    def prompt_fragment(self) -> str:
        return "Each execution renders one PNG. Keep sampler steps between 1 and 50."

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        if "steps: 0" in diff:
            return [CheckObjection(severity="high", message="steps must be at least 1")]
        return []

    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return []  # probe env["RENDER_URL"] when it is present

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        leaf = claim_output_leaf(config) or plugin_dir / "renders"  # None standalone
        leaf.mkdir(exist_ok=True)
        basis = f"{config.run_id}/{config.experiment_id}"  # stable across attempts
        seed = int.from_bytes(hashlib.sha256(basis.encode()).digest()[:4])
        (leaf / "image.png").write_bytes(seed.to_bytes(4))
        return RunnerOutput(stdout="", stderr="", artifacts={"image": str(leaf / "image.png")})

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return "image" in output.artifacts

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        if "ANALYST_KEY" not in config.env:
            return EvaluationResult(
                aggregate_metrics={}, judgment="unjudged", evidence_ref=output.artifacts["image"]
            )
        return EvaluationResult(
            aggregate_metrics={"quality": 0.0}, evidence_ref=output.artifacts["image"]
        )
```

Its manifest declares `"secrets": {"optional": ["RENDER_URL"], "scaffold": ["RENDER_URL"], "standalone_run_id": "RENDER_RUN_ID", "evaluator": {"optional": ["ANALYST_KEY"]}}`.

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
| `run_id`, `experiment_id`, `attempt_id` | Set. The baseline is `experiment_id="baseline"`, `attempt-001`. | `None` |
| `project_dir` | The original project root | The project root |
| `policy_path` | The run's selected working policy (the `--policy` file when given) | The plugin's `clo/policy.yaml` |
| `experiment_dir` | `<project>/clo/output/<run>/<experiment>/` | `None` |
| `output_dir` | The fresh leaf `<experiment_dir>/<attempt_id>` | `None`; the runner chooses where its media goes |
| `trace_dir` | Worktree-scoped and removed with the checkout | `clo/traces/` of the plugin |
| `env` | The recipient's declared values | The recipient's declared values, with the declared run ID for the runner |

`run_id` and `experiment_id` stay the same across every repair of an experiment. Each actual execution gets its own `attempt_id`, so a repair never overwrites an earlier attempt. A candidate that fails Check consumes no execution and no attempt. A platform that needs a reproducible seed derives it from `run_id` and `experiment_id`, never from `attempt_id` or the leaf, so a repaired candidate differs from its failed predecessor only by the change. Optimus supplies no seed itself. The runner of an optimization run reads the original project through `project_dir`, and the checkout it measures is `plugin_dir`.

## Output and evidence

The platform owns each output leaf and must create it with `claim_output_leaf(config)`. The helper creates the leaf and its missing parents and refuses a leaf that already exists with `OutputClaimError`, whatever it holds. A refused claim stops the command with the `OUTPUT_CLAIMED` error and deletes nothing: earlier attempts, siblings and unrelated media stay.

Recorded evidence lives in the original project under `clo/output/`, outside the execution checkout, so it survives checkout removal. A recorded experiment that executed, abandoned ones included, references its final attempt as `<run>/<experiment>/<attempt>`, and earlier attempts remain beside it. Evidence is local: `clo/output/` is excluded from every record, so no media enters Git, and a clone retains the reference without the media. `evidence_ref` is an opaque one-line pointer that `clo` records and never reads behind.

A run that is restarted keeps its recorded baseline and experiments with their evidence. Only unrecorded output is discarded: the leaves an iteration claimed when it stops without a record, is interrupted or halts, and, on restart, the experiment directory of an interrupted experiment identified by its orphaned git-registered worktree. A directory under `clo/output/` that neither names nor is inside such an experiment is never touched. An interrupted experiment restarts in a fresh conversation with a fresh `attempt-001`; nothing resumes mid-attempt.

## Measurement and failure behavior

- **Comparable output.** `has_comparable_output` is the platform's judgment. A repairable failure is released through `describe_runner_output`, retried within `repair_attempts_cap`, then abandoned once as `repair_burnout`.
- **Usable primary.** Optimization requires a finite number for the configured primary metric, in the baseline as well. Zero is valid. `EvaluationResult` moves a reported non-number (a bool or string) or a nonfinite value out of `aggregate_metrics` into `unusable_metrics`, keeping the other metrics and constraints. A missing, malformed or nonfinite primary is a distinct abandon reason (`primary_missing`, `primary_malformed`, `primary_nonfinite`). It abandons the experiment once and keeps the prior comparison point. A baseline without a usable primary aborts the run before any conversation and records nothing.
- **Unjudged media.** Only `judgment="unjudged"`, with its media named in `evidence_ref` and no metrics, says an output is media with no score. Standalone evaluation succeeds on it with exit zero. An empty `aggregate_metrics` without that judgment says nothing and fails standalone with `NO_MEASUREMENT`. In optimization an unjudged result has no primary and abandons.
- **Broken platform.** Raise `PlatformFailure` (`EvaluatorFailure` for the evaluator) with a fixed message that holds no process output or credential. Any other exception from an adapter call is reduced to its type name. Standalone it exits 1 with a typed error. In a run it halts, with infrastructure as the cause, without scoring or promoting the candidate. A nonzero evaluator exit, a timeout and a reply that is no `EvaluationResult` are this failure, not an empty result. The built-in adapter does this for its evaluator.
- **Measured tree.** Optimus snapshots the surface that enters execution and compares it with the tree at the commit boundary. A runner, evaluator or lesson that changes the surface, additions and deletions included, halts the run as an integrity failure, and the baseline is held to the same rule. Nothing is recorded for it.

## Released feedback

The conversation sees only what `core/release.py` forwards: metrics, constraint statuses, identifiers, `evidence_ref`, Check objections and the `describe_runner_output` text. `EvaluationResult.details`, raw trace content and credentials are never forwarded or committed, so keep a failure description free of both.
