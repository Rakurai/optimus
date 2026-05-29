import pytest
import yaml

from clo.models import (
    EvaluationResult,
    ExperimentPlan,
    ExperimentRecord,
    FailureAnalysis,
    Manifest,
    MemoryUpdate,
    PatchResult,
    Policy,
    RunState,
    RunStatus,
    SurfaceEntry,
)


class TestManifest:
    def test_valid_manifest(self, sample_manifest_data):
        m = Manifest(**sample_manifest_data)
        assert m.id == "test-plugin"
        assert m.runtime.type == "cli"
        assert len(m.surface) == 3
        assert m.surface[1].directory is True
        assert m.secrets.required == ["OPENAI_API_KEY"]

    def test_minimal_manifest(self):
        m = Manifest(
            id="minimal",
            name="Minimal",
            runtime={"type": "cli", "entrypoint": "python run.py"},
            evaluation={"evaluator": "eval.py"},
            surface=[{"id": "p", "kind": "prompt", "path": "prompt.md"}],
        )
        assert m.contracts.input_schema is None
        assert m.secrets.required == []

    def test_manifest_minimal_valid(self):
        # runtime and evaluation are optional — platform adapters may omit them
        m = Manifest(id="x", name="X")
        assert m.runtime is None
        assert m.evaluation is None

    def test_manifest_json_roundtrip(self, sample_manifest_data):
        m = Manifest(**sample_manifest_data)
        json_str = m.model_dump_json()
        m2 = Manifest.model_validate_json(json_str)
        assert m == m2

    def test_surface_entry_defaults(self):
        s = SurfaceEntry(id="test", kind="prompt", path="a.md")
        assert s.directory is False
        assert s.description == ""


class TestPolicy:
    def test_valid_policy(self, sample_policy_data):
        import warnings

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            p = Policy(**sample_policy_data)
            assert any(issubclass(warning.category, DeprecationWarning) for warning in w)
        assert p.objective.primary_metric == "field_f1"
        assert p.stop_conditions.max_iterations == 20

    def test_policy_defaults(self):
        p = Policy(objective={"primary_metric": "accuracy", "direction": "maximize"})
        assert p.stop_conditions.max_iterations == 20
        assert p.optimizer.deployment == "gpt-4o"
        assert p.secrets.redact_in_logs is True

    def test_policy_from_yaml(self, sample_policy_data):
        yaml_str = yaml.dump(sample_policy_data)
        data = yaml.safe_load(yaml_str)
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            p = Policy(**data)
        assert p.objective.direction.value == "maximize"

    def test_constraints_deprecated_warning(self):
        import warnings

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            Policy(
                objective={"primary_metric": "f1"},
                constraints={"latency_ms": 5000},
            )
            assert any(issubclass(warning.category, DeprecationWarning) for warning in w)

    def test_policy_with_surface_constraints(self):
        p = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            surface_constraints={"allowed_ids": ["prompt.main"]},
        )
        assert p.surface_constraints.allowed_ids == ["prompt.main"]
        assert p.surface_constraints.allowed_kinds is None


class TestEvaluationResult:
    def test_minimal_result(self):
        r = EvaluationResult(aggregate_metrics={"f1": 0.85})
        assert r.aggregate_metrics["f1"] == 0.85
        assert r.evaluator_version is None
        assert r.details is None

    def test_full_result(self):
        r = EvaluationResult(
            aggregate_metrics={"f1": 0.85, "latency": 1200},
            evaluator_version="1.2.0",
            details={"traces": [{"case_id": "1", "output": "..."}]},
        )
        assert "traces" in r.details

    def test_rejects_missing_required(self):
        with pytest.raises(Exception):
            EvaluationResult()


class TestExperimentRecord:
    def test_success_record(self):
        r = ExperimentRecord(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="Test hypothesis",
            change_description="Changed prompt",
            metrics_before={"f1": 0.8},
            metrics_after={"f1": 0.85},
            lesson="Learned something",
            primary_metric="f1",
            primary_before=0.8,
            primary_after=0.85,
            commit_sha="abc123",
        )
        assert r.outcome == "success"
        assert r.primary_after == 0.85

    def test_revise_record(self):
        r = ExperimentRecord(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            outcome="revise",
            hypothesis="Reduce temperature",
            change_description="config.temperature: 0.7 -> 0.3",
        )
        assert r.outcome == "revise"
        assert r.primary_after is None

    def test_abandoned_record(self):
        r = ExperimentRecord(
            run_id="run-20260511-143022",
            experiment_id="exp-004",
            outcome="abandoned",
            hypothesis="Broken patch",
            change_description="introduced syntax error",
        )
        assert r.outcome == "abandoned"


class TestRunState:
    def test_initial_state(self):
        s = RunState(
            run_id="run-20260511-143022",
            status=RunStatus.running,
            branch="clo/experiments/run-20260511-143022",
        )
        assert s.total_experiments == 0
        assert s.best_experiment is None
        assert s.stall_count == 0


class TestAgentModels:
    def test_failure_analysis(self):
        fa = FailureAnalysis(
            diagnosis="prompt too vague, missing explicit field instructions",
            repair_target="repair",
            repair_direction="Add explicit field extraction instructions",
        )
        assert "vague" in fa.diagnosis
        assert fa.repair_target == "repair"

    def test_failure_analysis_revise(self):
        fa = FailureAnalysis(
            diagnosis="Hypothesis was wrong",
            repair_target="revise",
            revise_direction="Try a different approach",
        )
        assert fa.repair_target == "revise"
        assert fa.repair_direction is None

    def test_experiment_plan(self):
        ep = ExperimentPlan(
            hypothesis="Adding table instructions improves recall",
            target_surfaces=["prompt.main"],
            change_strategy="Append table extraction section",
            expected_impact="f1 +0.03",
        )
        assert ep.stop_recommendation is False

    def test_experiment_plan_stop(self):
        ep = ExperimentPlan(
            hypothesis="",
            target_surfaces=[],
            change_strategy="",
            expected_impact="",
            stop_recommendation=True,
            stop_reason="No further improvements likely",
        )
        assert ep.stop_recommendation is True

    def test_patch_result(self):
        pr = PatchResult(
            files_written=["plugin/prompts/main.md"],
            change_description="Added table section",
        )
        assert len(pr.files_written) == 1

    def test_memory_update(self):
        mu = MemoryUpdate(
            lessons=[{"title": "Tables need structure", "body": "Explicit row/col helps."}],
            failed_directions=[
                {
                    "title": "Lower temperature",
                    "body": "Caused loops",
                    "reason": "Degenerate sampling",
                }
            ],
        )
        assert len(mu.lessons) == 1
        assert mu.failed_directions[0].reason == "Degenerate sampling"
