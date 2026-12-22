"""The plugin contract's fixtures load into the plugin interface types, and nothing is dropped."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from clo.models.plugin import (
    AnalysisRequest,
    AnalysisResult,
    CheckContext,
    DomainDescription,
    DomainPlugin,
    EvidenceReference,
    ExecutionRequest,
    ExecutionResult,
    FailureFact,
    GuidanceContext,
    Measurement,
    Objection,
    Observation,
    ObservationRequest,
    OptionalHooks,
    ProgressEvent,
    Question,
    ResourceCatalog,
    Role,
    RowKind,
)

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "plugin"


def _load(name: str) -> object:
    return json.loads((FIXTURES / name).read_text())


def _round_trip(adapter: TypeAdapter[object], name: str) -> None:
    document = _load(name)
    value = adapter.validate_python(document)
    assert adapter.dump_python(value, mode="json", exclude_none=True) == document


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("evidence-reference.json", EvidenceReference),
        ("execution-request.json", ExecutionRequest),
        ("execution-result.json", ExecutionResult),
        ("failure-candidate.json", FailureFact),
        ("failure-infrastructure.json", FailureFact),
        ("observations.json", list[Observation]),
        ("run-question.json", Question),
    ],
)
def test_fixture_loads_and_round_trips(name: str, kind: type) -> None:
    _round_trip(TypeAdapter(kind), name)


def test_row_kinds_fixture_loads_and_round_trips() -> None:
    document = _load("row-kinds.json")
    assert isinstance(document, dict)
    for key, kind in (("row_kinds", list[RowKind]), ("measurements", list[Measurement])):
        adapter = TypeAdapter(kind)
        assert adapter.dump_python(
            adapter.validate_python(document[key]), mode="json", exclude_none=True
        ) == document[key]


def test_falsy_answers_keep_their_types() -> None:
    answers = {o.question_id: o.value for o in _observations() if o.availability == "available"}
    assert answers["q-warning-count"] == 0
    assert type(answers["q-warning-count"]) is int
    assert answers["q-subject-present"] is False
    assert answers["q-caption"] == ""


def test_observation_request_carries_no_execution_environment() -> None:
    request = ExecutionRequest.model_validate(_load("execution-request.json"))
    body = request.model_dump(exclude={"environment"})
    observation = ObservationRequest.model_validate(
        {"request": body, "result": _load("execution-result.json"), "questions": []}
    )
    assert not hasattr(observation.request, "environment")
    with pytest.raises(ValidationError):
        ObservationRequest.model_validate(
            {
                "request": request.model_dump(),
                "result": _load("execution-result.json"),
                "questions": [],
            }
        )


def test_an_undeclared_key_is_refused() -> None:
    document = _load("failure-candidate.json")
    assert isinstance(document, dict)
    with pytest.raises(ValidationError):
        FailureFact.model_validate({**document, "score": 1})


def test_types_are_immutable() -> None:
    question = Question.model_validate(_load("run-question.json"))
    with pytest.raises(ValidationError):
        question.text = "changed"


def test_observation_request_refuses_an_execution_request_instance() -> None:
    request = ExecutionRequest.model_validate(_load("execution-request.json"))
    result = ExecutionResult.model_validate(_load("execution-result.json"))
    with pytest.raises(ValidationError):
        ObservationRequest(request=request, result=result, questions=[])  # type: ignore[arg-type]


class _Required:
    def describe(self) -> DomainDescription:
        raise NotImplementedError

    def guidance(self, role: Role, context: GuidanceContext) -> str:
        return ""

    def check(self, diff: str, context: CheckContext) -> Sequence[Objection]:
        return []

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        return ExecutionResult()

    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        return []


class _Optional:
    def discover(self, topic: str, environment: Mapping[str, str]) -> ResourceCatalog:
        return ResourceCatalog()

    def extend_guidance(self, role: Role, context: GuidanceContext) -> str:
        return ""

    def execute_incrementally(
        self, request: ExecutionRequest, on_event: Callable[[ProgressEvent], None]
    ) -> ExecutionResult:
        return ExecutionResult()

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        return AnalysisResult()

    def cancel(self, execution_id: str, environment: Mapping[str, str]) -> None:
        return None


def test_a_class_with_the_required_methods_is_a_domain_plugin() -> None:
    plugin: DomainPlugin = _Required()
    assert isinstance(plugin, DomainPlugin)
    assert not isinstance(_Optional(), DomainPlugin)


def test_an_optional_hook_is_declared_by_its_presence() -> None:
    assert isinstance(_Optional(), OptionalHooks)
    assert not isinstance(_Required(), OptionalHooks)


def _observations() -> list[Observation]:
    return TypeAdapter(list[Observation]).validate_python(_load("observations.json"))


def test_every_exported_model_forbids_extra_keys() -> None:
    from clo.models import plugin

    models = [
        value
        for value in vars(plugin).values()
        if isinstance(value, type) and issubclass(value, BaseModel) and value is not BaseModel
    ]
    assert models
    assert all(model.model_config.get("extra") == "forbid" for model in models)
