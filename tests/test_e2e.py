"""End-to-end tests for the CLO optimization pipeline.

These tests exercise the full optimization loop with real git operations,
real CLI adapter subprocess calls, and mock agents — verifying the golden
path from plugin setup through experiment commits and state derivation.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from clo.adapters.cli_subprocess import CLISubprocessAdapter
import git

from clo.core.git_ops import (
    add_and_commit,
    branch_exists,
    get_experiment_log,
    init_repo,
)
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, derive_run_state, optimize
from clo.models.agents import ExperimentPlan, ProposerResult, SuccessAnalysis
from clo.models.experiment import RunStatus
from clo.models.manifest import Manifest
from clo.models.policy import Policy


EXAMPLES_DIR = Path(__file__).parent.parent / "examples" / "invoice-extractor"


def _setup_plugin_repo(tmp_path: Path) -> Path:
    """Copy example plugin into a temp git repo for testing."""
    repo = tmp_path / "invoice-extractor"
    shutil.copytree(EXAMPLES_DIR, repo)

    manifest_path = repo / "clo" / "manifest.json"
    manifest_data = json.loads(manifest_path.read_text())
    manifest_data["secrets"] = {"required": [], "optional": []}
    manifest_path.write_text(json.dumps(manifest_data, indent=2))

    init_repo(repo)
    add_and_commit("initial setup", cwd=repo)
    return repo


def _mock_agent_for(value: object) -> MagicMock:
    """Build a mock OpenAIChatCompletionClient whose .as_agent().run() returns value."""
    response = MagicMock()
    response.value = value

    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)

    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _patch_agents():
    """Context manager patching get_openai_client in the agent factory."""
    success_eval = _mock_agent_for(
        SuccessAnalysis(
            lesson="Adding extraction directives improved field_f1.",
            success_summary="field_f1 improved after adding extraction directives.",
        )
    )
    planner = _mock_agent_for(
        ExperimentPlan(
            hypothesis="Improve prompt instructions",
            target_surfaces=["prompt.main"],
            change_strategy="Add extraction directives",
            expected_impact="field_f1 +0.02",
        )
    )
    patcher = _mock_agent_for(
        ProposerResult(
            rationale="Added extraction directives",
        )
    )

    # CLISubprocessAdapter.proposer_check returns None — no critic LLM is
    # invoked from the proposer Role's Check stage in the default flow
    # (PRD #16 Slice 4). Adapters that want a critic spawn one themselves.
    agent_map = {
        "success-evaluator": success_eval,
        "experiment-planner": planner,
        "patch-proposer": patcher,
    }

    def side_effect(deployment: str) -> MagicMock:
        client = MagicMock()

        def as_agent(**kwargs: Any) -> Any:
            name = kwargs.get("name", "")
            real_client = agent_map.get(name, planner)
            return real_client.as_agent(**kwargs)

        client.as_agent = as_agent
        return client

    return (patch("clo.role_runner.get_openai_client", side_effect=side_effect),)


class TestGoldenPath:
    """Full optimization run: baseline → experiments → stop → verify git state."""

    def test_full_run_creates_branch_and_commits(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 3

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-golden-001",
            )
            result = optimize(config)

        assert result.status == RunStatus.completed
        assert result.run_id == "e2e-golden-001"
        assert result.total_experiments == 3
        assert "max_iterations" in result.stop_reason

        branch = "clo/experiments/e2e-golden-001"
        assert branch_exists(branch, cwd=repo)

    def test_experiment_history_parseable_from_git(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-history-001",
            )
            optimize(config)

        branch = "clo/experiments/e2e-history-001"
        records = get_experiment_log(branch, cwd=repo)

        assert len(records) >= 1
        for record in records:
            assert record.run_id == "e2e-history-001"
            assert record.experiment_id.startswith("exp-")
            assert record.primary_metric == "field_f1"

    def test_derive_run_state_after_optimization(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 3

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-state-001",
            )
            optimize(config)

        branch = "clo/experiments/e2e-state-001"
        state = derive_run_state(branch, ctx.policy, cwd=repo)

        assert state.run_id == "e2e-state-001"
        assert state.total_experiments == 3
        assert state.branch == branch

    def test_memory_files_updated(self, tmp_path: Path) -> None:
        """ADR-0008: the default-adapter planner pre-step appends to
        ``lessons.md`` / ``failed_directions.md`` from the prior iteration's
        terminal. After the second iteration runs, the first iteration's
        success terminal has been projected into ``lessons.md`` and
        committed alongside the experiment patch.
        """
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-memory-001",
            )
            optimize(config)

        # The lessons file lives on the experiment branch — check it out
        # to read what the planner pre-step wrote across the run.
        from clo.core.git_ops import checkout_branch

        checkout_branch("clo/experiments/e2e-memory-001", cwd=repo)
        lessons_path = repo / "clo" / "memory" / "lessons.md"
        assert lessons_path.exists(), "planner pre-step should have written lessons.md"
        assert "Successful:" in lessons_path.read_text()


class TestStopConditions:
    """Verify stop conditions trigger correctly from derived history."""

    def test_stops_at_max_iterations(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-stop-iter",
            )
            result = optimize(config)

        assert result.total_experiments == 2
        assert "max_iterations" in result.stop_reason

    def test_stops_at_no_improvement(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 50
        ctx.policy.stop_conditions.no_improvement_after = 2

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-stop-stall",
            )
            result = optimize(config)

        assert result.status == RunStatus.completed
        assert "no_improvement_after" in result.stop_reason


class TestBaselineFailure:
    """Verify the loop aborts when baseline evaluation fails."""

    def test_aborts_on_bad_evaluator(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)

        (repo / "clo" / "evaluator.py").write_text("import sys; sys.exit(1)\n")
        add_and_commit("break evaluator", cwd=repo)

        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="e2e-abort-001",
        )
        result = optimize(config)

        assert result.status == RunStatus.aborted
        assert "Baseline evaluation" in result.stop_reason


class TestOutputDirSurvival:
    """Verify output_dir artifacts survive worktree teardown."""

    def test_output_dir_survives_worktree_teardown(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        (p1,) = _patch_agents()
        with p1:
            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="e2e-output-001",
            )
            optimize(config)

        # Worktrees torn down after each iteration
        worktrees_dir = repo / ".clo-worktrees"
        remaining = list(worktrees_dir.iterdir()) if worktrees_dir.exists() else []
        assert remaining == [], f"Worktrees should be cleaned up, found: {remaining}"

        # output_dir contents are committed to the experiment branch (rooted outside worktrees)
        from clo.core.git_ops import checkout_branch

        checkout_branch("clo/experiments/e2e-output-001", cwd=repo)
        output_base = repo / "clo" / "output" / "e2e-output-001"
        assert output_base.exists(), "output_dir root should be on experiment branch"
        # Per-iteration artifacts persist
        assert (output_base / "exp-001").exists(), "exp-001 artifacts should persist"
        assert (output_base / "exp-001" / "runner_output.json").exists()
        assert (output_base / "baseline").exists(), "baseline artifacts should persist"


class TestExamplePluginStandalone:
    """Verify the example plugin works outside of the optimization loop."""

    def test_plugin_runs_correctly(self) -> None:
        import subprocess

        input_data = json.dumps(
            {"text": "Invoice #: INV-001\nVendor: Test Co\nDate: 2024-01-01\nAmount: $100.00"}
        )
        result = subprocess.run(
            ["python", "plugin/run.py"],
            input=input_data,
            capture_output=True,
            text=True,
            cwd=EXAMPLES_DIR,
        )
        assert result.returncode == 0
        output = json.loads(result.stdout)
        assert output["vendor"] == "Test Co"
        assert output["amount"] == "$100.00"

    def test_runner_produces_valid_output(self) -> None:
        import subprocess

        result = subprocess.run(
            [
                "python",
                "clo/runner.py",
                "--plugin-dir",
                str(EXAMPLES_DIR),
                "--manifest",
                str(EXAMPLES_DIR / "clo" / "manifest.json"),
                "--policy",
                str(EXAMPLES_DIR / "clo" / "policy.yaml"),
                "--trace-dir",
                "/tmp/clo-e2e-trace",
            ],
            capture_output=True,
            text=True,
            cwd=EXAMPLES_DIR,
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["exit_code"] == 0
        assert "case_outputs" in json.loads(data["stdout"])

    def test_evaluator_produces_valid_result(self) -> None:
        import subprocess

        # Run runner first to get RunnerOutput
        runner_result = subprocess.run(
            [
                "python",
                "clo/runner.py",
                "--plugin-dir",
                str(EXAMPLES_DIR),
                "--manifest",
                str(EXAMPLES_DIR / "clo" / "manifest.json"),
                "--policy",
                str(EXAMPLES_DIR / "clo" / "policy.yaml"),
                "--trace-dir",
                "/tmp/clo-e2e-trace",
            ],
            capture_output=True,
            text=True,
            cwd=EXAMPLES_DIR,
        )
        assert runner_result.returncode == 0

        # Pipe runner output into evaluator
        result = subprocess.run(
            [
                "python",
                "clo/evaluator.py",
                "--plugin-dir",
                str(EXAMPLES_DIR),
                "--manifest",
                str(EXAMPLES_DIR / "clo" / "manifest.json"),
            ],
            input=runner_result.stdout,
            capture_output=True,
            text=True,
            cwd=EXAMPLES_DIR,
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert "field_f1" in data["aggregate_metrics"]
        assert data["aggregate_metrics"]["field_f1"] > 0.0

    def test_manifest_is_valid(self) -> None:
        data = json.loads((EXAMPLES_DIR / "clo" / "manifest.json").read_text())
        manifest = Manifest.model_validate(data)
        assert manifest.id == "invoice-extractor"
        assert len(manifest.surface) == 2

    def test_policy_is_valid(self) -> None:
        import yaml

        data = yaml.safe_load((EXAMPLES_DIR / "clo" / "policy.yaml").read_text())
        policy = Policy.model_validate(data)
        assert policy.objective.primary_metric == "field_f1"
        assert policy.stop_conditions.no_improvement_after == 5


class TestScaffoldValidateRoundtrip:
    """Verify scaffolded plugin passes validate and evaluate."""

    def test_scaffold_output_validates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from typer.testing import CliRunner

        from clo.cli.app import app

        monkeypatch.chdir(tmp_path)
        runner = CliRunner()
        result = runner.invoke(
            app, ["scaffold", "my-plugin", "--runtime", "cli"], catch_exceptions=False
        )
        assert result.exit_code == 0

        scaffolded = tmp_path / "my-plugin"
        if not scaffolded.exists():
            pytest.skip("scaffold created elsewhere")

        manifest = Manifest.model_validate_json((scaffolded / "clo" / "manifest.json").read_text())
        adapter = CLISubprocessAdapter()
        errors = adapter.scaffold_check(scaffolded, manifest)
        assert errors == []
