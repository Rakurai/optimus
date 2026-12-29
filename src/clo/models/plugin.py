"""Domain plugin exchange defined in docs/plugin-contract.md."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, JsonValue

Role = Literal["proposer", "builder", "evaluator", "executor", "observer"]
AnswerType = Literal["boolean", "integer", "float", "text"]
QuestionSource = Literal["run", "vlm"]
SubjectScope = Literal["execution", "sample", "output"]
Operation = Literal["change", "optimize", "run"]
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
AnswerValue = bool | int | float | str
"""One observed value. ``False``, ``0`` and the empty string are values like any other."""

Settings = dict[str, JsonValue]


class _Shape(BaseModel):
    """Base for every contract type: immutable, and no key the contract does not declare."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Bounds(_Shape):
    min: int | float | None = None
    max: int | float | None = None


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
    plugin: str
    revision: str


class InputDeclaration(_Shape):
    name: str
    kind: InputKind
    multiple: bool = False
    destination: str | None = None
    media_types: list[str]
    required: bool


class DomainDescription(_Shape):
    """What a plugin declares. ``environment`` lists only the variables the plugin cannot work
    without; a plugin that has a default for a variable reads it itself and omits it."""

    identity: Identity
    artifact: str
    import_paths: list[str] | None = None
    surface: list[str]
    inputs: list[InputDeclaration] = []
    environment: list[str] = []
    configuration: Settings = {}
    row_kinds: list[RowKind]
    measurements: list[Measurement] = []
    execution_controls: Settings = {}
    sampling: Sampling | None = None
    execution: ExecutionMode = "hook"
    equipment: dict[Role, Equipment] = {}


class OutputRecord(_Shape):
    output_id: str
    sample_id: str
    media_type: str
    path: str


class SampleRecord(_Shape):
    sample_id: str
    index: int
    settings: Settings = {}


class FailureFact(_Shape):
    responsibility: Responsibility
    kind: FailureKind
    message: str
    diagnostic: str | None = None
    subject: Subject | None = None


class Provenance(_Shape):
    plugin: str
    revision: str
    measurement: str | None = None
    settings: Settings


class Observation(_Shape):
    subject: Subject
    question_id: str
    source: QuestionSource
    availability: Availability
    value: AnswerValue | None = None
    reason: str | None = None
    provenance: Provenance


class ExecutionRequest(_Shape):
    project_dir: Path
    output_dir: Path
    execution_id: str
    attempt_id: str
    rubric: list[Question]
    inputs: dict[str, Path | list[Path]] = {}
    first_sample_index: int
    count: int
    settings: Settings = {}
    deadline_seconds: float


class ExecutionResult(_Shape):
    realized: int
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
    request: ExecutionRequest
    result: ExecutionResult
    questions: list[Question]


class AnalysisRequest(_Shape):
    output: OutputRecord
    path: Path
    questions: list[Question] = []
    deadline_seconds: float


class AnalysisResult(_Shape):
    observations: list[Observation] = []
    commentary: str | None = None


class GuidanceContext(_Shape):
    project_dir: Path
    inputs: dict[str, Path | list[Path]] = {}
    settings: Settings = {}
    operation: Operation


class CheckContext(_Shape):
    project_dir: Path
    parent_dir: Path
    settings: Settings = {}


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
    """One tool server for a role. ``settings`` is the MCP server configuration the Claude
    Agent SDK accepts (``command``, ``args``, ``env``), passed through unchanged under the name
    in ``server``. ``reference`` identifies the server in records."""

    server: str
    reference: str
    settings: Settings = {}


class Equipment(_Shape):
    """What a plugin gives one role. Each ``skills`` entry is the absolute path of a skill
    directory the plugin supplies."""

    skills: list[str] = []
    connections: list[ToolConnection] = []
    instructions: str | None = None


class RoleUsage(_Shape):
    """Usage of one role. ``None`` states missing data explicitly."""

    role: Role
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
    def observe(self, request: ObservationRequest) -> Sequence[Observation]: ...


@runtime_checkable
class HookExecution(Protocol):
    """Required of a plugin that declares ``hook`` execution."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


@runtime_checkable
class OptionalHooks(Protocol):
    def discover(self, topic: str) -> ResourceCatalog: ...
    def extend_guidance(self, role: Role, context: GuidanceContext) -> str: ...
    def execute_incrementally(
        self, request: ExecutionRequest, on_event: Callable[[ProgressEvent], None]
    ) -> ExecutionResult: ...
    def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...
    def cancel(self, execution_id: str) -> None: ...
