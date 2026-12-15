"""Draft regression test for the patch-loss defect (issue #1, 7 sampler steps versus 20).

Lives under plans/ on purpose: the spike writes nothing under tests/. It is not collected by
`make check` (`testpaths = ["tests"]`). Run it with:

    uv run --python 3.12 pytest plans/git-truth/spike-results/test_patch_loss_regression.py

When the commit shape is chosen, the implementation slice moves the first test into tests/
against the real implementation and drops the xfail marker. The oracle is stated in terms of
Git alone, independent of the code under test: the experiment commit's tree must hold the
file the evaluator scored, and the diff against the measured parent must show the edit.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import spike_harness as h

from clo.core.git_ops import get_experiment_log


def _one_iteration(tmp_path: Path, variant: str) -> tuple[h.RealRun, str]:
    repo = h.make_repo(tmp_path, 1)
    run = h.run_real_loop(repo, [h.one(h.steps(7))], variant=variant)
    (record,) = get_experiment_log(run.branch, cwd=repo)
    return run, record.commit_sha


@pytest.mark.xfail(
    strict=True,
    reason="defect on main 24ecf9d: the worktree is removed before the experiment is committed",
)
def test_experiment_commit_holds_the_evaluated_tree(tmp_path: Path) -> None:
    run, sha = _one_iteration(tmp_path, "current")
    repo = run.repo

    assert run.traces["exp-001"].evaluated_desc == "steps=7 extra=Y lora=-"
    assert h.g("show", f"{sha}:surfaces/sampler.yaml", cwd=repo) == "steps: 7"
    parent = h.g("rev-parse", f"{sha}^", cwd=repo)
    assert "surfaces/sampler.yaml" in h.g("diff", "--name-only", parent, sha, cwd=repo)


def test_current_loop_commit_keeps_the_baseline_tree(tmp_path: Path) -> None:
    """Pins the observed defect so the xfail above flips loudly when it is fixed."""
    run, sha = _one_iteration(tmp_path, "current")
    repo = run.repo

    assert h.g("show", f"{sha}:surfaces/sampler.yaml", cwd=repo) == "steps: 20"
    assert h.g("diff", "--name-only", f"{sha}^", sha, "--", h.SURF, cwd=repo) == ""


def test_replay_prototype_records_the_evaluated_tree(tmp_path: Path) -> None:
    run, sha = _one_iteration(tmp_path, "p1")
    repo = run.repo

    assert h.g("show", f"{sha}:surfaces/sampler.yaml", cwd=repo) == "steps: 7"
    assert h.g("diff", "--name-only", f"{sha}^", sha, "--", h.SURF, cwd=repo) == (
        "surfaces/sampler.yaml"
    )
