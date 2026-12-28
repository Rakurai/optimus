"""The project root record: the one file a project folder carries at its root."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field

from clo.models.caller import (
    Assessment,
    Assignment,
    Edit,
    Origin,
    Phase,
    Reduction,
    Run,
    State,
)
from clo.models.plugin import DomainDescription, Identity, RoleUsage, _Shape

DEFAULT_BRANCH = "main"
RECORD_FILE = "project.json"
WATCH_FILE = "watch"


class BranchRecord(_Shape):
    name: str
    from_: Origin | None = Field(alias="from")
    current: str | None


class ProjectRecord(_Shape):
    """Everything `status` needs, so reading never involves the plugin.

    Project-owned paths (`watch`) are relative to the project folder.
    """

    project: str
    plugin: Identity
    artifact: str
    import_paths: list[str] | None
    surface: list[str]
    default_branch: str
    watch: str
    initial_artifact: str | None = None
    branches: list[BranchRecord]
    next_iteration: int = 1
    next_exploration: int = 1


def new_record(
    name: str, description: DomainDescription, initial_artifact: str | None = None
) -> ProjectRecord:
    """Build the record of an empty project from a plugin's description."""
    main = BranchRecord.model_validate({"name": DEFAULT_BRANCH, "from": None, "current": None})
    return ProjectRecord(
        project=name,
        plugin=description.identity,
        artifact=description.artifact,
        import_paths=description.import_paths,
        surface=description.surface,
        default_branch=DEFAULT_BRANCH,
        watch=WATCH_FILE,
        initial_artifact=initial_artifact,
        branches=[main],
    )


class IterationCard(Assignment):
    """One recorded iteration: the caller `Iteration` without `actions`.

    `artifact` is the base name of the recorded artifact, or null; the copy is
    `artifacts/<id>/<name>` and the export `exports/<id>/<name>` in the project folder.
    Nothing in a card is an absolute path.
    """

    id: str
    kind: Literal["iteration"] = "iteration"
    previous: str | None
    state: State
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    phase: Phase
    request: str | None = None
    reason: str | None = None
    change: Edit | None = None
    repairs: list[str] = Field(default_factory=list)
    artifact: str | None = None
    plugin: Identity
    runs: list[Run] = Field(default_factory=list)
    combined: list[Reduction] = Field(default_factory=list)
    assessments: list[Assessment] = Field(default_factory=list)
    usage: list[RoleUsage] = Field(default_factory=list)
    lesson: str | None = None
    error: str | None = None


class IterationUpdate(_Shape):
    """Changes to a card: only the fields set on it change, so an explicit null clears one."""

    state: State = "running"
    phase: Phase = "proposing"
    ended_at: AwareDatetime | None = None
    request: str | None = None
    reason: str | None = None
    change: Edit | None = None
    repairs: list[str] = Field(default_factory=list)
    runs: list[Run] = Field(default_factory=list)
    combined: list[Reduction] = Field(default_factory=list)
    assessments: list[Assessment] = Field(default_factory=list)
    usage: list[RoleUsage] = Field(default_factory=list)
    lesson: str | None = None
    error: str | None = None
