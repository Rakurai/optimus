"""The project root record: the one file a project folder carries at its root."""

from __future__ import annotations

from pydantic import Field

from clo.models.caller import Origin
from clo.models.plugin import DomainDescription, Identity, _Shape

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
