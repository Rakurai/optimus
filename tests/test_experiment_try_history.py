"""An experiment chains tries on a named branch and carries its history across tries and restarts."""

from __future__ import annotations

from pathlib import Path

from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    branch_commits,
    commit_message,
    git,
    interrupt,
    policy_yaml,
    seed_plugin,
    steps,
    write,
)
from tests.scripted_run import optimize_api, optimize_cli, scripted_run

BRANCH = "try/exp"
STRAY = write("plugin/stray.txt", "outside the surface\n")


def _subjects(repo: Path, count: int) -> list[str]:
    return git("log", f"-{count}", "--format=%s", BRANCH, cwd=repo).splitlines()


def test_an_experiment_chains_tries_tip_to_tip_with_no_baseline_commit(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    before = len(branch_commits(plugin, BRANCH))

    with scripted_run(plugin, {"exp-001": [steps(10)], "exp-002": [steps(7)]}):
        result = optimize_api(plugin, "exp")

    commits = branch_commits(plugin, BRANCH)
    assert result.stop_reason and len(commits) == before + 2
    assert git("rev-parse", f"{BRANCH}~2", cwd=plugin.repo) == commits[before - 1]
    assert all(s.startswith("clo-exp:") for s in _subjects(plugin.repo, 2))
    assert "baseline" not in commit_message(plugin, f"{BRANCH}~1").lower()


def test_cards_of_an_earlier_goal_do_not_count_toward_this_experiments_stop(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    with scripted_run(plugin, {"exp-001": [steps(10)]}):
        optimize_api(plugin, "exp")
    after_first = len(branch_commits(plugin, BRANCH))
    other_goal = (policy_yaml(1) + "# another goal\n").encode()

    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        optimize_api(plugin, "exp", supplied={"clo/policy.yaml": other_goal})

    assert len(branch_commits(plugin, BRANCH)) == after_first + 1


def test_an_exhausted_try_is_an_empty_commit_with_its_idea_reason_and_stage(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    tip = git("rev-parse", BRANCH, cwd=plugin.repo)

    with scripted_run(plugin, {"exp-001": [STRAY]}):
        optimize_api(plugin, "exp")

    message = commit_message(plugin, BRANCH)
    assert message.startswith("clo-abandoned: exp-001")
    assert "Hypothesis" in message or "hypothesis" in message
    assert "CLO-Abandoned" in message and "CLO-Stage" in message
    assert git("diff", tip, BRANCH, cwd=plugin.repo) == ""


def test_the_second_try_sees_the_first_and_evaluator_feedback_stays_out_of_commits(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2)
    evaluator = plugin.repo / "clo" / "evaluator.py"
    evaluator.write_text(
        evaluator.read_text().replace(
            'print(json.dumps({"aggregate_metrics"',
            'print(json.dumps({"feedback": "FEEDBACK-MARK", "aggregate_metrics"',
        )
    )
    add_and_commit("evaluator feedback", cwd=plugin.repo)
    git("branch", BRANCH, "main", cwd=plugin.repo)

    with scripted_run(
        plugin,
        {"exp-001": [steps(10)], "exp-002": [steps(7)]},
        lessons={"exp-001": "LESSON-MARK"},
    ) as run:
        optimize_api(plugin, "exp")

    opening = [t for t in run.turns_of("exp-002") if t.kind == "opening"][0].text
    assert "FEEDBACK-MARK" in opening and "LESSON-MARK" in opening
    assert "steps: 10" in opening
    evaluation = [t for t in run.turns_of("exp-001") if t.kind == "evaluation"][0].text
    assert "FEEDBACK-MARK" in evaluation
    assert "FEEDBACK-MARK" not in git("log", "--format=%B", cwd=plugin.repo)


def test_an_interrupt_leaves_no_commit_and_a_restart_counts_the_tries_already_made(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2)
    git("branch", BRANCH, "main", cwd=plugin.repo)
    before = len(branch_commits(plugin, BRANCH))

    with scripted_run(plugin, {"exp-001": [steps(10)], "exp-002": [interrupt]}):
        done = optimize_cli(plugin, "--branch", BRANCH)

    assert done.exit_code == 130
    assert len(branch_commits(plugin, BRANCH)) == before + 1
    assert [p for p in (plugin.repo / ".clo-worktrees").iterdir() if p.name != "run.lock"] == []

    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        again = optimize_cli(plugin, "--branch", BRANCH)

    assert again.exit_code == 0, again.stderr
    assert len(branch_commits(plugin, BRANCH)) == before + 2
