"""A baseline with no usable primary metric is not retried under the same run id (#162).

Reuses the scenario of ``test_baseline_evidence``, with an evaluator that answers
``{"other": 0.55}`` in ``unusable`` mode. The guidance for that outcome is to fix the plugin and
use a new run id, so a repeat is refused on the retained output and executes nothing. Failures and
surface drift remain retryable: see ``test_baseline_evidence``.
"""

from __future__ import annotations

from tests import test_baseline_evidence as evidence
from tests.git_helpers import add_and_commit
from tests.run_start_support import run_branches, stderr_error

scenario = evidence.scenario
Scenario = evidence.Scenario


def _answer_with_an_unusable_metric(scenario: Scenario) -> None:
    evaluator = scenario.plugin.repo / "clo" / "evaluator.py"
    evaluator.write_text(
        evaluator.read_text().replace(
            '{"score": 0.55}', '({"other": 0.55} if mode == "unusable" else {"score": 0.55})'
        )
    )
    add_and_commit("evaluator that can answer without the primary metric", cwd=scenario.plugin.repo)


class TestAnUnusableBaselineIsNotRetried:
    def test_a_repeat_is_refused_on_the_retained_output_and_executes_nothing(
        self, scenario: Scenario
    ) -> None:
        _answer_with_an_unusable_metric(scenario)
        first = scenario.command("unusable")
        retained = scenario.attempts()

        again = scenario.command("ok")

        assert first.exit_code == 0, first.stderr
        assert len(retained) == 1
        assert again.exit_code == evidence.EXIT_REFUSED, again.stdout
        assert stderr_error(again)["code"] == "OUTPUT_CLAIMED"
        assert scenario.attempts() == retained
        assert [e["mode"] for e in scenario.baseline_executions()] == ["unusable"]
        assert run_branches(scenario.plugin) == []

    def test_after_an_earlier_failure_a_repeat_is_refused_and_keeps_both_attempts(
        self, scenario: Scenario
    ) -> None:
        _answer_with_an_unusable_metric(scenario)
        scenario.command("evaluator-fails")
        scenario.command("unusable")
        retained = scenario.attempts()

        again = scenario.command("ok")

        assert again.exit_code == evidence.EXIT_REFUSED, again.stdout
        assert stderr_error(again)["code"] == "OUTPUT_CLAIMED"
        assert set(retained) == {"baseline/attempt-001", "baseline/attempt-002"}
        assert scenario.attempts() == retained
        assert [e["mode"] for e in scenario.baseline_executions()] == [
            "evaluator-fails",
            "unusable",
        ]
