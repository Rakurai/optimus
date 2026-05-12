from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.adapters.cli_process import CLIProcessAdapter
from clo.core.git_ops import branch_exists, get_experiment_log, init_repo, run_git
from clo.core.run_loop import RunConfig, derive_run_state, optimize
from clo.models.experiment import RunStatus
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

        result = optimize(config)

        assert result.status == RunStatus.completed
        assert result.run_id == "run-test-001"
        assert result.total_experiments == 3
        assert result.stop_reason == "max_iterations reached (3)"

        branch = "clo/experiments/run-test-001"
        assert branch_exists(branch, cwd=plugin_repo)

        records = get_experiment_log(branch, cwd=plugin_repo)
        assert len(records) >= 1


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
        optimize(config)

        branch = "clo/experiments/run-state-001"
        state = derive_run_state(branch, policy, cwd=plugin_repo)

        assert state.run_id == "run-state-001"
        assert state.total_experiments == 3
        assert state.branch == branch
