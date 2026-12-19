"""End-to-end tests for the CLO optimization pipeline.

These tests exercise the full optimization loop with real git operations,
real CLI adapter subprocess calls, and the scripted SDK conversation, verifying the golden
path from plugin setup through experiment commits and state derivation.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path


from clo.adapters.registry import load_adapter

from clo.core.git_ops import branch_exists
from tests.git_helpers import add_and_commit, init_repo
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, RunResult, optimize
from clo.models.experiment import RunStatus
from tests.git_record_support import Edit, Plugin, ensure_branch, experiment_branch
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


MAX_SCRIPTED_EXPERIMENTS = 60


def _reword(experiment_id: str) -> Edit:
    """A distinct allowed edit to the real prompt text that leaves the score unchanged."""

    def edit(worktree: Path) -> None:
        prompt = worktree / "plugin" / "prompts" / "main.md"
        prompt.write_text(prompt.read_text() + f"\nReview note for {experiment_id}.\n")

    return edit


def _run(repo: Path, ctx: PluginContext, run_id: str) -> RunResult:
    """``optimize`` on the scripted conversation, whose edits reword the prompt each time."""
    plugin = Plugin(repo=repo, evaluator_calls=repo.parent / "evaluator-calls.log")
    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        branch=ensure_branch(plugin, experiment_branch(run_id)),
    )
    steps: dict[str, list[Edit]] = {
        f"exp-{n:03d}": [_reword(f"exp-{n:03d}")] for n in range(1, MAX_SCRIPTED_EXPERIMENTS + 1)
    }
    with scripted_run(plugin, steps):
        return optimize(config)


class TestGoldenPath:
    """Full optimization run: experiments → stop → verify git state."""

    def test_full_run_creates_branch_and_commits(self, tmp_path: Path) -> None:
        repo = _setup_plugin_repo(tmp_path)
        ctx = PluginContext.load(repo)
        ctx.policy.stop_conditions.max_iterations = 3

        result = _run(repo, ctx, "e2e-golden-001")

        assert result.status == RunStatus.completed
        assert result.branch == experiment_branch("e2e-golden-001")
        assert result.total_experiments == 3
        assert "max_iterations" in result.stop_reason

        branch = experiment_branch("e2e-golden-001")
        assert branch_exists(branch, cwd=repo)


