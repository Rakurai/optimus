"""Create and read a project folder: one `project.json` root record and a `watch` file."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from pydantic import ValidationError

from clo.models.caller import Branch, Project
from clo.models.plugin import DomainDescription
from clo.models.project import RECORD_FILE, WATCH_FILE, ProjectRecord, new_record


class DestinationNotEmptyError(Exception):
    """The destination folder already holds something; the `folder` field is at fault."""

    def __init__(self, folder: Path) -> None:
        super().__init__(f"Destination '{folder}' is not empty.")
        self.field = "folder"


class NotAProjectError(Exception):
    """The folder has no root record."""

    def __init__(self, folder: Path) -> None:
        super().__init__(f"'{folder}' is not a project: no {RECORD_FILE} in it.")


class ProjectRecordError(Exception):
    """The root record is present but cannot be read or is invalid."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"Cannot read project record '{path}': {reason}")


def create_project(folder: Path, name: str, description: DomainDescription) -> None:
    """Create a project in a missing or empty folder; leave nothing behind on failure."""
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise DestinationNotEmptyError(folder)
    made_folder = not folder.exists()
    record = new_record(name, description)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / WATCH_FILE).touch()
        temp = folder / f"{RECORD_FILE}.tmp"
        temp.write_text(record.model_dump_json(by_alias=True, indent=2) + "\n")
        os.replace(temp, folder / RECORD_FILE)
    except BaseException:
        if made_folder:
            shutil.rmtree(folder, ignore_errors=True)
        else:
            for child in folder.iterdir():
                child.unlink()
        raise


def read_project(folder: Path) -> Project:
    """Return the caller `Project` with paths resolved against the folder's present location."""
    root = folder.resolve()
    path = root / RECORD_FILE
    if not path.is_file():
        raise NotAProjectError(root)
    try:
        record = ProjectRecord.model_validate_json(path.read_text())
    except (OSError, ValidationError) as e:
        raise ProjectRecordError(path, str(e)) from e
    branches = [
        Branch.model_validate(
            {"name": b.name, "from": b.from_, "current": b.current, "actions": []}
        )
        for b in record.branches
    ]
    return Project(
        project=record.project,
        plugin=record.plugin.plugin,
        initial_artifact=None,
        watch=str(root / record.watch),
        default_branch=record.default_branch,
        running=None,
        branches=branches,
    )
