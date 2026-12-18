"""Sentinel adapter used by registry-routing CLI tests.

Loaded via ``manifest.platform: tests.fixtures.routing_adapter:RoutingAdapter``
through the registry. Its ``scaffold_check`` and ``evaluate`` return
distinguishable sentinel values so a CLI command that bypasses
:func:`load_adapter` would visibly fail the test.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from clo.adapters.base_adapter import BasePlatformAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class RoutingAdapter(BasePlatformAdapter):
    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return [ValidationError(code="ROUTED", message="ROUTED-VIA-REGISTRY")]

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput(exit_code=0, stdout="", stderr="", artifacts={})

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        return EvaluationResult(aggregate_metrics={"routed_via_registry": 1.0})
