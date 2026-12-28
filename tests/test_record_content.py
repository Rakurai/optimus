"""A committed record holds the full request and the evaluator's feedback (strip-trust slice 3; R1, R2).

Each scenario is produced by the real ``optimize`` on the scripted conversation and read back from
Git, ``clo show`` and ``clo history``. The prompt bounds (``DIFF_LIMIT``, ``FEEDBACK_LIMIT``) cut
what a conversation sees, never what a record keeps.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.fixtures.conversation_adapter import FEEDBACK, FEEDBACK_HEAD, FEEDBACK_TAIL
from tests.git_helpers import add_and_commit
from tests.git_record_support import Plugin, experiment_branch, git, interrupt, seed_plugin, steps
from tests.scripted_run import ScriptedRun, optimize_api, optimize_cli, scripted_run

runner = CliRunner()

FEEDBACK_ADAPTER = "tests.fixtures.conversation_adapter:FeedbackAdapter"
FEEDBACK_LIMIT = 4000
DIFF_LIMIT = 4000
REQUEST = "Lower CFG to 5\nResult:\n" + "keep the sampler as it is\n" * 150 + "END-OF-REQUEST"


def _feedback_plugin(tmp_path: Path, max_iterations: int = 1) -> Plugin:
    plugin = seed_plugin(tmp_path / "p", max_iterations=max_iterations)
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["platform"] = FEEDBACK_ADAPTER
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("use the feedback adapter", cwd=plugin.repo)
    return plugin


def _cli(plugin: Plugin, *args: str) -> str:
    result = runner.invoke(app, [*args, "--plugin-dir", str(plugin.repo)])
    assert result.exit_code == 0, result.output
    return result.output


def _opening(run: ScriptedRun, exp_id: str) -> str:
    return [t for t in run.turns_of(exp_id) if t.kind == "opening"][0].text


class TestTheRecordHoldsTheFullRequest:
    """R1: a request past 2000 characters, with section-like lines, is committed and read back whole."""

    def test_a_long_multi_line_instruction_is_recorded_and_shown_unchanged(
        self, tmp_path: Path
    ) -> None:
        assert len(REQUEST) > 2000
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_api(plugin, "chg", instruction=REQUEST)

        (record,) = get_experiment_log(experiment_branch("chg"), cwd=plugin.repo)
        assert record.request == REQUEST
        shown = json.loads(
            _cli(plugin, "show", record.commit_sha, "--output", "json")
        )
        assert shown["request"] == REQUEST
        assert "(cut)" not in _cli(plugin, "show", record.commit_sha)


class TestTheRecordHoldsTheEvaluatorsFeedback:
    """R2: the feedback is committed in full, shown by ``show`` and ``history`` and carried into
    the next try's context after a restart; the conversation still sees it cut at the prompt bound."""

    def test_it_is_committed_whole_and_shown(self, tmp_path: Path) -> None:
        plugin = _feedback_plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_api(plugin, "fb")

        (record,) = get_experiment_log(experiment_branch("fb"), cwd=plugin.repo)
        assert record.evaluator_feedback == FEEDBACK
        assert len(FEEDBACK) > FEEDBACK_LIMIT
        assert FEEDBACK_HEAD in _cli(plugin, "show", record.commit_sha)
        shown = json.loads(_cli(plugin, "show", record.commit_sha, "--output", "json"))
        assert shown["evaluator_feedback"] == FEEDBACK
        (listed,) = json.loads(
            _cli(plugin, "history", "--branch", experiment_branch("fb"), "--output", "json")
        )
        assert listed["evaluator_feedback"] == FEEDBACK

    def test_a_restarted_run_sees_it_in_the_next_opening_turn_cut_at_the_prompt_bound(
        self, tmp_path: Path
    ) -> None:
        plugin = _feedback_plugin(tmp_path, max_iterations=2)
        git("branch", "try/exp", "main", cwd=plugin.repo)

        with scripted_run(plugin, {"exp-001": [steps(7)], "exp-002": [interrupt]}):
            assert optimize_cli(plugin, "--branch", "try/exp").exit_code == 130

        with scripted_run(plugin, {"exp-002": [steps(6)]}) as run:
            again = optimize_cli(plugin, "--branch", "try/exp")

        assert again.exit_code == 0, again.stderr
        opening = _opening(run, "exp-002")
        assert FEEDBACK_HEAD in opening
        assert FEEDBACK[:FEEDBACK_LIMIT] in opening
        assert FEEDBACK_TAIL not in opening


class TestTheTurnTextAndItsBoundsAreUnchanged:
    """R4 holds the text the conversation is sent and its size bounds as they are."""

    def test_an_instruction_replaces_the_experiment_request(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as change:
            optimize_api(plugin, "chg", instruction="Lower CFG to 5")
        with scripted_run(plugin, {"exp-001": [steps(7)]}) as experiment:
            optimize_api(plugin, "exp")

        assert "Lower CFG to 5" in _opening(change, "exp-001")
        assert "Propose one change" not in _opening(change, "exp-001")
        assert "Propose one change" in _opening(experiment, "exp-001")

    def test_a_long_prior_diff_reaches_the_conversation_cut_at_its_bound(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        padding = "# " + "p" * 60 + "\n"
        bulky = lambda wt: (wt / "surfaces" / "sampler.yaml").write_text(  # noqa: E731
            "steps: 7\n" + padding * 200 + "# DIFF-END-SENTINEL\n"
        )

        with scripted_run(plugin, {"exp-001": [bulky], "exp-002": [steps(6)]}) as run:
            optimize_api(plugin, "bulk")

        opening = _opening(run, "exp-002")
        assert "# " + "p" * 60 in opening
        assert "DIFF-END-SENTINEL" not in opening
        assert len(opening) < DIFF_LIMIT * 2
