"""Tests for the adapter registry and PlatformAdapter protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from clo.adapters.base import PlatformAdapter
from clo.adapters.generic import GenericPlatformAdapter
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
    def test_unset_platform_returns_generic(self) -> None:
        manifest = _make_manifest()
        adapter = load_adapter(manifest)
        assert isinstance(adapter, GenericPlatformAdapter)

    def test_explicit_import_path(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.generic:GenericPlatformAdapter")
        adapter = load_adapter(manifest)
        assert isinstance(adapter, GenericPlatformAdapter)

    def test_explicit_path_missing_colon_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.generic.GenericPlatformAdapter")
        with pytest.raises(AdapterLoadError, match="entry point"):
            load_adapter(manifest)

    def test_explicit_path_bad_module_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.nonexistent:SomeAdapter")
        with pytest.raises(AdapterLoadError, match="Cannot import module"):
            load_adapter(manifest)

    def test_explicit_path_bad_class_raises(self) -> None:
        manifest = _make_manifest(platform="clo.adapters.generic:NoSuchClass")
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
        assert isinstance(adapter, GenericPlatformAdapter)

    def test_platform_policy_valid_no_schema(self) -> None:
        manifest = _make_manifest()
        policy = _make_policy(platform_policy={"key": "value"})
        adapter = load_adapter(manifest, policy)
        assert isinstance(adapter, GenericPlatformAdapter)

    def test_schema_validation_rejects_bad_config(self) -> None:
        class StrictSchema(BaseModel):
            required_field: str

        class StrictAdapter(GenericPlatformAdapter):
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


class TestGenericPlatformAdapter:
    def test_implements_platform_adapter_protocol(self) -> None:
        adapter = GenericPlatformAdapter()
        assert isinstance(adapter, GenericPlatformAdapter)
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

        adapter = GenericPlatformAdapter()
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
        adapter = GenericPlatformAdapter()

        runner_output = adapter.run(tmp_path, manifest, config)
        assert isinstance(runner_output, RunnerOutput)
        assert "_eval_result" in runner_output.artifacts

        result = adapter.evaluate(runner_output, tmp_path, manifest)
        assert isinstance(result, EvaluationResult)
        assert result.aggregate_metrics.get("accuracy") == 0.85

    def test_evaluate_with_empty_artifacts_returns_empty(self) -> None:
        adapter = GenericPlatformAdapter()
        manifest = _make_manifest()
        result = adapter.evaluate(RunnerOutput(), Path("."), manifest)
        assert result.aggregate_metrics == {}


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
