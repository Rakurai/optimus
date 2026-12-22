"""The agent-execution additions to the plugin contract load from their fixtures into the types.

Design baseline for slice 1 of agent-contract. Names and placement follow the slice design
handoff: the mode and equipment sit on ``DomainDescription``, and a verification state lives only
on a ``Verification`` record, never on an observation, output record or failure fact.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from clo.models.plugin import (
    AgentVerification,
    CheckContext,
    DomainDescription,
    DomainPlugin,
    ExecutionRequest,
    ExecutionResult,
    FailureFact,
    GuidanceContext,
    HookExecution,
    HostCall,
    Objection,
    Observation,
    ObservationRequest,
    OutputRecord,
    Role,
    RoleUsage,
    Verification,
    VerificationRequest,
)

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "plugin"


def _load(name: str) -> object:
    return json.loads((FIXTURES / name).read_text())


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("description-hook.json", DomainDescription),
        ("description-agent.json", DomainDescription),
        ("host-calls.json", list[HostCall]),
        ("verification-verified.json", Verification),
        ("verification-incomplete.json", Verification),
        ("verification-contradicted.json", Verification),
    ],
)
def test_agent_fixture_loads_and_round_trips(name: str, kind: type) -> None:
    adapter: TypeAdapter[object] = TypeAdapter(kind)
    document = _load(name)
    value = adapter.validate_python(document)
    assert adapter.dump_python(value, mode="json", exclude_unset=True) == document


def test_a_description_without_a_mode_declares_hook_execution() -> None:
    document = {
        "identity": {"plugin": "example", "revision": "3f9a1c2"},
        "surface": ["src/**"],
        "row_kinds": [],
    }
    description = DomainDescription.model_validate(document)
    assert description.execution == "hook"
    assert description.equipment == {}


def test_an_unknown_mode_is_refused() -> None:
    document = {
        "identity": {"plugin": "example", "revision": "3f9a1c2"},
        "surface": [],
        "row_kinds": [],
        "execution": "service",
    }
    with pytest.raises(ValidationError):
        DomainDescription.model_validate(document)


def test_the_hook_fixture_declares_no_equipment() -> None:
    description = DomainDescription.model_validate(_load("description-hook.json"))
    assert description.execution == "hook"
    assert description.equipment == {}


def test_the_agent_fixture_equips_the_executor_and_the_observer() -> None:
    description = DomainDescription.model_validate(_load("description-agent.json"))
    assert description.execution == "agent"
    assert set(description.equipment) == {"executor", "observer"}
    executor = description.equipment["executor"]
    assert executor.skills
    assert executor.environment
    assert executor.instructions
    connection = executor.connections[0]
    assert connection.server
    assert connection.reference
    assert connection.permitted_actions
    assert connection.settings
    assert description.equipment["observer"].instructions


def test_an_unknown_responsibility_is_not_equipped() -> None:
    document = _load("description-agent.json")
    assert isinstance(document, dict)
    equipment = dict(document["equipment"])
    equipment["builder"] = equipment["executor"]
    with pytest.raises(ValidationError):
        DomainDescription.model_validate({**document, "equipment": equipment})


def test_each_verification_state_has_one_fixture() -> None:
    states = {
        name: Verification.model_validate(_load(f"verification-{name}.json")).state
        for name in ("verified", "incomplete", "contradicted")
    }
    assert states == {
        "verified": "verified",
        "incomplete": "incomplete",
        "contradicted": "contradicted",
    }


def test_a_state_that_is_not_verified_carries_a_reason_and_references() -> None:
    verified = Verification.model_validate(_load("verification-verified.json"))
    assert verified.reason_code is None
    for name in ("incomplete", "contradicted"):
        record = Verification.model_validate(_load(f"verification-{name}.json"))
        assert record.reason_code
        assert record.message
        assert record.calls
    contradicted = Verification.model_validate(_load("verification-contradicted.json"))
    assert contradicted.evidence
    assert contradicted.subject.sample_id is not None


def test_an_unknown_verification_state_is_refused() -> None:
    document = _load("verification-verified.json")
    assert isinstance(document, dict)
    with pytest.raises(ValidationError):
        Verification.model_validate({**document, "state": "trusted"})


def test_verification_calls_name_calls_in_the_host_record() -> None:
    host_calls = TypeAdapter(list[HostCall]).validate_python(_load("host-calls.json"))
    recorded = {call.call_id for call in host_calls}
    for name in ("verified", "incomplete", "contradicted"):
        record = Verification.model_validate(_load(f"verification-{name}.json"))
        assert set(record.calls) <= recorded


def test_verification_is_not_a_field_of_availability_or_file_evidence_records() -> None:
    for model in (Observation, OutputRecord, FailureFact):
        assert "verification" not in model.model_fields
        assert "state" not in model.model_fields


def test_a_verification_request_carries_the_assignment_result_and_host_record() -> None:
    request = ExecutionRequest.model_validate(_load("execution-request.json"))
    body = request.model_dump(exclude={"environment"})
    calls = TypeAdapter(list[HostCall]).validate_python(_load("host-calls.json"))
    verification = VerificationRequest.model_validate(
        {
            "request": body,
            "result": _load("execution-result.json"),
            "calls": [call.model_dump(mode="json") for call in calls],
        }
    )
    assert not hasattr(verification.request, "environment")
    assert verification.environment == {}
    assert isinstance(verification.result, ExecutionResult)
    assert verification.calls == calls


def test_role_usage_marks_missing_data_explicitly_and_covers_each_agent_role() -> None:
    usage = RoleUsage(role="executor", model="model-a", elapsed_seconds=1.5)
    assert usage.input_tokens is None
    assert usage.output_tokens is None
    assert usage.cost is None
    for role in ("proposer", "builder", "evaluator", "executor", "observer", "readiness"):
        RoleUsage(role=role, model=None, elapsed_seconds=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RoleUsage(role="analyst", model=None, elapsed_seconds=0.0)  # type: ignore[arg-type]


class _Core:
    def describe(self) -> DomainDescription:
        raise NotImplementedError

    def guidance(self, role: Role, context: GuidanceContext) -> str:
        return ""

    def check(self, diff: str, context: CheckContext) -> Sequence[Objection]:
        return []


class _Hook(_Core):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        return ExecutionResult()

    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        return []


class _Agent(_Core):
    def verify(self, request: VerificationRequest) -> Sequence[Verification]:
        return []


def test_an_agent_plugin_need_not_define_execute_or_observe() -> None:
    plugin: DomainPlugin = _Agent()
    assert isinstance(plugin, DomainPlugin)
    assert isinstance(_Agent(), AgentVerification)
    assert not isinstance(_Agent(), HookExecution)


def test_a_hook_plugin_defines_execute_and_observe() -> None:
    plugin: DomainPlugin = _Hook()
    assert isinstance(plugin, DomainPlugin)
    assert isinstance(_Hook(), HookExecution)
    assert not isinstance(_Hook(), AgentVerification)
    assert not isinstance(_Core(), HookExecution)
