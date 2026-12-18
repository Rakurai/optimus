"""Typed documents of a directed execution. Field names are provisional: no external contract is
settled."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

SeedPolicy = dict[str, str | int]


class _Document(BaseModel):
    model_config = ConfigDict(frozen=True)


class Blocker(_Document):
    code: str
    message: str


class ExpectedWork(_Document):
    submissions: int
    replicas: int
    outputs: int


class PlatformPlan(_Document):
    """What a platform reports about executing a candidate, validated where it enters."""

    inputs: dict[str, str]
    settings: dict[str, object]
    seed: SeedPolicy
    expected_work: ExpectedWork
    blockers: list[Blocker]


class BaseRevision(_Document):
    requested: str
    commit: str


class FileChange(_Document):
    path: str
    change: Literal["added", "modified", "deleted"]
    before_sha256: str | None
    after_sha256: str | None


class Difference(_Document):
    files: list[FileChange]
    diff: str


class ProtectedFile(_Document):
    path: str
    sha256: str


class InputIdentity(_Document):
    slot: str
    path: str
    sha256: str


class Scope(_Document):
    allowed_paths: list[str]


class DirectedReview(_Document):
    """Everything an operator weighs before authorizing one execution. Reviewing runs nothing."""

    base: BaseRevision
    project_head: str
    request: dict[str, object]
    difference: Difference
    protected: list[ProtectedFile]
    inputs: list[InputIdentity]
    settings: dict[str, object]
    seed: SeedPolicy
    scope: Scope
    blockers: list[Blocker]
    expected_work: ExpectedWork
    candidate_digest: str


class _Strict(_Document):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Resources(_Strict):
    replicas: int
    outputs: int


class Budget(_Strict):
    submissions: int


class Grant(_Strict):
    """What the operator authorizes, written outside the proposal. An unknown field is refused, so
    a grant cannot carry permission this version does not check."""

    candidate_digest: str
    base_commit: str
    expected_head: str
    allowed_paths: list[str]
    inputs: dict[str, str]
    resources: Resources
    budget: Budget


Outcome = Literal["succeeded", "failed", "uncertain", "not_submitted"]


class Submission(_Document):
    replica: int
    reference: str | None
    state: Literal["accepted", "rejected", "unknown"]


class PlatformExecution(_Document):
    """What a platform reports about one execution, validated where it enters. ``files`` are
    project-relative paths."""

    outcome: Literal["succeeded", "failed"]
    settings: dict[str, object]
    seed: SeedPolicy
    submissions: list[Submission]
    files: list[str]


class FileEvidence(_Document):
    """A retained file as Optimus found it when the attempt ended. ``sha256`` is ``None`` only
    when the file was missing. ``changed`` is never stored: it is what reopening reports when the
    file now differs from the recorded digest."""

    path: str
    sha256: str | None
    status: Literal["verified", "missing", "changed"]


class Attempt(_Document):
    attempt_id: str
    outcome: Outcome
    submissions: list[Submission]
    files: list[FileEvidence]
    detail: str | None


class Iteration(_Document):
    """One directed iteration as retained in Git: the identities, the authorized request and what
    each attempt did."""

    operation_id: str
    iteration_id: str
    parent: BaseRevision
    requested: dict[str, object]
    actual: Difference
    inputs: list[InputIdentity]
    settings: dict[str, object]
    seed: SeedPolicy
    grant: Grant
    request_digest: str
    attempts: list[Attempt]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def outcome(self) -> Outcome:
        return self.attempts[-1].outcome


class IterationSummary(_Document):
    """One line of discovery: enough to choose an iteration to open."""

    iteration_id: str
    operation_id: str
    outcome: Outcome
    parent: BaseRevision
    requested: dict[str, object]
