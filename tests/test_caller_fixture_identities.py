"""The caller fixtures tell one story about their identities, and show the new keys (issue 324, R10).

``docs/caller-contract.md`` says the fixtures agree on identities. A test author reads the fixtures
side by side, so an identity that means two things sends them to the wrong file. Every fixture of a
run result, a batch listing, a run error and a run event file that exists is read, and each identity
must name one thing. The shape tests pin the keys R1, R7, R8 and R9 add to the fixtures.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "caller"
RESULTS = (
    "result-run.json",
    "result-run-samples.json",
    "result-run-rubric.json",
    "result-run-combined.json",
    "result-run-failures.json",
)
LISTINGS = ("result-show-batches.json",)
ERRORS = ("error-execution-failed.json",)
EVENTS = ("events-run.jsonl", "events-run-at-commit.jsonl", "events-run-abandoned.jsonl")


def _json(name: str) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return document


def _lines(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (FIXTURES / name).read_text().splitlines()]


def _present(names: tuple[str, ...]) -> list[str]:
    return [name for name in names if (FIXTURES / name).exists()]


class _Meanings:
    """What each identity has been taken to mean, by the file that said it."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    def say(self, kind: str, identity: str, aspect: str, value: object, where: str) -> None:
        self._seen[(kind, identity)][aspect].add(f"{json.dumps(value, sort_keys=True)} ({where})")

    def conflicts(self) -> list[str]:
        return [
            f"{kind} {identity}: {aspect} is {sorted(values)}"
            for (kind, identity), aspects in sorted(self._seen.items())
            for aspect, values in sorted(aspects.items())
            if len({v.rsplit(" (", 1)[0] for v in values}) > 1
        ]


def _outputs(meanings: _Meanings, execution_id: str, outputs: list[dict[str, Any]], where: str) -> None:
    for output in outputs:
        key = f"{execution_id}/{output['sample_id']}/{output['output_id']}"
        meanings.say("output", key, "record", output, where)


def _read_all() -> _Meanings:
    meanings = _Meanings()
    for name in _present(RESULTS):
        result = _json(name)
        run_id, execution_id, batch_id = result["run_id"], result["execution_id"], result["batch_id"]
        meanings.say("run", run_id, "disposition", result["disposition"], name)
        meanings.say("run", run_id, "pinned_revision", result["pinned_revision"], name)
        meanings.say("run", run_id, "execution", execution_id, name)
        meanings.say("run", run_id, "batch", batch_id, name)
        meanings.say("execution", execution_id, "run", run_id, name)
        meanings.say("batch", batch_id, "execution", execution_id, name)
        meanings.say("batch", batch_id, "at", result["at"], name)
        meanings.say("batch", batch_id, "outputs", result["outputs"], name)
        meanings.say("batch", batch_id, "observations", result["observations"], name)
        meanings.say("batch", batch_id, "summaries", result["summaries"], name)
        meanings.say("batch", batch_id, "sampling_limitation", result.get("sampling_limitation"), name)
        counts = result["counts"]
        meanings.say(
            "batch",
            batch_id,
            "counts",
            {k: counts[k] for k in ("samples_requested", "samples_actual", "completed")},
            name,
        )
        _outputs(meanings, execution_id, result["outputs"], name)
        for output in result["outputs"]:
            meanings.say("sample", f"{result['at']}/{output['sample_id']}", "execution", execution_id, name)
    for name in _present(LISTINGS):
        for entry in _json(name)["batches"]:
            batch_id, execution_id = entry["batch_id"], entry["execution_id"]
            meanings.say("batch", batch_id, "execution", execution_id, name)
            meanings.say("batch", batch_id, "at", entry["at"], name)
            meanings.say("batch", batch_id, "outputs", entry["outputs"], name)
            meanings.say("batch", batch_id, "observations", entry["observations"], name)
            meanings.say("batch", batch_id, "summaries", entry["summaries"], name)
            meanings.say(
                "batch", batch_id, "sampling_limitation", entry.get("sampling_limitation"), name
            )
            counts = entry["counts"]
            meanings.say(
                "batch",
                batch_id,
                "counts",
                {k: counts.get(k) for k in ("samples_requested", "samples_actual", "completed")},
                name,
            )
            _outputs(meanings, execution_id, entry["outputs"], name)
            for output in entry["outputs"]:
                meanings.say(
                    "sample", f"{entry['at']}/{output['sample_id']}", "execution", execution_id, name
                )
    for name in _present(ERRORS):
        failure = _json(name)
        run_id = failure["run_id"]
        meanings.say("run", run_id, "disposition", failure["disposition"], name)
        meanings.say("run", run_id, "pinned_revision", failure["pinned_revision"], name)
        for fact in failure.get("details", {}).get("failures", []):
            execution_id = fact.get("subject", {}).get("execution_id")
            if execution_id is not None:
                meanings.say("execution", execution_id, "run", run_id, name)
                meanings.say("run", run_id, "execution", execution_id, name)
    for name in _present(EVENTS):
        for line in _lines(name):
            run_id = line["run_id"]
            if "execution_id" in line:
                meanings.say("execution", line["execution_id"], "run", run_id, name)
                meanings.say("run", run_id, "execution", line["execution_id"], name)
            if line["kind"] == "operation_started":
                meanings.say(
                    "run", run_id, "pinned_revision", line["payload"]["pinned_revision"], name
                )
            if line["kind"] == "operation_finished":
                meanings.say("run", run_id, "disposition", line["payload"]["disposition"], name)
            if line["kind"] == "output_available":
                _outputs(
                    meanings, line["execution_id"], [line["payload"]["output"]], name
                )
    return meanings


def test_every_identity_means_one_thing_across_the_run_fixtures() -> None:
    assert _read_all().conflicts() == []


def test_the_run_fixtures_include_a_failures_example_and_both_event_variants() -> None:
    present = set(_present(RESULTS + EVENTS))

    assert {"result-run-failures.json", "events-run-at-commit.jsonl"} <= present
    assert "events-run-abandoned.jsonl" in present


def test_every_listed_batch_reports_completed_and_failures_and_the_listing_its_warnings() -> None:
    listing = _json("result-show-batches.json")

    assert listing["warnings"] == []
    assert listing["batches"]
    for entry in listing["batches"]:
        assert isinstance(entry["counts"]["completed"], int)
        assert isinstance(entry["failures"], list)


def test_the_run_started_event_names_its_revision() -> None:
    started = _lines("events-run.jsonl")[0]["payload"]

    assert started["at"] == started["pinned_revision"]


def test_a_run_at_a_commit_shows_its_revision_and_no_branch_in_events_and_status() -> None:
    from clo.models.caller import EventLine, StatusResult

    lines = _lines("events-run-at-commit.jsonl")
    status = _json("status-active-run-at-commit.json")
    started = lines[0]["payload"]

    for line in lines:
        TypeAdapter(EventLine).validate_python(line)
    assert lines[0]["kind"] == "operation_started"
    assert started["at"] == started["pinned_revision"]
    assert "branch" not in started
    value = TypeAdapter(StatusResult).validate_python(status)
    assert TypeAdapter(StatusResult).dump_python(value, mode="json", exclude_none=True) == status
    assert status["kind"] == "run"
    assert "branch" not in status
    assert (status["run_id"], status["at"], status["pinned_revision"], status["events_file"]) == (
        lines[0]["run_id"],
        started["at"],
        started["pinned_revision"],
        started["events_file"],
    )


def test_an_abandoned_run_stream_ends_as_its_error_document_says() -> None:
    from clo.models.caller import EventLine

    lines = _lines("events-run-abandoned.jsonl")
    failure = _json("error-execution-failed.json")

    for line in lines:
        TypeAdapter(EventLine).validate_python(line)
    last = lines[-1]
    assert last["kind"] == "operation_finished"
    assert last["run_id"] == failure["run_id"]
    assert last["payload"] == {
        "disposition": "abandoned",
        "code": failure["code"],
        "message": failure["message"],
        "failures": failure["details"]["failures"],
    }
    assert lines[0]["payload"]["pinned_revision"] == failure["pinned_revision"]


@pytest.mark.parametrize("name", EVENTS)
def test_every_event_fixture_numbers_its_lines_from_one_and_ends_on_a_terminal_line(
    name: str,
) -> None:
    lines = _lines(name)

    assert [line["sequence"] for line in lines] == list(range(1, len(lines) + 1))
    assert lines[-1]["kind"] in {"operation_finished", "operation_halted", "operation_interrupted"}
