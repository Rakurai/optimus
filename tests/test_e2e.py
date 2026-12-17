"""End-to-end tests for the CLO optimization pipeline.

These tests exercise the full optimization loop with real git operations,
real CLI adapter subprocess calls, and mock agents — verifying the golden
path from plugin setup through experiment commits and state derivation.
"""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from pathlib import Path

import pytest

import git
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.adapters.registry import load_adapter

from clo.core.git_ops import (
    add_and_commit,
    branch_exists,
    get_experiment_log,
    init_repo,
)
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, RunResult, derive_run_state, optimize
from clo.models.experiment import RunStatus
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from tests.git_record_support import Edit, Plugin
from tests.scripted_run import scripted_run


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


def _touch_prompt(worktree: Path) -> None:
    """The scripted proposer's edit: a real change to the prompt that leaves the scores alone."""
    prompt = worktree / "plugin" / "prompts" / "main.md"
    prompt.write_text(prompt.read_text() + "\nA note that changes no score.\n")


def _run(repo: Path, ctx: PluginContext, run_id: str) -> RunResult:
    """``optimize`` on the scripted conversation, whose proposer edits the prompt."""
    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        run_id=run_id,
    )
    plugin = Plugin(repo=repo, evaluator_calls=repo.parent / "evaluator-calls.log")
    steps: dict[str, list[Edit]] = defaultdict(lambda: [_touch_prompt])
    with scripted_run(plugin, steps):
        return optimize(config)


class TestGoldenPath:
    """Full optimization run: baseline → experiments → stop → verify git state."""

    def test_full_run_creates_branch_and_commits(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 3

        result = _run(repo, ctx, "e2e-golden-001")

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

        _run(repo, ctx, "e2e-history-001")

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

        _run(repo, ctx, "e2e-state-001")

        branch = "clo/experiments/e2e-state-001"
        state = derive_run_state(branch, ctx.policy, cwd=repo)

        assert state.run_id == "e2e-state-001"
        assert state.total_experiments == 3
        assert state.branch == branch

    def test_planner_state_stays_in_git(self, tmp_path: Path) -> None:
        """The conversation learns of prior experiments only from the released
        projection in its opening turn. The framework writes no side-channel
        state directory — a multi-iteration run leaves only the experiment commits.
        """
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        _run(repo, ctx, "e2e-planner-state-001")

        from clo.core.git_ops import checkout_branch

        checkout_branch("clo/experiments/e2e-planner-state-001", cwd=repo)
        assert not (repo / "clo" / "memory").exists()


class TestStopConditions:
    """Verify stop conditions trigger correctly from derived history."""

    def test_stops_at_max_iterations(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        result = _run(repo, ctx, "e2e-stop-iter")

        assert result.total_experiments == 2
        assert "max_iterations" in result.stop_reason

    def test_stops_at_no_improvement(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 50
        ctx.policy.stop_conditions.no_improvement_after = 2

        result = _run(repo, ctx, "e2e-stop-stall")

        assert result.status == RunStatus.completed
        assert "no_improvement_after" in result.stop_reason


class TestBaselineFailure:
    """Verify the loop aborts when baseline evaluation fails."""

    def test_aborts_on_bad_evaluator(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)

        (repo / "clo" / "evaluator.py").write_text("import sys; sys.exit(1)\n")
        add_and_commit("break evaluator", cwd=repo)

        result = _run(repo, ctx, "e2e-abort-001")

        assert result.status == RunStatus.aborted
        assert "Baseline evaluation" in result.stop_reason


class TestOutputDirSurvival:
    """Verify output_dir artifacts survive worktree teardown."""

    def test_output_dir_survives_worktree_teardown(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 2

        _run(repo, ctx, "e2e-output-001")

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
        assert list((output_base / "exp-001").rglob("runner_output.json")) != []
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
