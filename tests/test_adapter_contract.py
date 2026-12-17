"""The adapter contract the conversation loop reads: ``check`` and ``prompt_fragment``."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import BasePlatformAdapter
from clo.models import CheckContext, Manifest, Policy
from clo.models.abandon_envelope import ProposerCheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError


class _ContractOnly:
    platform_config_schema = None
    platform_policy_schema = None

    def prompt_fragment(self) -> str:
        return "guidance"

    def check(self, diff: str, context: CheckContext) -> list[ProposerCheckObjection]:
        return [ProposerCheckObjection(severity="high", message=f"{context.attempt}:{diff}")]

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return []

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return ""

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult:
        return EvaluationResult(aggregate_metrics={})


class _MinimalBase(BasePlatformAdapter):
    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return []

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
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
    with pytest.raises(TypeError):
        adapter.prompt_fragment("patch_proposer")  # type: ignore[call-arg]


PUBLISHED_METHODS = {
    "scaffold_check",
    "run",
    "has_comparable_output",
    "describe_runner_output",
    "evaluate",
    "check",
    "prompt_fragment",
}
REMOVED_MEMBERS = {
    "context_provider",
    "proposer_precheck",
    "proposer_check",
    "role_runner",
    "post_process",
}


def _protocol_members(protocol: type) -> set[str]:
    members = {name for name in vars(protocol) if not name.startswith("_")}
    members.update(name for name in getattr(protocol, "__annotations__", {}))
    return members


def test_the_protocol_publishes_exactly_the_contract() -> None:
    members = _protocol_members(PlatformAdapter)
    assert members == PUBLISHED_METHODS | {"platform_config_schema", "platform_policy_schema"}


def test_the_base_adapter_offers_defaults_for_the_contract_and_nothing_removed() -> None:
    members = {name for name in dir(BasePlatformAdapter) if not name.startswith("_")}
    assert PUBLISHED_METHODS <= members
    assert members & REMOVED_MEMBERS == set()
    assert not hasattr(_MinimalBase(), "_runner_cache")


def test_the_cli_subprocess_adapter_carries_none_of_the_removed_members() -> None:
    from clo.adapters.cli_subprocess import CLISubprocessAdapter

    members = {name for name in dir(CLISubprocessAdapter) if not name.startswith("_")}
    assert members & REMOVED_MEMBERS == set()


def test_the_registry_resolves_an_adapter_without_the_removed_members(tmp_path: Path) -> None:
    from clo.adapters.registry import load_adapter

    manifest = Manifest(
        id="p",
        name="p",
        runtime={"type": "cli", "entrypoint": "python run.py"},
        contracts={"input_schema": "i.json", "output_schema": "o.json"},
        evaluation={"evaluator": "clo/evaluator.py"},
        surface=[{"id": "s", "kind": "prompt", "path": "p.md", "description": "d"}],
    )
    adapter = load_adapter(manifest, Policy(objective={"primary_metric": "f1"}))
    assert not any(hasattr(adapter, name) for name in REMOVED_MEMBERS)
