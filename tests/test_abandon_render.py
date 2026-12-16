from __future__ import annotations

from clo.cli.abandon_render import format_detail
from clo.models.abandon_envelope import ProposerCheckBurnoutPayload
from clo.models.experiment import ExperimentRecord


def _abandoned(envelope: ProposerCheckBurnoutPayload) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id="exp-001",
        outcome="abandoned",
        hypothesis="",
        change_description="",
        primary_metric="score",
        primary_before=0.5,
        abandon_envelope=envelope,
    )


class TestCheckBurnoutDetail:
    def test_without_recorded_objections_only_the_attempts_are_reported(self) -> None:
        record = _abandoned(ProposerCheckBurnoutPayload(proposer_attempts=3))

        assert format_detail(record) == "3 proposer attempt(s)"

    def test_recorded_objection_counts_are_reported_by_severity(self) -> None:
        envelope = ProposerCheckBurnoutPayload(
            proposer_attempts=3, objection_counts={"high": 2, "low": 1}
        )

        assert format_detail(_abandoned(envelope)) == (
            "3 proposer attempt(s), 3 objection(s) (2 high, 1 low)"
        )
