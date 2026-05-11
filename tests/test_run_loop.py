from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from clo.adapters.cli_process import CLIProcessAdapter
from clo.agents.failure_analyst import mock_analyze_failure
from clo.agents.experiment_planner import mock_plan_experiment
from clo.agents.memory_summarizer import mock_summarize_experiment
from clo.agents.patch_proposer import mock_propose_patch
from clo.agents.sanity_repair import mock_repair_validation
from clo.core.git_ops import branch_exists, get_experiment_log, init_repo, run_git
from clo.core.run_loop import RunConfig, RunResult, derive_run_state, optimize
from clo.llm import LLMCallResult, LLMConfig
from clo.models.agents import ExperimentPlan, FailureAnalysis, MemoryUpdate, PatchResult, SanityRepairResult
from clo.models.evaluation import EvaluationResult
from clo.models.experiment import ExperimentDecision, ExperimentRecord, RunStatus
from clo.models.manifest import Manifest
from clo.models.policy import Policy


EVALUATOR_TEMPLATE = '''"""Trivial evaluator that returns improving metrics."""
import argparse
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    args = parser.parse_args()

    prompt_path = Path(args.plugin_dir) / "plugin" / "prompts" / "main.md"
    content = prompt_path.read_text() if prompt_path.exists() else ""
    score = 0.80 + 0.02 * len(content.splitlines())
    score = min(score, 0.99)

    result = {
        "aggregate_metrics": {"field_f1": round(score, 4), "latency_ms": 200.0},
        "passed": True,
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
'''


class MockAgents:
    def __init__(self, max_iterations: int = 3) -> None:
        self.call_count = 0
        self.max_iterations = max_iterations

    def analyze_failure(self, evaluation: Any, baseline: Any, history: Any, manifest: Any, policy: Any, llm_config: Any) -> LLMCallResult[FailureAnalysis]:
        return mock_analyze_failure(evaluation=evaluation, baseline=baseline)

    def plan_experiment(self, failure_analysis: Any, history: Any, manifest: Any, policy: Any, lessons: Any, failed_directions: Any, llm_config: Any) -> LLMCallResult[ExperimentPlan]:
        self.call_count += 1
        return mock_plan_experiment()

    def propose_patch(self, plan: Any, worktree_path: Path, manifest: Any, policy: Any, llm_config: Any) -> LLMCallResult[PatchResult]:
        return mock_propose_patch(plan, worktree_path, manifest)

    def repair_validation(self, errors: Any, worktree_path: Path, manifest: Any, policy: Any, llm_config: Any) -> LLMCallResult[SanityRepairResult]:
        return mock_repair_validation(errors, worktree_path)

    def summarize_experiment(self, experiment: Any, evaluation: Any, baseline: Any, history: Any, llm_config: Any) -> LLMCallResult[MemoryUpdate]:
        return mock_summarize_experiment(experiment)


@pytest.fixture
def plugin_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "test-plugin"
    repo.mkdir()
    init_repo(repo)

    (repo / "plugin" / "prompts").mkdir(parents=True)
    (repo / "plugin" / "prompts" / "main.md").write_text("Extract fields from document.\n")
    (repo / "plugin" / "run.py").write_text("print('hello')\n")

    clo_dir = repo / "clo"
    clo_dir.mkdir()
    (clo_dir / "memory").mkdir()

    manifest = {
        "id": "test-plugin",
        "name": "Test Plugin",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [
            {"id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md"},
        ],
    }
    (clo_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    policy_yaml = """objective:
  primary_metric: field_f1
  direction: maximize

promotion:
  mode: constrained_objective
  min_improvement: 0.005

stop_conditions:
  max_iterations: 3
"""
    (clo_dir / "policy.yaml").write_text(policy_yaml)
    (clo_dir / "evaluator.py").write_text(EVALUATOR_TEMPLATE)

    run_git("add", "-A", cwd=repo)
    run_git("commit", "-m", "initial plugin setup", cwd=repo)
    return repo


class TestOptimizeLoop:
    def test_full_loop_with_mock_agents(self, plugin_repo: Path) -> None:
        manifest = Manifest.model_validate_json((plugin_repo / "clo" / "manifest.json").read_text())
        policy = Policy.model_validate(
            __import__("yaml").safe_load((plugin_repo / "clo" / "policy.yaml").read_text())
        )

        config = RunConfig(
            manifest=manifest,
            policy=policy,
            repo_path=plugin_repo,
            adapter=CLIProcessAdapter(),
            run_id="run-test-001",
        )

        result = optimize(config, agents=MockAgents())

        assert result.status == RunStatus.completed
        assert result.run_id == "run-test-001"
        assert result.total_experiments == 3
        assert result.stop_reason == "max_iterations reached (3)"

        branch = "clo/experiments/run-test-001"
        assert branch_exists(branch, cwd=plugin_repo)

        records = get_experiment_log(branch, cwd=plugin_repo)
        assert len(records) >= 1

    def test_stop_on_agent_recommendation(self, plugin_repo: Path) -> None:
        manifest = Manifest.model_validate_json((plugin_repo / "clo" / "manifest.json").read_text())
        policy = Policy.model_validate(
            __import__("yaml").safe_load((plugin_repo / "clo" / "policy.yaml").read_text())
        )

        class StopAfterOneAgent(MockAgents):
            def plan_experiment(self, failure_analysis: Any, history: Any, manifest: Any, policy: Any, lessons: Any, failed_directions: Any, llm_config: Any) -> LLMCallResult[ExperimentPlan]:
                plan = ExperimentPlan(
                    hypothesis="No more improvements possible",
                    stop_recommendation=True,
                    stop_reason="Diminishing returns",
                )
                return LLMCallResult[ExperimentPlan](result=plan)

        config = RunConfig(
            manifest=manifest,
            policy=policy,
            repo_path=plugin_repo,
            adapter=CLIProcessAdapter(),
            run_id="run-stop-001",
        )

        result = optimize(config, agents=StopAfterOneAgent())

        assert result.status == RunStatus.completed
        assert result.total_experiments == 0
        assert "Diminishing returns" in result.stop_reason


class TestDeriveRunState:
    def test_derive_from_committed_experiments(self, plugin_repo: Path) -> None:
        manifest = Manifest.model_validate_json((plugin_repo / "clo" / "manifest.json").read_text())
        policy = Policy.model_validate(
            __import__("yaml").safe_load((plugin_repo / "clo" / "policy.yaml").read_text())
        )

        config = RunConfig(
            manifest=manifest,
            policy=policy,
            repo_path=plugin_repo,
            adapter=CLIProcessAdapter(),
            run_id="run-state-001",
        )
        optimize(config, agents=MockAgents())

        branch = "clo/experiments/run-state-001"
        state = derive_run_state(branch, policy, cwd=plugin_repo)

        assert state.run_id == "run-state-001"
        assert state.total_experiments == 3
        assert state.branch == branch
