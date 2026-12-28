"""Caller documents defined in docs/caller-contract.md."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, PositiveInt

from clo.models.plugin import AnswerValue, Identity, Question, RoleUsage, RowKind, Settings, _Shape

State = Literal["running", "finished", "failed", "stopped"]
Phase = Literal["proposing", "building", "checking", "executing", "scoring", "recording"]
Verdict = Literal["met", "unmet", "inconclusive"]
Action = Literal[
    "start", "branch", "change", "explore", "integrate", "run", "apply", "stop", "discard"
]
Comparator = Literal["lt", "le", "gt", "ge", "eq", "ne"]


class Origin(_Shape):
    branch: str
    iteration: str


class Branch(_Shape):
    name: str
    from_: Origin | None = Field(alias="from")
    current: str | None
    actions: list[Action]


class Running(_Shape):
    operation: Literal["change", "optimize", "run"]
    on: str
    can_stop: bool


class Project(_Shape):
    project: str
    plugin: str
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
    operation: Literal["count", "fraction", "median", "range"]
    predicate: Predicate | None = None


class Reduction(_Shape):
    summary_id: str
    value: int | float | None
    total: int
    available: int
    missing: int


class Objective(_Shape):
    summary_id: str
    sense: Literal["minimize", "maximize"]


class Mechanical(Predicate):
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
    summaries: list[Summary] = Field(default_factory=list)
    sample_count: PositiveInt
    inputs: dict[str, str] = Field(default_factory=dict)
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
    row_kinds: list[RowKind]


class Sample(_Shape):
    number: int
    files: list[str]
    settings: Settings = Field(default_factory=dict)
    error: str | None = None


class Answer(_Shape):
    question: str
    file: str | None = None
    sample: int | None = None
    value: AnswerValue | None = None
    unavailable: str | None = None
    note: str | None = None


class Run(_Shape):
    id: str
    state: State
    phase: Phase
    output_dir: str
    requested: int
    realized: int
    file_count: int
    samples: list[Sample]
    answers: list[Answer]
    summaries: list[Reduction]
    usage: list[RoleUsage]
    error: str | None
    limitation: str | None = None


class Edit(_Shape):
    summary: str
    diff: str


class Iteration(Assignment):
    id: str
    kind: Literal["iteration"]
    previous: str | None
    state: State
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
    actions: list[Action]


class Exploration(OptimizeRequest):
    id: str
    kind: Literal["exploration"]
    state: State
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
    actions: list[Action]


class History(_Shape):
    branch: str
    page: int
    next_page: int | None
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
