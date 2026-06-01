"""Tests for the adapter registry and PlatformAdapter protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import BasePlatformAdapter
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.adapters.registry import AdapterLoadError, load_adapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest
from clo.models.policy import Policy


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_manifest(**kwargs: Any) -> Manifest:
    base = {
        "id": "test-plugin",
        "name": "Test",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [],
    }
    base.update(kwargs)
    return Manifest.model_validate(base)


def _make_policy(**kwargs: Any) -> Policy:
    base = {"objective": {"primary_metric": "accuracy"}}
    base.update(kwargs)
    return Policy.model_validate(base)


class TestLoadAdapter:
    def test_unset_platform_returns_cli_subprocess(self) -> None:
        manifest = _make_manifest()
        adapter = load_adapter(manifest)
        assert isinstance(adapter, CLISubprocessAdapter)

    def test_explicit_import_path(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.cli_subprocess:CLISubprocessAdapter")
        adapter = load_adapter(manifest)
        assert isinstance(adapter, CLISubprocessAdapter)

    def test_explicit_path_missing_colon_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.cli_subprocess.CLISubprocessAdapter")
        with pytest.raises(AdapterLoadError, match="entry point"):
            load_adapter(manifest)

    def test_explicit_path_bad_module_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.nonexistent:SomeAdapter")
        with pytest.raises(AdapterLoadError, match="Cannot import module"):
            load_adapter(manifest)

    def test_explicit_path_bad_class_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.cli_subprocess:NoSuchClass")
        with pytest.raises(AdapterLoadError, match="not found"):
            load_adapter(manifest)

    def test_entry_point_missing_raises(self) -> None:
        manifest = _make_manifest(platform="no-such-platform")
        with pytest.raises(AdapterLoadError, match="No entry point"):
            load_adapter(manifest)


class TestSchemaValidation:
    def test_platform_config_valid_no_schema(self) -> None:
        manifest = _make_manifest(platform_config={"key": "value"})
        adapter = load_adapter(manifest)
        assert isinstance(adapter, CLISubprocessAdapter)

    def test_platform_policy_valid_no_schema(self) -> None:
        manifest = _make_manifest()
        policy = _make_policy(platform_policy={"key": "value"})
        adapter = load_adapter(manifest, policy)
        assert isinstance(adapter, CLISubprocessAdapter)

    def test_schema_validation_rejects_bad_config(self) -> None:
        class StrictSchema(BaseModel):
            required_field: str

        class StrictAdapter(CLISubprocessAdapter):
            platform_config_schema = StrictSchema
            platform_policy_schema = None

        manifest = _make_manifest(platform_config={"wrong_field": 123})
        # Manually invoke the validation path
        from clo.adapters.registry import _validate_schema

        with pytest.raises(AdapterLoadError, match="Invalid manifest.platform_config"):
            _validate_schema(StrictSchema, {"wrong_field": 123}, "manifest.platform_config")

    def test_schema_validation_accepts_valid_config(self) -> None:
        class StrictSchema(BaseModel):
            required_field: str

        from clo.adapters.registry import _validate_schema

        # Should not raise
        _validate_schema(StrictSchema, {"required_field": "hello"}, "manifest.platform_config")

    def test_schema_validation_skips_when_schema_is_none(self) -> None:
        from clo.adapters.registry import _validate_schema

        # Should not raise when schema is None
        _validate_schema(None, {"anything": "goes"}, "manifest.platform_config")

    def test_schema_validation_skips_when_data_is_none(self) -> None:
        class StrictSchema(BaseModel):
            required_field: str

        from clo.adapters.registry import _validate_schema

        # Should not raise when data is None
        _validate_schema(StrictSchema, None, "manifest.platform_config")


class TestCLISubprocessAdapter:
    def test_implements_platform_adapter_protocol(self) -> None:
        adapter = CLISubprocessAdapter()
        assert isinstance(adapter, CLISubprocessAdapter)
        assert hasattr(adapter, "scaffold_check")
        assert hasattr(adapter, "proposer_precheck")
        assert not hasattr(adapter, "validate")
        assert not hasattr(adapter, "precheck_diff")
        # Single role-dispatching context_provider was split into per-role hooks (issue #19).
        assert not hasattr(adapter, "context_provider")
        assert hasattr(adapter, "context_provider_for_planner")
        assert hasattr(adapter, "context_provider_for_proposer")
        assert hasattr(adapter, "context_provider_for_success_evaluator")
        assert hasattr(adapter, "context_provider_for_failure_evaluator")
        assert hasattr(adapter, "context_provider_for_memory_summarizer")
        assert hasattr(adapter, "run")
        assert hasattr(adapter, "evaluate")
        assert adapter.platform_config_schema is None
        assert adapter.platform_policy_schema is None

    def test_validate_missing_evaluator(self, tmp_path: Path) -> None:
        manifest = _make_manifest()
        clo_dir = tmp_path / "clo"
        clo_dir.mkdir()
        (tmp_path / "plugin").mkdir()
        (tmp_path / "plugin" / "run.py").write_text("pass\n")

        adapter = CLISubprocessAdapter()
        errors = adapter.scaffold_check(tmp_path, manifest)
        assert any("not found" in e.message.lower() for e in errors)

    def test_run_and_evaluate_round_trip(self, tmp_path: Path) -> None:
        clo_dir = tmp_path / "clo"
        clo_dir.mkdir()
        (clo_dir / "manifest.json").write_text("{}")
        (tmp_path / "plugin").mkdir()
        (tmp_path / "plugin" / "run.py").write_text("pass\n")

        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (clo_dir / "evaluator.py").write_text(evaluator_src.read_text())

        policy_path = clo_dir / "policy.yaml"
        policy_path.write_text("objective:\n  primary_metric: accuracy\n")

        config = ExecutionConfig(
            policy_path=policy_path,
            trace_dir=clo_dir / "traces",
        )
        manifest = _make_manifest()
        adapter = CLISubprocessAdapter()

        runner_output = adapter.run(tmp_path, manifest, config)
        assert isinstance(runner_output, RunnerOutput)
        assert "_eval_result" in runner_output.artifacts

        result = adapter.evaluate(runner_output, tmp_path, manifest)
        assert isinstance(result, EvaluationResult)
        assert result.aggregate_metrics.get("accuracy") == 0.85

    def test_evaluate_with_empty_artifacts_returns_empty(self) -> None:
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        result = adapter.evaluate(RunnerOutput(), Path("."), manifest)
        assert result.aggregate_metrics == {}

    def test_describe_runner_output_surfaces_exit_code(self) -> None:
        """CLI-subprocess shape: failure-evaluator prompt sees the exit code."""
        adapter = CLISubprocessAdapter()
        rendered = adapter.describe_runner_output(
            RunnerOutput(exit_code=137, stdout="boot", stderr="OOM")
        )
        assert "exit_code: 137" in rendered
        assert "boot" in rendered
        assert "OOM" in rendered


class TestBasePlatformAdapter:
    """The shared advisory-hook defaults + abstract execution contract.

    Tested via a minimal subclass that only overrides the four
    @abstractmethod methods — every advisory hook should fall through to the
    base class's no-op default.
    """

    def _make_minimal(self) -> type[BasePlatformAdapter]:
        class _MinimalAdapter(BasePlatformAdapter):
            def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
                return []

            def run(
                self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
            ) -> RunnerOutput:
                return RunnerOutput()

            def has_comparable_output(self, output: RunnerOutput) -> bool:
                return True

            def evaluate(
                self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
            ) -> EvaluationResult:
                return EvaluationResult(aggregate_metrics={})

        return _MinimalAdapter

    def test_cannot_instantiate_without_overriding_abstract_methods(self) -> None:
        with pytest.raises(TypeError, match="abstract"):
            BasePlatformAdapter()  # type: ignore[abstract]

    def test_partial_override_still_abstract(self) -> None:
        class _PartialAdapter(BasePlatformAdapter):
            def run(
                self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
            ) -> RunnerOutput:
                return RunnerOutput()

            # missing scaffold_check / has_comparable_output / evaluate

        with pytest.raises(TypeError, match="abstract"):
            _PartialAdapter()  # type: ignore[abstract]

    def test_minimal_subclass_picks_up_advisory_defaults(self) -> None:
        adapter = self._make_minimal()()
        assert adapter.prompt_fragment("patch_proposer") == ""
        assert adapter.proposer_precheck("", None) == []  # type: ignore[arg-type]
        assert adapter.proposer_check("", None, None, 0) is None  # type: ignore[arg-type]
        assert adapter.context_provider_for_planner(None, None) is None  # type: ignore[arg-type]
        assert adapter.context_provider_for_proposer(None, None) is None  # type: ignore[arg-type]
        assert (
            adapter.context_provider_for_success_evaluator(None, None) is None  # type: ignore[arg-type]
        )
        assert (
            adapter.context_provider_for_failure_evaluator(None, None) is None  # type: ignore[arg-type]
        )
        assert (
            adapter.context_provider_for_memory_summarizer(None, None) is None  # type: ignore[arg-type]
        )

    def test_post_process_default_is_identity(self) -> None:
        adapter = self._make_minimal()()
        sentinel = RunnerOutput()
        assert adapter.post_process("patch_proposer", None, sentinel) is sentinel  # type: ignore[arg-type]

    def test_cli_subprocess_adapter_is_a_base_platform_adapter(self) -> None:
        assert isinstance(CLISubprocessAdapter(), BasePlatformAdapter)

    def test_describe_runner_output_default_avoids_exit_code(self) -> None:
        """The base default renders only platform-agnostic fields.

        ``exit_code`` is a CLI-subprocess concept; the base must not surface
        it. Adapters whose ``RunnerOutput`` carries no meaningful exit code
        (e.g. comfy-opt) get a default that doesn't lie about it.
        """
        adapter = self._make_minimal()()
        output = RunnerOutput(
            exit_code=42,  # set, but the default render should not mention it
            stdout="hello",
            stderr=None,
            artifacts={"trace_path": "/tmp/x", "comfy_error": "..."},
        )
        rendered = adapter.describe_runner_output(output)
        assert "exit_code" not in rendered
        assert "42" not in rendered
        assert "hello" in rendered
        assert "(not captured)" in rendered  # stderr=None
        assert "comfy_error" in rendered and "trace_path" in rendered

    def test_describe_runner_output_default_renders_empty_stream(self) -> None:
        """``""`` (captured but empty) reads differently from ``None``."""
        adapter = self._make_minimal()()
        rendered = adapter.describe_runner_output(RunnerOutput(stdout="", stderr="", artifacts={}))
        assert "(empty)" in rendered
        assert "(none)" in rendered  # artifacts


class TestManifestPolicyNewFields:
    def test_manifest_platform_optional(self) -> None:
        manifest = _make_manifest()
        assert manifest.platform is None

    def test_manifest_platform_config_optional(self) -> None:
        manifest = _make_manifest()
        assert manifest.platform_config is None

    def test_manifest_runtime_optional(self) -> None:
        m = Manifest.model_validate({"id": "x", "name": "x", "platform": "pkg:Cls", "surface": []})
        assert m.runtime is None

    def test_policy_platform_policy_optional(self) -> None:
        policy = _make_policy()
        assert policy.platform_policy is None

    def test_policy_platform_policy_roundtrip(self) -> None:
        policy = _make_policy(platform_policy={"model": "gpt-4o", "temperature": 0.3})
        assert policy.platform_policy == {"model": "gpt-4o", "temperature": 0.3}
