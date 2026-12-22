"""The caller-side additions of the agent contract load from their fixtures into the types.

Design baseline for slice 2 of agent-contract. The new caller shapes live in ``clo.models.caller``
and reuse ``Verification`` and ``RoleUsage`` from ``clo.models.plugin``. No test loaded a caller
fixture before this slice, so only the documents and fragments this slice adds or extends are
loaded here. The assertions state the contract's own invariants independently of the types: what a
count must add up to, which sample a reason belongs to and what must be absent before any work.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from clo.models.caller import (
    AttemptEntry,
    CombinedView,
    ControlConflict,
    ExcludedSample,
    OutstandingJob,
    Readiness,
    SampleSettings,
    SummaryEntry,
)
from clo.models.plugin import RoleUsage, Verification

ROOT = Path(__file__).parent.parent / "docs"
FIXTURES = ROOT / "fixtures" / "caller"
CONTRACT = ROOT / "caller-contract.md"


Document = dict[str, Any]
MAX_EXPLANATION = 500
MIN_SOURCES = 2


def _load(name: str) -> Document:
    document: Document = json.loads((FIXTURES / name).read_text())
    return document


def _events(name: str) -> list[Document]:
    return [json.loads(line) for line in (FIXTURES / name).read_text().splitlines()]


def _validated[T](kind: type[T], value: object) -> T:
    return TypeAdapter(kind).validate_python(value)


def test_an_unprobed_prerequisite_is_shown_as_not_checked_and_does_not_block_submission() -> None:
    document = _load("validate-result-unprobed.json")
    readiness = _validated(list[Readiness], document["effective"]["readiness"])
    statuses = {entry.status for entry in readiness}
    assert statuses == {"satisfied", "not_probed"}
    assert all(entry.code is None for entry in readiness)
    assert document["valid"] is True
    assert document["errors"] == []


def test_an_unsatisfied_prerequisite_is_a_typed_error_matching_its_readiness_entry() -> None:
    document = _load("validate-result-unsatisfied.json")
    readiness = _validated(list[Readiness], document["effective"]["readiness"])
    unsatisfied = [entry for entry in readiness if entry.status == "unsatisfied"]
    assert document["valid"] is False
    assert [entry.code for entry in unsatisfied] == [
        error["code"] for error in document["errors"]
    ]
    assert {error["code"] for error in document["errors"]} <= {
        "MODEL_NOT_CONFIGURED",
        "ENVIRONMENT_MISSING",
        "SERVER_UNAPPROVED",
    }


def test_a_readiness_entry_carries_a_code_exactly_when_it_is_unsatisfied() -> None:
    with pytest.raises(ValidationError):
        Readiness(kind="server", name="example-runtime", status="unsatisfied")
    with pytest.raises(ValidationError):
        Readiness(
            kind="server", name="example-runtime", status="not_probed", code="SERVER_UNAPPROVED"
        )


def test_a_failed_live_readiness_stage_refuses_before_any_work_is_recorded() -> None:
    document = _load("error-readiness-failed.json")
    assert document["code"] == "READINESS_FAILED"
    assert document["category"] == "refusal"
    assert document["stage"] == "readiness"
    assert document["guidance"]
    for absent in ("last_durable", "commit", "try_id", "optimization_id", "counts"):
        assert absent not in document
    failed = _validated(list[Readiness], document["details"]["prerequisites"])
    assert failed and all(entry.status == "unsatisfied" for entry in failed)


def test_a_control_conflict_names_input_prevailing_constraint_and_bounded_reason() -> None:
    document = _load("error-control-conflict.json")
    assert document["code"] == "CONTROL_CONFLICT"
    assert document["category"] == "refusal"
    conflicts = _validated(list[ControlConflict], document["details"]["conflicts"])
    assert conflicts
    for conflict in conflicts:
        assert conflict.input and conflict.prevailing
        assert 0 < len(conflict.explanation) <= MAX_EXPLANATION


@pytest.mark.parametrize(
    "change",
    [{"code": "SEED_IGNORED"}, {"explanation": "x" * (MAX_EXPLANATION + 1)}, {"input": ""}],
)
def test_a_control_conflict_outside_the_closed_set_or_bounds_is_refused(
    change: dict[str, str],
) -> None:
    conflict = {
        "code": "FROZEN_INPUT_PREVAILS",
        "input": "seed",
        "prevailing": "frozen input seed",
        "explanation": "The frozen seed overrides the requested seed.",
    }
    assert ControlConflict.model_validate(conflict).code == "FROZEN_INPUT_PREVAILS"
    with pytest.raises(ValidationError):
        ControlConflict.model_validate({**conflict, **change})


def test_a_change_result_reports_usage_realized_settings_verification_and_attempts() -> None:
    document = _load("result-change.json")
    usage = _validated(list[RoleUsage], document["usage"])
    settings = _validated(list[SampleSettings], document["realized_settings"])
    verification = _validated(list[Verification], document["verification"])
    attempts = _validated(list[AttemptEntry], document["attempt_log"])
    assert {entry.role for entry in usage} >= {"builder", "executor"}
    assert [entry.sample_id for entry in settings] == ["sample-1", "sample-2"]
    for entry in settings:
        assert all(setting.original is not None for setting in entry.settings)
        assert all(setting.submitted is not None for setting in entry.settings)
    assert {item.subject.sample_id for item in verification} == {"sample-1", "sample-2"}
    assert len(attempts) == document["counts"]["attempts"]
    assert len({entry.attempt_id for entry in attempts}) == len(attempts)
    assert attempts[0].origin == "initial"


def test_a_change_record_carries_the_same_per_sample_facts_as_its_result() -> None:
    record = _load("record-change.json")
    result = _load("result-change.json")
    for key in ("usage", "realized_settings", "verification", "attempt_log"):
        assert record[key] == result[key]


def test_a_run_result_excludes_a_contradicted_sample_and_counts_it_apart_from_missing() -> None:
    document = _load("result-run-combined.json")
    verification = _validated(list[Verification], document["verification"])
    excluded = _validated(list[ExcludedSample], document["excluded_samples"])
    summaries = _validated(list[SummaryEntry], document["summaries"])
    _validated(list[RoleUsage], document["usage"])
    _validated(list[SampleSettings], document["realized_settings"])
    contradicted = [item for item in verification if item.state == "contradicted"]
    assert len(contradicted) == 1
    assert [(item.sample_id, item.reason_code) for item in excluded] == [
        (contradicted[0].subject.sample_id, contradicted[0].reason_code)
    ]
    for summary in summaries:
        assert summary.contradicted == 1
        assert summary.verified + summary.incomplete == summary.available
        assert summary.available + summary.missing == summary.total
    sampled = {item.subject.sample_id for item in verification}
    assert document["counts"]["samples_actual"] == len(sampled)


def test_the_combined_view_counts_add_up_across_sources_and_name_the_excluded_sample() -> None:
    document = _load("result-run-combined.json")
    combined = _validated(CombinedView, document["combined"])
    assert combined.sources[0] == "recorded"
    assert len(combined.sources) == len(set(combined.sources)) >= MIN_SOURCES
    for summary in combined.summaries:
        assert {part.source for part in summary.by_source} == set(combined.sources)
        for field in ("total", "available", "missing", "verified", "incomplete", "contradicted"):
            parts = sum(getattr(part, field) for part in summary.by_source)
            assert getattr(summary, field) == parts
    excluded = combined.excluded_samples
    assert len(excluded) == 1
    assert excluded[0].source in combined.sources
    assert excluded[0].sample_id == document["excluded_samples"][0]["sample_id"]


def test_a_batch_entry_carries_usage_settings_and_verification_over_that_batch_only() -> None:
    batches = _load("show-batches.json")["batches"]
    assert batches
    for batch in batches:
        _validated(list[RoleUsage], batch["usage"])
        _validated(list[SampleSettings], batch["realized_settings"])
        verification = _validated(list[Verification], batch["verification"])
        assert {item.subject.execution_id for item in verification} == {batch["execution_id"]}


def test_an_interrupted_operation_shows_its_outstanding_job_everywhere_after_a_restart() -> None:
    terminal = _events("events-interrupted.jsonl")[-1]
    error = _load("error-interrupted.json")
    status = _load("status-outstanding-jobs.json")
    assert terminal["kind"] == "operation_interrupted"
    jobs = _validated(list[OutstandingJob], terminal["payload"]["outstanding_jobs"])
    assert jobs
    assert error["details"]["outstanding_jobs"] == terminal["payload"]["outstanding_jobs"]
    assert status["outstanding_jobs"] == terminal["payload"]["outstanding_jobs"]
    assert status["active"] is False
    assert "run_id" not in status
    assert {job.run_id for job in jobs} == {terminal["run_id"]}


def test_a_job_whose_state_is_unknown_says_so_and_a_job_with_neither_is_refused() -> None:
    base = {
        "run_id": "run-0017",
        "execution_id": "exec-8",
        "attempt_id": "attempt-1",
        "sample_id": "sample-2",
        "server": "example-runtime",
    }
    assert OutstandingJob.model_validate(
        {**base, "uncertainty": "The stream ended before the server answered."}
    ).job is None
    assert OutstandingJob.model_validate({**base, "job": "job-a", "last_state": "running"}).job
    with pytest.raises(ValidationError):
        OutstandingJob.model_validate({**base, "job": "job-a"})


@pytest.mark.parametrize("name", ["status-active.json", "status-dead-run.json"])
def test_status_without_outstanding_jobs_lists_none(name: str) -> None:
    assert _load(name)["outstanding_jobs"] == []


def test_the_effective_controls_show_the_default_re_execution_cap_of_zero() -> None:
    cap = _load("validate-result.json")["effective"]["reexecution_cap"]
    assert isinstance(cap, int) and not isinstance(cap, bool) and cap == 0


@pytest.mark.parametrize(
    "name", ["validate-result-unprobed.json", "validate-result-unsatisfied.json"]
)
def test_a_configured_re_execution_cap_is_a_non_negative_integer(name: str) -> None:
    cap = _load(name)["effective"]["reexecution_cap"]
    assert isinstance(cap, int) and not isinstance(cap, bool) and cap >= 0


@pytest.mark.parametrize("name", ["result-change.json", "record-change.json"])
def test_an_attempt_log_stays_within_the_default_cap_of_zero(name: str) -> None:
    attempts = _validated(list[AttemptEntry], _load(name)["attempt_log"])
    assert sum(entry.origin == "reexecution" for entry in attempts) <= 0


def test_an_unreachable_readiness_probe_is_a_halt_at_the_readiness_stage() -> None:
    document = _load("error-readiness-unreachable.json")
    assert document["code"] == "INFRASTRUCTURE_UNAVAILABLE"
    assert document["category"] == "halt"
    assert document["stage"] == "readiness"
    assert document["disposition"] == "halted"
    for absent in ("last_durable", "commit", "try_id", "optimization_id", "counts"):
        assert absent not in document
    failed = _validated(list[Readiness], document["details"]["prerequisites"])
    assert failed and all(entry.status == "unsatisfied" for entry in failed)


NEW_NAMES = [
    "readiness",
    "not_probed",
    "MODEL_NOT_CONFIGURED",
    "ENVIRONMENT_MISSING",
    "SERVER_UNAPPROVED",
    "READINESS_FAILED",
    "CONTROL_CONFLICT",
    "FROZEN_INPUT_PREVAILS",
    "CONTROL_PREVAILS",
    "RANDOMNESS_NOT_ELIGIBLE",
    "usage",
    "realized_settings",
    "verification",
    "excluded_samples",
    "attempt_log",
    "reexecution_cap",
    "outstanding_jobs",
]


@pytest.mark.parametrize("name", NEW_NAMES)
def test_the_caller_contract_spells_each_new_name(name: str) -> None:
    assert f"`{name}`" in CONTRACT.read_text()


def test_the_re_execution_cap_is_settled_and_not_pending_the_enforcement_spike() -> None:
    rows = [line for line in CONTRACT.read_text().splitlines() if "`reexecution_cap`" in line]
    assert rows and not any("pending E2" in row for row in rows if row.startswith("|"))


def test_the_contract_indexes_every_new_fixture() -> None:
    text = CONTRACT.read_text()
    new = [
        "validate-result-unprobed.json",
        "validate-result-unsatisfied.json",
        "error-readiness-failed.json",
        "error-readiness-unreachable.json",
        "error-control-conflict.json",
        "result-run-combined.json",
        "show-batches.json",
        "events-interrupted.jsonl",
        "error-interrupted.json",
        "status-outstanding-jobs.json",
    ]
    for name in new:
        assert (FIXTURES / name).is_file()
        assert f"`{name}`" in text


def test_no_caller_fixture_carries_a_version_field() -> None:
    def keys(value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {key for item in value.values() for key in keys(item)}
        if isinstance(value, list):
            return {key for item in value for key in keys(item)}
        return set()

    for path in sorted(FIXTURES.iterdir()):
        lines = path.read_text().splitlines() if path.suffix == ".jsonl" else [path.read_text()]
        found = {key for line in lines for key in keys(json.loads(line))}
        assert not {key for key in found if "version" in key.lower()}, path.name
