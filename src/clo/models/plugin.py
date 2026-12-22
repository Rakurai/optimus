"""The plugin interface: the types and protocols that ``docs/plugin-contract.md`` spells.

This module holds shape only. Nothing here calls a plugin, enforces a rule the contract states in
prose, or reads a rubric. The contract owns the meaning of every member, and where it spells a key
this module uses that key. Keys and type names the contract leaves unspelled are marked below.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, JsonValue

Role = Literal["proposer", "builder", "evaluator"]
AnswerType = Literal["boolean", "integer", "float", "text"]
QuestionSource = Literal["run", "vlm"]
SubjectScope = Literal["execution", "sample", "output"]
Operation = Literal["change", "optimize"]
Availability = Literal["available", "unavailable"]
Responsibility = Literal["candidate", "infrastructure"]
FailureKind = Literal[
    "invalid_candidate",
    "execution_error",
    "no_usable_output",
    "partial_output",
    "service_unavailable",
    "authentication_failed",
    "resource_exhausted",
    "limit_exceeded",
]
ProgressKind = Literal["sample", "output", "observation"]
InputKind = Literal["file", "directory"]
Sampling = Literal["seeded", "single_realization"]
ExecutionMode = Literal["hook", "agent"]
EquippedRole = Literal["executor", "observer"]
VerificationState = Literal["verified", "incomplete", "contradicted"]
UsageRole = Literal["proposer", "builder", "evaluator", "executor", "observer", "readiness"]

AnswerValue = bool | int | float | str
"""One observed value. ``False``, ``0`` and the empty string are values like any other."""

Settings = dict[str, JsonValue]


class _Shape(BaseModel):
    """Base for every contract type: immutable, and no key the contract does not declare."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Bounds(_Shape):
    min: int | float | None = None
    max: int | float | None = None


class EvidenceReference(_Shape):
    path: str
    media_type: str
    digest: str


class Subject(_Shape):
    execution_id: str
    sample_id: str | None = None
    output_id: str | None = None


class Question(_Shape):
    question_id: str
    text: str
    answer_type: AnswerType
    source: QuestionSource
    subject_scope: SubjectScope
    measurement: str | None = None
    units: str | None = None
    bounds: Bounds | None = None
    allowed_values: list[AnswerValue] | None = None
    kind_id: str | None = None


class Parameter(_Shape):
    name: str
    type: AnswerType
    bounds: Bounds | None = None
    allowed_values: list[AnswerValue] | None = None
    units: str | None = None


class RowKind(_Shape):
    kind_id: str
    label: str
    answer_type: AnswerType
    source: QuestionSource
    subject_scope: SubjectScope
    measurement: str | None = None
    parameters: list[Parameter] | None = None
    bounds: Bounds | None = None
    allowed_values: list[AnswerValue] | None = None
    units: str | None = None


class Measurement(_Shape):
    measurement_id: str
    label: str


class Identity(_Shape):
    """Package name and source commit or installed revision. Key names are not spelled in the
    contract; they follow the provenance spelling."""

    plugin: str
    revision: str


class InputDeclaration(_Shape):
    """One accepted input. The contract lists the members without spelling the keys."""

    name: str
    kind: InputKind
    destination: str
    media_types: list[str]
    required: bool


class EnvironmentDeclaration(_Shape):
    """One variable a plugin reads. The contract lists the members without spelling the keys."""

    name: str
    required: bool
    hooks: list[str]
    secret: bool


class DomainDescription(_Shape):
    """What ``describe`` returns. ``configuration`` and ``execution_controls`` stay opaque
    because the contract defers their declarations to the published schema."""

    identity: Identity
    surface: list[str]
    inputs: list[InputDeclaration] = []
    environment: list[EnvironmentDeclaration] = []
    configuration: list[JsonValue] = []
    row_kinds: list[RowKind]
    measurements: list[Measurement] = []
    execution_controls: list[JsonValue] = []
    sampling: Sampling | None = None
    reuse: Literal[True] | None = None
    execution: ExecutionMode = "hook"
    equipment: dict[EquippedRole, Equipment] = {}


class OutputRecord(_Shape):
    output_id: str
    sample_id: str
    media_type: str
    evidence: EvidenceReference
    content_digest: str | None = None
    measurement_context: str | None = None


class SampleRecord(_Shape):
    sample_id: str
    index: int
    realized_inputs: dict[str, JsonValue] = {}


class FailureFact(_Shape):
    responsibility: Responsibility
    kind: FailureKind
    message: str
    diagnostic: str | None = None
    subject: Subject | None = None
    evidence: EvidenceReference | None = None


class EarlierAnswer(_Shape):
    content_digest: str
    question_id: str
    measurement_context: str
    answer: AnswerValue
    source_identity: str


class Provenance(_Shape):
    plugin: str
    revision: str
    measurement: str | None = None
    settings: Settings
    evidence: list[EvidenceReference]


class Observation(_Shape):
    subject: Subject
    question_id: str
    source: QuestionSource
    availability: Availability
    value: AnswerValue | None = None
    reason: str | None = None
    output: OutputRecord | None = None
    reused_from: str | None = None
    provenance: Provenance


class _ExecutionRequestFields(_Shape):
    """The members an execution request shares with the request ``observe`` receives."""

    project_dir: Path
    evidence_dir: Path
    execution_id: str
    attempt_id: str
    rubric: list[Question]
    inputs: dict[str, Path] = {}
    first_sample_index: int
    count: int
    earlier_answers: list[EarlierAnswer] = []
    settings: Settings = {}
    deadline_seconds: float


class ObservedExecutionRequest(_ExecutionRequestFields):
    """The execution request without its ``environment``, which ``ObservationRequest.request``
    holds because ``observe`` never receives ``execute``'s variables. A sibling of
    ``ExecutionRequest``, not a base, so an ``ExecutionRequest`` cannot be passed in its place.
    The contract gives it no name."""


class ExecutionRequest(_ExecutionRequestFields):
    environment: dict[str, str] = {}


class ExecutionResult(_Shape):
    samples: list[SampleRecord] = []
    outputs: list[OutputRecord] = []
    sampling_limitation: Literal["single_realization"] | None = None
    failures: list[FailureFact] = []


class ProgressEvent(_Shape):
    kind: ProgressKind
    execution_id: str
    sample_id: str | None = None
    output_id: str | None = None
    output: OutputRecord | None = None
    observation: Observation | None = None


class ObservationRequest(_Shape):
    request: ObservedExecutionRequest
    result: ExecutionResult
    questions: list[Question]
    environment: dict[str, str] = {}


class AnalysisRequest(_Shape):
    output: OutputRecord
    path: Path
    questions: list[Question] = []
    earlier_answers: list[EarlierAnswer] = []
    deadline_seconds: float
    environment: dict[str, str] = {}


class AnalysisResult(_Shape):
    observations: list[Observation] = []
    commentary: str | None = None


class GuidanceContext(_Shape):
    project_dir: Path
    settings: Settings = {}
    environment: dict[str, str] = {}
    operation: Operation


class CheckContext(_Shape):
    project_dir: Path
    parent_dir: Path
    settings: Settings = {}
    environment: dict[str, str] = {}


class Objection(_Shape):
    message: str
    path: str | None = None


class Choice(_Shape):
    id: str
    label: str


class Unavailable(_Shape):
    id: str
    reason: str


class ResourceCatalog(_Shape):
    choices: list[Choice] = []
    unavailable: list[Unavailable] = []


class ToolConnection(_Shape):
    """One tool server a plugin equips a role with. ``permitted_actions`` values are opaque
    strings: the grant vocabulary is pending and is not spelled here."""

    server: str
    reference: str
    permitted_actions: list[str]
    settings: Settings = {}


class Equipment(_Shape):
    """What a plugin supplies to one agent-run responsibility. ``environment`` lists names only."""

    skills: list[str] = []
    connections: list[ToolConnection] = []
    environment: list[str] = []
    instructions: str | None = None


class Verification(_Shape):
    """A verification record, scoped by ``subject``. The state is deliberately not a field of
    ``Observation``, ``OutputRecord``, ``FailureFact``, ``EvidenceReference`` or
    ``ExecutionResult``, so it stays separate from availability, outcome and file evidence."""

    subject: Subject
    state: VerificationState
    reason_code: str | None = None
    message: str | None = None
    evidence: list[EvidenceReference] = []
    calls: list[str] = []


class HostCall(_Shape):
    """One entry of the host call record. Optimus writes it; a plugin only reads it."""

    call_id: str
    at: str
    server: str
    tool: str
    arguments: dict[str, JsonValue]
    response: JsonValue
    sample_id: str | None = None


class VerificationRequest(_Shape):
    request: ObservedExecutionRequest
    result: ExecutionResult
    calls: list[HostCall]
    environment: dict[str, str] = {}


class RoleUsage(_Shape):
    """Usage of one role. ``None`` states missing data explicitly."""

    role: UsageRole
    model: str | None
    elapsed_seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: float | None = None


@runtime_checkable
class DomainPlugin(Protocol):
    def describe(self) -> DomainDescription: ...
    def guidance(self, role: Role, context: GuidanceContext) -> str: ...
    def check(self, diff: str, context: CheckContext) -> Sequence[Objection]: ...


@runtime_checkable
class HookExecution(Protocol):
    """Required of a plugin that declares ``hook`` execution."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...
    def observe(self, request: ObservationRequest) -> Sequence[Observation]: ...


@runtime_checkable
class AgentVerification(Protocol):
    """Required of a plugin that declares ``agent`` execution: the small deterministic check that
    compares the host call record with the assignment and retained evidence."""

    def verify(self, request: VerificationRequest) -> Sequence[Verification]: ...


@runtime_checkable
class OptionalHooks(Protocol):
    def discover(self, topic: str, environment: Mapping[str, str]) -> ResourceCatalog: ...
    def extend_guidance(self, role: Role, context: GuidanceContext) -> str: ...
    def execute_incrementally(
        self, request: ExecutionRequest, on_event: Callable[[ProgressEvent], None]
    ) -> ExecutionResult: ...
    def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...
    def cancel(self, execution_id: str, environment: Mapping[str, str]) -> None: ...
