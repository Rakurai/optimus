"""An experiment chains tries on a named branch and carries its history across tries and restarts."""

from __future__ import annotations

from pathlib import Path

from tests.git_record_support import (
    branch_commits,
    commit_message,
    git,
    interrupt,
    seed_plugin,
    steps,
    write,
)
from tests.platform_support import DECLARED_SECRET, seed_recording_plugin
from tests.scripted_run import (
    ScriptedRun,
    append_policy,
    optimize_api,
    optimize_cli,
    scripted_run,
)

BRANCH = "try/exp"
STRAY = write("plugin/stray.txt", "outside the surface\n")


def test_a_restart_after_an_abandoned_try_continues_the_ids_and_a_new_goal_starts_afresh(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    before = len(branch_commits(plugin, BRANCH))

    with scripted_run(plugin, {"exp-001": [STRAY], "exp-002": [interrupt]}):
        done = optimize_cli(plugin, "--branch", BRANCH)
    assert done.exit_code == 130
    assert commit_message(plugin, BRANCH).startswith("clo-abandoned: exp-001")

    with scripted_run(plugin, {"exp-002": [steps(10)], "exp-003": [steps(7)]}):
        again = optimize_cli(plugin, "--branch", BRANCH)
    assert again.exit_code == 0, again.stderr
    assert len(branch_commits(plugin, BRANCH)) == before + 3
    assert "CLO-Experiment: exp-003" in commit_message(plugin, BRANCH)

    supplied = tmp_path / "ref.txt"
    supplied.write_text("a different goal\n")
    with scripted_run(plugin, {"exp-001": [steps(5)], "exp-002": [steps(4)]}):
        fresh = optimize_cli(plugin, "--branch", BRANCH, "--file", f"data/ref.txt={supplied}")
    assert fresh.exit_code == 0, fresh.stderr
    assert len(branch_commits(plugin, BRANCH)) == before + 5
    assert "CLO-Experiment: exp-002" in commit_message(plugin, BRANCH)


def test_an_unscored_try_counts_as_a_stall_and_is_never_best(tmp_path: Path) -> None:
    plugin, _ = seed_recording_plugin(tmp_path / "p", max_iterations=3)
    append_policy(plugin, "  no_improvement_after: 1\n")
    git("branch", BRANCH, "main", cwd=plugin.repo)

    with scripted_run(
        plugin, {"exp-001": [steps(7)], "exp-002": [steps(15)]}, env={DECLARED_SECRET: "x"}
    ):
        result = optimize_api(plugin, "exp")

    assert [r.outcome for r in result.experiments] == ["measured", "unscored"]
    assert result.best_experiment is not None and result.best_experiment.experiment_id == "exp-001"
    assert "no_improvement_after" in result.stop_reason


def _opening(run: ScriptedRun, exp_id: str) -> str:
    return [t for t in run.turns_of(exp_id) if t.kind == "opening"][0].text


def test_a_first_try_without_an_edit_is_scored_and_the_second_try_sees_its_score(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    before = len(branch_commits(plugin, BRANCH))

    with scripted_run(plugin, {"exp-001": [lambda wt: None], "exp-002": [steps(7)]}) as run:
        optimize_api(plugin, "exp", instruction="KEEP-AS-IS", experiment=True)

    assert len(branch_commits(plugin, BRANCH)) == before + 2
    first = commit_message(plugin, f"{BRANCH}~1")
    assert first.startswith("clo-change:") and "CLO-Goal:" in first and "CLO-Primary-After" in first
    assert "KEEP-AS-IS" in _opening(run, "exp-001")
    assert "score=0.55" in _opening(run, "exp-002")


def test_an_abandoned_first_try_is_tried_again_with_the_instruction_and_then_the_loop_goes_on(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)

    with scripted_run(
        plugin, {"exp-001": [STRAY], "exp-002": [steps(10)], "exp-003": [steps(7)]}
    ) as run:
        optimize_api(plugin, "exp", instruction="TRY-THIS", experiment=True)

    assert commit_message(plugin, f"{BRANCH}~2").startswith("clo-abandoned: exp-001")
    assert commit_message(plugin, f"{BRANCH}~1").startswith("clo-change:")
    assert commit_message(plugin, BRANCH).startswith("clo-exp:")
    assert "TRY-THIS" in _opening(run, "exp-001") and "TRY-THIS" in _opening(run, "exp-002")
    assert "TRY-THIS" not in _opening(run, "exp-003")


def test_a_restart_after_the_instructed_first_try_does_not_apply_the_instruction_again(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    before = len(branch_commits(plugin, BRANCH))
    args = ("--branch", BRANCH, "--instruction", "ONCE-ONLY", "--experiment")

    with scripted_run(plugin, {"exp-001": [steps(10)], "exp-002": [interrupt]}):
        assert optimize_cli(plugin, *args).exit_code == 130

    with scripted_run(plugin, {"exp-002": [steps(7)]}) as run:
        again = optimize_cli(plugin, *args)

    assert again.exit_code == 0, again.stderr
    assert len(branch_commits(plugin, BRANCH)) == before + 2
    assert "ONCE-ONLY" not in _opening(run, "exp-002")
    assert commit_message(plugin, f"{BRANCH}~1").startswith("clo-change:")
    assert commit_message(plugin, BRANCH).startswith("clo-exp:")
