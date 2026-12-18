"""The adapter contract the conversation loop reads: ``check`` and ``prompt_fragment``."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import BasePlatformAdapter
from clo.models import CheckContext, Manifest, Policy
from clo.models.conversation import ProposerCheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError


class _ContractOnly:
    platform_config_schema = None
    platform_policy_schema = None

    def prompt_fragment(self) -> str:
        return "guidance"

    def check(self, diff: str, context: CheckContext) -> list[ProposerCheckObjection]:
        return [ProposerCheckObjection(severity="high", message=f"{context.attempt}:{diff}")]

    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return []

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return ""

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        return EvaluationResult(aggregate_metrics={})


class _MinimalBase(BasePlatformAdapter):
    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return []

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        return EvaluationResult(aggregate_metrics={})


def _context(sample_manifest_data: dict, tmp_path: Path) -> CheckContext:
    return CheckContext(
        worktree_path=tmp_path,
        manifest=Manifest(**sample_manifest_data),
        policy=Policy(objective={"primary_metric": "f1"}),
        run_id="r",
        experiment_id="e",
        attempt=3,
    )


def test_contract_only_adapter_satisfies_the_protocol(sample_manifest_data, tmp_path):
    adapter: PlatformAdapter = _ContractOnly()  # type: ignore[assignment]
    assert adapter.prompt_fragment() == "guidance"
    [objection] = adapter.check("diff", _context(sample_manifest_data, tmp_path))
    assert objection.message == "3:diff"


def test_base_adapter_defaults(sample_manifest_data, tmp_path):
    adapter = _MinimalBase()
    assert adapter.check("diff", _context(sample_manifest_data, tmp_path)) == []
    assert adapter.prompt_fragment() == ""
