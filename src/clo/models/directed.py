"""Typed documents of a directed execution. Field names are provisional: no external contract is
settled."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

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
