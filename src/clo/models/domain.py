"""The vocabulary one domain execution shares across a directed run, a search and standalone
evaluation.

A platform reports these values and the caller checks them. Neither side parses the other's
identifiers: targets, slots and facts are opaque strings and mappings the platform supplied.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SeedPolicy = dict[str, str | int]
"""What the platform was asked to do about a seed, for example a literal value (zero included) or
a draw. The realized values are :class:`RealizedSeed`."""


class DomainDocument(BaseModel):
    model_config = ConfigDict(frozen=True)


Outcome = Literal["succeeded", "failed", "uncertain", "not_submitted"]
"""How an attempt ended. ``uncertain`` means the submission may have been accepted."""


class Blocker(DomainDocument):
    code: str
    message: str


class Work(DomainDocument):
    """An amount of platform work."""

    submissions: int
    replicas: int
    outputs: int


class InputIdentity(DomainDocument):
    slot: str
    path: str
    sha256: str


class DomainPreparation(DomainDocument):
    """What a platform reports about a candidate, validated where it enters.

    ``targets`` are the domain effects the actual change has, named by the platform and compared
    by the caller as opaque strings. ``inputs`` map each slot to a project-relative path. ``facts``
    are opaque and returned to the platform unchanged when it executes the candidate.
    """

    blockers: list[Blocker]
    inputs: dict[str, str]
    targets: list[str]
    settings: dict[str, object]
    seed: SeedPolicy
    expected_work: Work
    facts: dict[str, object]


class Submission(DomainDocument):
    """The platform's receipt for one submission: ``reference`` is its own identifier."""

    replica: int
    reference: str | None
    state: Literal["accepted", "rejected", "unknown"]


class RealizedSeed(DomainDocument):
    """The seed value one replica used at one location, whatever the policy asked for."""

    replica: int
    location: str
    value: int


class OutputSlot(DomainDocument):
    """One expected output. ``file`` is project-relative, and ``None`` is a gap."""

    slot: str
    replica: int
    file: str | None


class ExecutionFacts(DomainDocument):
    """What a platform reports about one execution. ``files`` are project-relative paths."""

    outcome: Literal["succeeded", "failed"]
    settings: dict[str, object]
    seed: SeedPolicy
    submissions: list[Submission]
    seeds: list[RealizedSeed]
    outputs: list[OutputSlot]
    files: list[str]


class DomainContext(DomainDocument):
    """What the caller approved, carried to the platform with the execution.

    The caller verified ``inputs`` and compared the rest with its own grant. A platform may check
    its own submission against them before it submits. ``base_commit`` is ``None`` when there is
    no selected base.
    """

    base_commit: str | None
    candidate_digest: str
    inputs: list[InputIdentity]
    targets: list[str]
    settings: dict[str, object]
    seed: SeedPolicy
    facts: dict[str, object]
    limits: Work


class FileEvidence(DomainDocument):
    """A retained file as Optimus found it. ``sha256`` is ``None`` only when the file was missing.
    ``changed`` is never stored: it is what reopening reports when the file now differs from the
    recorded digest."""

    path: str
    sha256: str | None
    status: Literal["verified", "missing", "changed"]
