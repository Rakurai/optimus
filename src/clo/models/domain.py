"""The vocabulary one domain execution shares across a directed run, a search and standalone
evaluation.

A platform reports these values and the caller checks them. Neither side parses the other's
identifiers: targets, slots and facts are opaque strings and mappings the platform supplied.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictInt, field_validator

from clo.models.manifest import Manifest

SeedPolicy = dict[str, StrictInt | Literal["draw"]]
"""What the platform was asked to do about each opaque seed location: a literal integer (zero
included) or ``"draw"``. The realized values are :class:`RealizedSeed`."""


class DomainDocument(BaseModel):
    model_config = ConfigDict(frozen=True)


Outcome = Literal["succeeded", "partial", "failed", "uncertain", "not_submitted"]
"""How an attempt ended. ``uncertain`` means the submission may have been accepted. ``partial`` is
a settled batch in which at least one expected output exists and every missing one carries the
platform's own terminal failure. It is neither a success nor a known failure to retry."""


class PreparationContext(DomainDocument):
    """What a platform may use to prepare a candidate, whichever driver asks.

    ``project_dir`` is the original project, where inputs live even when they are outside the
    candidate checkout. ``base_commit`` is the immutable version the candidate changes, readable
    with Git through the checkout, or ``None`` when there is no selected base. ``platform_policy``
    is the selected policy's platform section when the driver has one. ``env`` holds only the
    declared scaffold values that are set.
    """

    project_dir: Path
    base_commit: str | None
    manifest: Manifest
    platform_policy: dict[str, object] | None
    env: dict[str, str]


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
    """The platform's receipt for one replica. ``reference`` is the platform's identifier of the job
    that carries it: replicas of one job share it, and an accepted receipt needs one."""

    replica: int
    reference: str | None
    state: Literal["accepted", "rejected", "unknown"]


class RealizedSeed(DomainDocument):
    """The seed value one replica used at one location, whatever the policy asked for."""

    replica: int
    location: str
    value: StrictInt


class OutputSlot(DomainDocument):
    """One expected output. ``file`` is project-relative, and ``None`` is a gap.

    ``failure`` is the platform's own explanation that the output will never exist. A gap without
    one is unexplained, and a slot that has both a file and a failure contradicts itself.
    """

    slot: str
    replica: int
    file: str | None
    failure: str | None = None


class ExecutionFacts(DomainDocument):
    """What a platform reports about one execution. ``files`` are project-relative paths.

    ``uncertain`` is the platform saying a job it accepted has no known completion, whatever its
    receipts show. ``partial`` is the platform explicitly reporting a settled batch with failed
    members: a rejected receipt then carries no job reference, and every output slot without a file
    has a ``failure``. The caller believes it only where those hold. ``standalone_root`` is the absolute leaf a platform chose for a standalone
    execution, which has no engine-assigned one. When it is given, every reported file path, an
    output slot's included, is relative to it instead of the project. A directed run or a search
    assigns its own location and refuses a report that names another."""

    outcome: Literal["succeeded", "partial", "failed", "uncertain"]
    settings: dict[str, object]
    seed: SeedPolicy
    submissions: list[Submission]
    seeds: list[RealizedSeed]
    outputs: list[OutputSlot]
    files: list[str]
    standalone_root: Path | None = None

    @field_validator("standalone_root")
    @classmethod
    def _absolute(cls, root: Path | None) -> Path | None:
        if root is not None and not root.is_absolute():
            raise ValueError("standalone_root must be an absolute path")
        return root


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
