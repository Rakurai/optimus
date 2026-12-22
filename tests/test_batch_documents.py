"""The batch, combined-view and run-event documents round-trip through the types that carry them.

Each fixture is a worked example in ``docs/fixtures/caller/``. Loading one and dumping it again
must give back the same document, so a key the type drops or invents fails here.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import TypeAdapter

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "caller"


def _round_trip(model_name: str, document: object) -> None:
    from clo.models import caller

    adapter = TypeAdapter(getattr(caller, model_name))
    value = adapter.validate_python(document)
    assert adapter.dump_python(value, mode="json", exclude_none=True) == document


def test_a_run_result_with_a_combined_view_round_trips() -> None:
    _round_trip("RunResult", json.loads((FIXTURES / "result-run-combined.json").read_text()))


def test_a_show_result_with_batches_and_a_combined_view_round_trips() -> None:
    _round_trip("BatchesResult", json.loads((FIXTURES / "result-show-batches.json").read_text()))


def test_every_line_of_a_run_event_file_round_trips() -> None:
    lines = (FIXTURES / "events-run.jsonl").read_text().splitlines()
    assert lines
    for line in lines:
        _round_trip("EventLine", json.loads(line))
