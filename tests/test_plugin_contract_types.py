"""Examples a plugin author consumes and returns."""

from pathlib import Path

import pytest
from pydantic import TypeAdapter

from clo.models import plugin

FIXTURES = Path(__file__).parents[1] / "docs/fixtures/plugin"


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("description-hook", plugin.DomainDescription),
        ("description-agent", plugin.DomainDescription),
        ("execution-request", plugin.ExecutionRequest),
        ("execution-result", plugin.ExecutionResult),
        ("observation-request", plugin.ObservationRequest),
        ("failure-candidate", plugin.FailureFact),
        ("failure-infrastructure", plugin.FailureFact),
        ("observations", list[plugin.Observation]),
        ("judgments", list[plugin.Observation]),
        ("run-question", plugin.Question),
        ("check-context", plugin.CheckContext),
        ("objections", list[plugin.Objection]),
        ("progress", plugin.ProgressEvent),
    ],
)
def test_fixture_loads(name: str, kind: type) -> None:
    TypeAdapter(kind).validate_json((FIXTURES / f"{name}.json").read_bytes())


def test_measurement_and_judgment_are_distinct() -> None:
    description = plugin.DomainDescription.model_validate_json(
        (FIXTURES / "description-agent.json").read_bytes()
    )
    rows = TypeAdapter(dict[str, list[plugin.RowKind | plugin.Measurement]]).validate_json(
        (FIXTURES / "row-kinds.json").read_bytes()
    )
    assert description.row_kinds == rows["row_kinds"]
    assert description.measurements == rows["measurements"]
    assert description.equipment["builder"].skills == ["convert-export"]
    assert description.row_kinds[0].measurement == "width"
    assert description.row_kinds[1].source == "vlm"
