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
        # In the generic adapter, run() calls the combined run_and_evaluate and stores
        # the raw result for evaluate() to consume. The EvaluationResult is cached on
        # the RunnerOutput via artifacts so evaluate() can reconstruct it without a
        # second subprocess call.

        result = self._cli.run_and_evaluate(plugin_dir, manifest, config)
        return RunnerOutput(
            exit_code=0,
            artifacts={"_eval_result": result.model_dump_json()},
        )

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,  # noqa: ARG002
        manifest: Manifest,  # noqa: ARG002
    ) -> EvaluationResult:

        raw = output.artifacts.get("_eval_result")
        if raw:
            return EvaluationResult.model_validate_json(raw)
        return EvaluationResult(aggregate_metrics={})
