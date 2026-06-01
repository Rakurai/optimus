"""Built-in concrete adapter for the two-script CLI-subprocess plugin contract.

:class:`CLISubprocessAdapter` runs plugins shaped like the layout
``clo scaffold`` generates: a ``clo/runner.py`` that emits a
:class:`~clo.models.evaluation.RunnerOutput` envelope and a ``clo/evaluator.py``
that scores it. Both are invoked as subprocesses; the subprocess plumbing
itself lives in :class:`~clo.adapters.cli_process.CLIProcessAdapter`.

The registry resolves to this adapter when ``manifest.platform`` is unset.
"""

from __future__ import annotations

from pathlib import Path

from clo.adapters.base_adapter import BasePlatformAdapter, format_runner_stream
from clo.adapters.cli_process import CLIProcessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class CLISubprocessAdapter(BasePlatformAdapter):
    """Two-script plugin contract: ``clo/runner.py`` + ``clo/evaluator.py``."""

    def __init__(self) -> None:
        self._cli = CLIProcessAdapter()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        # CLI-subprocess shape: process exit code is the comparability signal.
        return output.exit_code == 0

    def describe_runner_output(self, output: RunnerOutput) -> str:
        # CLI-subprocess shape: surface the exit code alongside the streams.
        return (
            f"  exit_code: {output.exit_code}\n"
            f"  stdout: {format_runner_stream(output.stdout)}\n"
            f"  stderr: {format_runner_stream(output.stderr)}"
        )

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return self._cli.scaffold_check(plugin_dir, manifest)

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        runner_path = plugin_dir / "clo" / "runner.py"
        if runner_path.exists():
            return self._cli.run(plugin_dir, manifest, config)

        # Legacy: plugin has only evaluator.py — run combined and stash result for evaluate()
        result = self._cli.run_and_evaluate(plugin_dir, manifest, config)
        return RunnerOutput(
            exit_code=0,
            stdout="",
            stderr="",
            artifacts={"_eval_result": result.model_dump_json()},
        )

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
    ) -> EvaluationResult:
        # New two-script path: delegate to cli.evaluate which passes runner output as stdin
        evaluator_path = plugin_dir / "clo" / "evaluator.py"
        runner_path = plugin_dir / "clo" / "runner.py"
        if runner_path.exists() and evaluator_path.exists():
            return self._cli.evaluate(output, plugin_dir, manifest)

        # Legacy path: evaluator result was stashed in artifacts by run()
        raw = output.artifacts.get("_eval_result")
        if raw:
            return EvaluationResult.model_validate_json(raw)
        return EvaluationResult(aggregate_metrics={})
