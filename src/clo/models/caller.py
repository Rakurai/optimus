"""Wire shapes for the Optimus CLI. Field semantics live in docs/caller-contract.md."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, NonNegativeInt, PositiveInt

from clo.models.plugin import (
    AnswerValue,
    Identity,
    InputDeclaration,
    Question,
    RoleUsage,
    RowKind,
    Settings,
    _Shape,
)

State = Literal["running", "finished", "failed", "stopped"]
Phase = Literal["proposing", "building", "checking", "executing", "scoring", "recording"]
Verdict = Literal["met", "unmet", "inconclusive"]
Action = Literal[
    "start", "branch", "change", "explore", "integrate", "run", "apply", "stop", "discard"
]
Comparator = Literal["lt", "le", "gt", "ge", "eq", "ne"]


class StartRequest(_Shape):
    folder: str
    name: str
    plugin: str
    initial_artifact: str | None = None


class HistoryRequest(_Shape):
    branch: str
    page: PositiveInt = 1


class ShowRequest(_Shape):
    id: str


class BranchRequest(_Shape):
    iteration: str
    name: str


class RunRequest(_Shape):
    iteration: str
    count: PositiveInt


class ApplyRequest(_Shape):
    exploration: str
    iteration: str


class DiscardBranch(_Shape):
    branch: str


class DiscardExploration(_Shape):
    exploration: str


DiscardRequest = DiscardBranch | DiscardExploration


class SchemaRequest(_Shape):
    action: Action
    branch: str | None = None
    iteration: str | None = None
    exploration: str | None = None
    source: str | None = None


class Origin(_Shape):
    branch: str
    iteration: str


class Branch(_Shape):
    name: str
    from_: Origin | None = Field(alias="from")
    current: str | None
    actions: list[Literal["change", "explore", "integrate", "discard"]]


class Running(_Shape):
    operation: Literal["change", "optimize", "run"]
    on: str
    can_stop: bool


class Project(_Shape):
    project: str
    plugin: str
    initial_artifact: str | None = None
    watch: str
    default_branch: str
    running: Running | None
    branches: list[Branch]


class Predicate(_Shape):
    comparator: Comparator
    threshold: AnswerValue


class Summary(_Shape):
    summary_id: str
    question_id: str
    operation: Literal["count", "median", "range"]


class Fraction(_Shape):
    summary_id: str
    question_id: str
    operation: Literal["fraction"]
    predicate: Predicate


class Reduction(_Shape):
    summary_id: str
    value: int | float | None
    total: NonNegativeInt
    available: NonNegativeInt
    missing: NonNegativeInt


class Objective(_Shape):
    summary_id: str
    sense: Literal["minimize", "maximize"]


class Mechanical(_Shape):
    comparator: Comparator
    threshold: int | float
    type: Literal["mechanical"]
    summary_id: str
    relative: Literal["fractional_reduction", "fractional_increase", "difference"] | None = None


class Interpretive(_Shape):
    type: Literal["interpretive"]
    text: str
    reference: str | None = None


class Assessment(_Shape):
    condition: Mechanical | Interpretive
    status: Verdict
    reason: str


class Assignment(_Shape):
    branch: str
    context: str = ""
    questions: list[Question]
    summaries: list[Summary | Fraction] = Field(default_factory=list)
    sample_count: PositiveInt
    inputs: dict[str, str | list[str]] = Field(default_factory=dict)
    controls: Settings = Field(default_factory=dict)
    reference: str | None = None


class ChangeRequest(Assignment):
    instruction: str


class OptimizeRequest(Assignment):
    goal: str
    scope: str
    max_tries: PositiveInt
    first_idea: str | None = None
    objective: Objective | None = None
    conditions: list[Mechanical | Interpretive] = Field(default_factory=list)
    source: str | None = None


class Form(_Shape):
    action: Action
    fields: Settings
    defaults: Settings
    limits: Settings
    inputs: list[InputDeclaration]
    row_kinds: list[RowKind]


class Sample(_Shape):
    number: int
    files: list[str]
    settings: Settings = Field(default_factory=dict)
    error: str | None = None


class AnswerSubject(_Shape):
    question: str
    file: str | None = None
    sample: int | None = None
    note: str | None = None


class Answer(AnswerSubject):
    value: AnswerValue


class UnavailableAnswer(AnswerSubject):
    unavailable: str


class Run(_Shape):
    id: str
    state: State
    phase: Phase
    output_dir: str
    requested: NonNegativeInt
    realized: NonNegativeInt
    file_count: NonNegativeInt
    samples: list[Sample]
    answers: list[Answer | UnavailableAnswer]
    summaries: list[Reduction]
    usage: list[RoleUsage]
    error: str | None
    limitation: str | None = None


class Edit(_Shape):
    summary: str | None = None
    diff: str


class Iteration(Assignment):
    id: str
    kind: Literal["iteration"]
    previous: str | None
    state: State
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    phase: Phase
    request: str | None
    reason: str | None = None
    change: Edit | None
    repairs: list[str]
    artifact: str | None = None
    plugin: Identity
    runs: list[Run]
    combined: list[Reduction] = Field(default_factory=list)
    assessments: list[Assessment] = Field(default_factory=list)
    usage: list[RoleUsage]
    lesson: str | None
    error: str | None
    actions: list[Literal["branch", "integrate", "run", "stop"]]


class Exploration(OptimizeRequest):
    id: str
    kind: Literal["exploration"]
    state: State
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    phase: Phase
    assessments: list[Assessment]
    target: Verdict | None
    stop_reason: str | None
    start: str | None
    baseline: Run | None = None
    tries: list[Iteration]
    choices: list[str]
    selected: str | None
    usage: list[RoleUsage]
    error: str | None
    actions: list[Literal["apply", "discard", "stop"]]


class History(_Shape):
    branch: str
    page: PositiveInt
    next_page: PositiveInt | None
    items: list[Iteration | Exploration]


class FieldError(_Shape):
    field: str
    message: str


class Error(_Shape):
    code: Literal["INVALID_REQUEST", "BUSY", "NOT_FOUND", "NOT_A_PROJECT", "FAILED"]
    message: str
    fields: list[FieldError] = Field(default_factory=list)
    iteration: str | None = None
    exploration: str | None = None
    run: str | None = None
