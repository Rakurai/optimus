"""The caller contract's documents round-trip through the types that carry them (R7).

Each fixture is a worked example in ``docs/fixtures/caller/``. Loading one and dumping it again
must give back the same document, so a key the type drops or invents fails here. The plugin
contract's fixtures are covered in ``tests/test_plugin_contract_types.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "caller"


def _round_trip(model_name: str, fixture: str) -> None:
    from clo.models import caller

    document = json.loads((FIXTURES / fixture).read_text())
    adapter = TypeAdapter(getattr(caller, model_name))
    value = adapter.validate_python(document)
    assert adapter.dump_python(value, mode="json", exclude_none=True) == document


@pytest.mark.parametrize(
    "fixture",
    ["error-change-abandoned.json", "error-target-moved.json", "error-execution-failed.json"],
)
def test_error_documents_round_trip(fixture: str) -> None:
    _round_trip("ErrorDocument", fixture)


@pytest.mark.parametrize("fixture", ["status-active.json", "status-dead-run.json"])
def test_status_documents_round_trip(fixture: str) -> None:
    _round_trip("StatusResult", fixture)


@pytest.mark.parametrize("fixture", ["result-run.json", "result-run-samples.json"])
def test_the_run_result_round_trips(fixture: str) -> None:
    _round_trip("RunResult", fixture)


@pytest.mark.parametrize(
    ("category", "exit_code"),
    [("refusal", 1), ("abandonment", 1), ("halt", 2), ("interruption", 130)],
)
def test_each_error_category_has_the_contracts_exit_code(category: str, exit_code: int) -> None:
    from clo.models.caller import exit_code_for

    assert exit_code_for(category) == exit_code
