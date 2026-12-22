"""The caller fixture of a run that survived failures matches what ``clo run`` writes (issue 324, R3).

``result-run-failures.json`` is the worked example of a non-empty ``failures`` list. Its warnings
repeat each fact as ``<responsibility>: <message>`` in the same order, and the document round
trips through ``RunResult``.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import TypeAdapter

from clo.models.caller import RunResult

FIXTURE = Path(__file__).parent.parent / "docs" / "fixtures" / "caller" / "result-run-failures.json"


def test_the_failures_fixture_round_trips_and_shows_a_fact_with_every_optional_key() -> None:
    document = json.loads(FIXTURE.read_text())

    adapter = TypeAdapter(RunResult)
    value = adapter.validate_python(document)

    assert adapter.dump_python(value, mode="json", exclude_none=True) == document
    assert document["failures"]
    assert any({"diagnostic", "subject", "evidence"} <= set(f) for f in document["failures"])


def test_the_failures_fixture_warns_once_per_fact_in_the_same_order() -> None:
    document = json.loads(FIXTURE.read_text())

    expected = [f"{f['responsibility']}: {f['message']}" for f in document["failures"]]

    assert document["warnings"] == expected
