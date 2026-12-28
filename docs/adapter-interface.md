# Adapter interface

**Current implementation.** This document describes the adapter API the code supports today. No command runs an adapter's `run`, `evaluate` or `check` yet: only `clo scaffold-check` loads an adapter, and optimization returns with the next feature. The intended contract is [plugin-contract.md](plugin-contract.md), which replaces this API without a compatibility obligation. This document retires when the implementation catches up.

It owns what an external platform adapter must do and what `clo` does with the result today. The typed owners hold names and signatures: `PlatformAdapter` in `src/clo/adapters/base.py`, `BasePlatformAdapter` and its helpers in `src/clo/adapters/base_adapter.py`, and `ExecutionConfig`, `RunnerOutput` and `EvaluationResult` in `src/clo/models/evaluation.py`. An adapter is trusted local code that runs in the optimizer's process.

## Discovery and configuration

`registry.load_adapter(manifest, policy)` is the only way to obtain an adapter. `manifest.platform` selects it: a `pkg.mod:Class` string is an explicit import, a bare name is an entry point in the `clo.platforms` group, and unset is the built-in `CLISubprocessAdapter`. The class is constructed with no arguments. Its optional `platform_config_schema` and `platform_policy_schema` validate `manifest.platform_config` and `policy.platform_policy` at load time, before any model call or execution. Platform settings live only in those two sections.

`clo scaffold-check` loads the adapter this way and validates the manifest's declarations first (see [Environment](#environment)). The other hooks describe the API the removed commands used and that the next feature replaces.

## Hooks

Subclass `BasePlatformAdapter`. It leaves `scaffold_check`, `run`, `has_comparable_output` and `evaluate` abstract and defaults the rest.

- `prompt_fragment()` returns platform guidance for the conversation's opening turn. It is plain domain guidance with no role or persona framing. An empty string is valid.
- `check(diff, context)` runs after the framework floor (effective surface, then syntax) passes, on the unified diff of the candidate against the artifact it edits, additions and deletions included, Return objections for platform rules the floor cannot know. An empty list passes. Every objection of a round is sent together, and each round counts once against `check_retry_cap`. An unchanged candidate is handled outside `check`, so `check` never sees an empty diff.
- `scaffold_check(plugin_dir, manifest)` inspects the authored layout. A platform that probes reads its own environment.
- `run(plugin_dir, manifest, config)` executes the plugin in `plugin_dir`, which is the directory the execution runs in. It claims `config.output_dir` and captures `stdout` and `stderr` (`""` for none, `None` when the platform cannot expose them).
- `has_comparable_output(output)` decides whether `evaluate` can score the run. `False` starts a repair turn with `describe_runner_output(output)` as the failure description.
- `evaluate(output, plugin_dir, manifest, config)` scores the run. `config` is the context of the execution that produced `output`.

A complete synthetic adapter, loaded as `"platform": "render_platform:RenderAdapter"`. Each execution writes one small text file standing in for media, so the example runs offline:

```python
import hashlib
import tempfile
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

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return []  # probe os.environ["RENDER_URL"] when it is present

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        leaf = claim_output_leaf(config)
        if leaf is None:  # no claimed leaf: choose a fresh directory under the project root
            renders = plugin_dir / "renders"
            renders.mkdir(exist_ok=True)
            leaf = Path(tempfile.mkdtemp(prefix="render-", dir=renders))
        run_id = config.run_id or "adhoc"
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
        return EvaluationResult(aggregate_metrics={"quality": 0.0}, evidence_ref=evidence)
```

Its manifest declares `"secrets": {"required": ["RENDER_URL", "ANALYST_KEY"]}`; `clo` checks both names present before the run, so `evaluate` does not test for them. The example makes no claim about file names: the platform picks its own, and `clo` only records the `evidence_ref` it is given.

## Environment

`manifest.secrets` (`SecretsConfig`) declares one `required` list of environment variable names, never values. Each name must be a valid environment variable name, and the manifest is refused otherwise. The names are prerequisites: the list is checked once, when an operation that executes the plugin starts, and an unset or empty name refuses that operation before any expensive work. `"0"` is a value. `clo scaffold-check` checks only that the declarations are valid, not that the names are set, so inspecting a project's layout needs no execution credentials. A platform whose own `scaffold_check` probes live reports its own failure. A plugin may declare any name, including the optimizer's credential name.

Every recipient (runner, evaluator and scaffold check) reads the same process environment. An adapter reads the variables it needs from `os.environ`; there are no per-recipient copies. A child process of `CLISubprocessAdapter` inherits the operator's environment unchanged, so a variable the manifest does not declare is available to it. An adapter that launches its own children decides what they inherit.

## Execution context

`ExecutionConfig` is the context of one actual execution, handed to `run` and `evaluate`. Its fields and their intended meaning are documented on the type. Identity (`run_id`, `experiment_id`, `attempt_id`) is `None` when an execution is not part of an experiment, and an adapter that wants a stable seed then chooses its own. A platform that needs a reproducible seed inside an experiment derives it from `run_id` and `experiment_id`, never from `attempt_id` or the output leaf. Optimus supplies no seed itself. Every execution chooses a fresh output location, because a fixed file name would overwrite the evidence of an earlier run.

## Output and evidence

The platform owns each output leaf and must create it with `claim_output_leaf(config)`. The helper creates the leaf and its missing parents and refuses a leaf that already exists with `OutputClaimError`, whatever it holds. A refused claim stops the operation with the `OUTPUT_CLAIMED` error and deletes nothing. An adapter that bypasses the helper must still never write into an existing leaf.

`evidence_ref` is an opaque one-line pointer that `clo` records and never reads behind. It may reach records, so give it a path relative to the project root, never an absolute machine path.

## Measurement and failure behavior

- **Comparable output.** `has_comparable_output` is the platform's judgment, and it must be true only when `evaluate` can score the run. `describe_runner_output` describes a failure for a reader who may keep it, so omit credentials and raw process output the plugin should not see.
- **Usable primary.** A usable primary is a finite number for the configured primary metric. Zero is valid. `EvaluationResult` moves a reported non-number (a bool or string) or a nonfinite value out of `aggregate_metrics` into `unusable_metrics`, keeping the other metrics and constraints.
- **Unjudged media.** Only `judgment="unjudged"`, with its media named in `evidence_ref` and no metrics, says an output is media with no score. An empty `aggregate_metrics` without that judgment says nothing.
- **Evaluator feedback.** `EvaluationResult.feedback` is optional text that tells why the result scored as it did. Keep credentials and raw process output out of it. `details` is not shown to a model or recorded.
- **Broken platform.** Raise `PlatformFailure` (`EvaluatorFailure` for the evaluator) with a message that names the cause. Any other exception from `run`, `has_comparable_output`, `describe_runner_output` and `evaluate` is reported as `the <runner or evaluator> raised <Type>: <message>`, cut to 500 characters. Only the optimizer credential, where `clo` knows it, is masked, so keep raw process streams and any other value you hold secret out of the message. `check`, `scaffold_check` and `prompt_fragment` are not wrapped this way. A nonzero evaluator exit, a timeout and a reply that is no `EvaluationResult` are this failure, not an empty result. The built-in adapter does this for its evaluator.
