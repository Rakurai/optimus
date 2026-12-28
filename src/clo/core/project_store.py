"""Create and read a project folder: one `project.json` root record and a `watch` file."""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path, PurePosixPath

from clo.models.caller import Branch, Project
from clo.models.plugin import DomainDescription
from clo.models.project import RECORD_FILE, WATCH_FILE, ProjectRecord, new_record


class DestinationNotEmptyError(Exception):
    """The destination folder already holds something; the `folder` field is at fault."""

    def __init__(self, folder: Path) -> None:
        super().__init__(f"Destination '{folder}' is not empty.")
        self.field = "folder"


class DestinationError(Exception):
    """The destination cannot be used because of an OS failure; the `folder` field is at fault."""

    def __init__(self, folder: Path, cause: OSError) -> None:
        super().__init__(f"Cannot use destination '{folder}': {cause}")
        self.field = "folder"


class InitialArtifactError(Exception):
    """The supplied initial artifact cannot be copied; the `initial_artifact` field is at fault."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.field = "initial_artifact"


class NotAProjectError(Exception):
    """The folder has no root record."""

    def __init__(self, folder: Path) -> None:
        super().__init__(f"'{folder}' is not a project: no {RECORD_FILE} in it.")


class ProjectRecordError(Exception):
    """The root record is present but cannot be read or is invalid."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"Cannot read project record '{path}': {reason}")


INITIAL_ID = "initial"


class RecordWriteError(OSError):
    """A record file could not be written; nothing replaced the previous record."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"Cannot write '{path}': {reason}")


def write_atomic(path: Path, text: str) -> None:
    """Write `text` to `<path>.tmp`, flush it to disk and rename it over `path`.

    The file is whole or absent; a failure removes the temporary file.
    """
    temp = path.with_name(f"{path.name}.tmp")
    try:
        with temp.open("w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except OSError as e:
        temp.unlink(missing_ok=True)
        raise RecordWriteError(path, str(e)) from e


def load_record(root: Path) -> ProjectRecord:
    """Read and validate the root record of the project at `root`."""
    path = root / RECORD_FILE
    if not path.is_file():
        raise NotAProjectError(root)
    try:
        return ProjectRecord.model_validate_json(path.read_text())
    except (OSError, ValueError) as e:
        raise ProjectRecordError(path, str(e)) from e


def store_record(root: Path, record: ProjectRecord) -> None:
    """Replace the root record of the project at `root`."""
    write_atomic(root / RECORD_FILE, record.model_dump_json(by_alias=True, indent=2) + "\n")


def artifact_copy_path(root: Path, artifact_id: str, name: str) -> Path:
    """The recorded copy of an artifact: `artifacts/<id>/<name>`."""
    return root / "artifacts" / artifact_id / name


def artifact_export_path(root: Path, artifact_id: str, name: str) -> Path:
    """The editable export of an artifact: `exports/<id>/<name>`."""
    return root / "exports" / artifact_id / name


def overlaps_folder(source: Path, folder: Path) -> bool:
    """True when `source` is, contains or lies inside the project `folder`."""
    resolved_source = source.resolve()
    resolved_folder = folder.resolve()
    return resolved_folder.is_relative_to(resolved_source) or resolved_source.is_relative_to(
        resolved_folder
    )


def _selected_entries(source: Path, import_paths: list[str] | None) -> list[str] | None:
    """Validate the `import_paths` entries against a directory; None means copy everything."""
    if import_paths is None:
        return None
    base = source.resolve()
    for entry in import_paths:
        parts = PurePosixPath(entry).parts
        if PurePosixPath(entry).is_absolute() or ".." in parts:
            raise InitialArtifactError(
                f"Import path '{entry}' escapes the directory '{source}'."
            )
        target = base / entry
        if not target.exists():
            raise InitialArtifactError(
                f"Import path '{entry}' is not present in the directory '{source}'."
            )
        if not target.resolve().is_relative_to(base):
            raise InitialArtifactError(
                f"Import path '{entry}' escapes the directory '{source}'."
            )
    return list(import_paths)


def _validate_initial_artifact(
    source: Path, folder: Path, import_paths: list[str] | None
) -> list[str] | None:
    """Check everything before the first write; return the entries to copy for a directory."""
    if not source.exists():
        raise InitialArtifactError(f"Initial artifact '{source}' does not exist.")
    if source.is_dir():
        if overlaps_folder(source, folder):
            raise InitialArtifactError(
                f"Project folder '{folder}' overlaps the directory '{source}' being copied."
            )
        return _selected_entries(source, import_paths)
    if not source.is_file():
        raise InitialArtifactError(
            f"Initial artifact '{source}' is neither a file nor a directory."
        )
    return None


def copy_source(source: Path, destination: Path, entries: list[str] | None) -> None:
    if source.is_file():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        return
    if entries is None:
        shutil.copytree(source, destination)
        return
    destination.mkdir(parents=True)
    for entry in entries:
        origin = source / entry
        target = destination / entry
        if origin.is_dir():
            shutil.copytree(origin, target, dirs_exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)


def _missing_ancestors(folder: Path) -> list[Path]:
    """The directories from `folder` upward that do not exist yet, outermost first."""
    missing: list[Path] = []
    path = folder.absolute()
    while not os.path.lexists(path):
        missing.append(path)
        path = path.parent
    missing.reverse()
    return missing


def _make_directories(missing: list[Path], created: list[Path]) -> None:
    """Create each missing directory exclusively, recording the ones this call made."""
    for directory in missing:
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise DestinationNotEmptyError(directory) from None
        else:
            created.append(directory)


def _remove_created(created: list[Path]) -> None:
    """Remove the directories this call made, innermost first, when they are still empty."""
    for directory in reversed(created):
        with contextlib.suppress(OSError):
            directory.rmdir()


def _empty_back(folder: Path) -> None:
    for child in folder.iterdir():
        with contextlib.suppress(OSError):
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()


def _claim(folder: Path, created: list[Path]) -> None:
    """Take the destination by creating its `watch` file exclusively; refuse a taken one.

    A lost claim removes nothing: the winner's files are in the folder. Any other failure
    removes the directories this call made.
    """
    try:
        os.close(os.open(folder / WATCH_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    except FileExistsError:
        raise DestinationNotEmptyError(folder) from None
    except BaseException:
        _remove_created(created)
        raise


def create_project(
    folder: Path,
    name: str,
    description: DomainDescription,
    initial_artifact: Path | None = None,
) -> None:
    """Create a project in a missing or empty folder; leave nothing behind on failure.

    An initial artifact becomes the recorded copy and an editable export made from that copy.
    The exclusive creation of the `watch` file is the claim on the destination: a start that
    does not win it removes nothing.
    """
    try:
        _create_project(folder, name, description, initial_artifact)
    except OSError as e:
        raise DestinationError(folder, e) from e


def _create_project(
    folder: Path,
    name: str,
    description: DomainDescription,
    initial_artifact: Path | None,
) -> None:
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise DestinationNotEmptyError(folder)
    source: Path | None = None
    entries: list[str] | None = None
    if initial_artifact is not None:
        source = initial_artifact.resolve()
        entries = _validate_initial_artifact(source, folder, description.import_paths)
    record = new_record(name, description, source.name if source is not None else None)
    created: list[Path] = []
    try:
        _make_directories(_missing_ancestors(folder), created)
    except BaseException:
        _remove_created(created)
        raise
    _claim(folder, created)
    try:
        if {child.name for child in folder.iterdir()} != {WATCH_FILE}:
            (folder / WATCH_FILE).unlink(missing_ok=True)
            raise DestinationNotEmptyError(folder)
        root = folder.resolve()
        if source is not None:
            copy = artifact_copy_path(root, INITIAL_ID, source.name)
            export = artifact_export_path(root, INITIAL_ID, source.name)
            try:
                copy_source(source, copy, entries)
                copy_source(copy, export, None)
            except (OSError, shutil.Error) as e:
                raise InitialArtifactError(
                    f"Cannot copy initial artifact '{source}': {e}"
                ) from e
        store_record(root, record)
    except DestinationNotEmptyError:
        raise
    except BaseException:
        if created and created[-1] == folder.absolute():
            shutil.rmtree(folder, ignore_errors=True)
        else:
            _empty_back(folder)
        _remove_created(created)
        raise


def read_project(folder: Path) -> Project:
    """Return the caller `Project` with paths resolved against the folder's present location."""
    root = folder.resolve()
    record = load_record(root)
    initial_artifact = (
        str(artifact_export_path(root, INITIAL_ID, record.initial_artifact))
        if record.initial_artifact is not None
        else None
    )
    branches = [
        Branch.model_validate(
            {"name": b.name, "from": b.from_, "current": b.current, "actions": []}
        )
        for b in record.branches
    ]
    return Project(
        project=record.project,
        plugin=record.plugin.plugin,
        initial_artifact=initial_artifact,
        watch=str(root / record.watch),
        default_branch=record.default_branch,
        running=None,
        branches=branches,
    )
