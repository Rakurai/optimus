from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from clo.adapters.cli_process import CLIProcessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class GenericPlatformAdapter:
    """Default adapter that wraps CLIProcessAdapter behavior for existing plugins."""

    platform_config_schema: type[BaseModel] | None = None
    platform_policy_schema: type[BaseModel] | None = None

    def __init__(self) -> None:
        self._cli = CLIProcessAdapter()

    def validate(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return self._cli.validate(plugin_dir, manifest)

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        runner_path = plugin_dir / "clo" / "runner.py"
        if runner_path.exists():
            return self._cli.run(plugin_dir, manifest, config)

        # Legacy: plugin has only evaluator.py — run combined and stash result for evaluate()
        result = self._cli.run_and_evaluate(plugin_dir, manifest, config)
        return RunnerOutput(
            exit_code=0,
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
