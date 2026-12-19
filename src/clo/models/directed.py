"""Typed documents of a directed execution. Field names are provisional: no external contract is
settled."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, computed_field, model_validator

from clo.models.domain import (
    Blocker,
    DomainDocument,
    FileEvidence,
    InputIdentity,
    Outcome,
    OutputSlot,
    RealizedSeed,
    SeedPolicy,
    Submission,
    Work,
)

TREE_ID = r"^([0-9a-f]{40}|[0-9a-f]{64})$"


class BaseRevision(DomainDocument):
    requested: str
    commit: str


class FileChange(DomainDocument):
    path: str
    change: Literal["added", "modified", "deleted"]
    before_sha256: str | None
    after_sha256: str | None


class Difference(DomainDocument):
    files: list[FileChange]
    diff: str


class ProtectedFile(DomainDocument):
    path: str
    sha256: str


class Scope(DomainDocument):
    allowed_paths: list[str]
    structural_paths: list[str] = Field(default_factory=list)
    """The platform's extra paths, offered only by a structural review."""


class DirectedReview(DomainDocument):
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
    targets: list[str]
    blockers: list[Blocker]
    expected_work: Work
    candidate_digest: str
    candidate_tree: str = Field(pattern=TREE_ID)
    """The Git tree of the candidate whose changes ``difference.diff`` carries. A run rebuilds the
    candidate from that patch and refuses one that does not produce this tree."""
    unchanged: bool = False
    """The operator chose to run the base as it is: no request was made and none was edited in."""

    structural: bool = False
    """The operator asked for the platform's structural paths; run and retry re-derive under it."""

    @model_validator(mode="after")
    def _unchanged_has_no_request(self) -> DirectedReview:
        if self.unchanged and self.request:
            raise ValueError("an unchanged review carries no request")
        return self

    @model_validator(mode="after")
    def _structural_edits(self) -> DirectedReview:
        if self.unchanged and self.structural:
            raise ValueError("an unchanged review cannot be structural")
        return self


class _Strict(DomainDocument):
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
    targets: list[str]
    inputs: dict[str, str]
    resources: Resources
    budget: Budget

    @property
    def work(self) -> Work:
        return Work(
            submissions=self.budget.submissions,
            replicas=self.resources.replicas,
            outputs=self.resources.outputs,
        )


class Attempt(DomainDocument):
    """One dispatch: the platform's receipts, the seeds it realized, one entry per output slot
    and the files Optimus found in the attempt's output location.

    ``reported_settings`` and ``reported_seed`` are what the platform said it ran with, kept as
    observed even when they differ from the iteration's reviewed values. ``None`` means the
    platform reported nothing.
    """

    attempt_id: str
    outcome: Outcome
    reported_settings: dict[str, object] | None
    reported_seed: SeedPolicy | None
    submissions: list[Submission]
    seeds: list[RealizedSeed]
    outputs: list[OutputSlot]
    files: list[FileEvidence]
    detail: str | None


class Iteration(DomainDocument):
    """One directed iteration as retained in Git: the identities, the authorized request and what
    each attempt did.

    The grant, inputs and reviewed settings and seed are the approval, written with the first
    claim before dispatch. No attempt's report ever changes them.
    """

    operation_id: str
    iteration_id: str
    parent: BaseRevision
    requested: dict[str, object]
    actual: Difference
    inputs: list[InputIdentity]
    reviewed_settings: dict[str, object]
    reviewed_seed: SeedPolicy
    grant: Grant
    request_digest: str
    attempts: list[Attempt]
    candidate_tree: str = Field(pattern=TREE_ID)
    """The Git tree of the prepared candidate: the parent's tree with only the reviewed changes
    applied. Written once with the first claim."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def outcome(self) -> Outcome:
        return self.attempts[-1].outcome


class IterationSummary(DomainDocument):
    """One line of discovery: enough to choose an iteration to open."""

    iteration_id: str
    operation_id: str
    outcome: Outcome
    parent: BaseRevision
    requested: dict[str, object]
