"""Create and read a project folder: one `project.json` root record and a `watch` file."""

from __future__ import annotations

import contextlib
import os
import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal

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


def touch_watch(root: Path) -> None:
    """Notify watchers that something visible changed."""
    (root / WATCH_FILE).touch()


def store_record(root: Path, record: ProjectRecord) -> None:
    """Replace the root record of the project at `root`."""
    write_atomic(root / RECORD_FILE, record.model_dump_json(by_alias=True, indent=2) + "\n")
    touch_watch(root)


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
        if not (base / entry).exists():
            raise InitialArtifactError(
                f"Import path '{entry}' is not present in the directory '{source}'."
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
        shutil.copytree(source, destination, dirs_exist_ok=True)
        return
    destination.mkdir(parents=True, exist_ok=True)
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


class _Created:
    """The paths one `start` call made, in creation order, so a failure removes exactly them."""

    def __init__(self) -> None:
        self._made: list[tuple[str, Path]] = []

    def directory(self, path: Path) -> None:
        """Create `path` exclusively and record it; an existing directory is left unrecorded."""
        try:
            path.mkdir()
        except FileExistsError:
            if not path.is_dir():
                raise DestinationNotEmptyError(path) from None
        else:
            self._made.append(("directory", path))

    def file(self, path: Path) -> None:
        """Record a file this call has created."""
        self._made.append(("file", path))

    def claim_tree(self, path: Path, directory: bool) -> None:
        """Create `path` exclusively, empty, and record it as a tree this call owns.

        A path that already exists was made by someone else: it raises `FileExistsError` and
        records nothing, so a rollback never removes it.
        """
        if directory:
            path.mkdir()
        else:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        self._made.append(("tree", path))

    def remove(self) -> None:
        """Remove what was recorded, innermost first; a directory that is not empty stays."""
        for kind, path in reversed(self._made):
            with contextlib.suppress(OSError):
                if kind == "directory":
                    path.rmdir()
                elif kind == "tree" and path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
        self._made.clear()


def _claim(folder: Path, created: _Created) -> None:
    """Take the destination by creating its `watch` file exclusively; refuse a taken one.

    A lost claim removes nothing: the winner's files are in the folder. Any other failure
    removes what this call made.
    """
    try:
        os.close(os.open(folder / WATCH_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    except FileExistsError:
        raise DestinationNotEmptyError(folder) from None
    except BaseException:
        created.remove()
        raise
    created.file(folder / WATCH_FILE)


def create_project(
    folder: Path,
    name: str,
    description: DomainDescription,
    initial_artifact: Path | None = None,
) -> None:
    """Create a project in a missing or empty folder; leave nothing of its own behind on failure.

    An initial artifact becomes the recorded copy and an editable export made from that copy.
    The exclusive creation of the `watch` file is the claim on the destination: a start that
    does not win it removes nothing. A failure removes only the paths this call created.

    A symlink named by the initial artifact, an import path or a nested entry is copied as a
    regular file or directory with its target's content; the supplied path is recorded under
    its own base name, not its target's.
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
    artifact_name: str | None = None
    entries: list[str] | None = None
    if initial_artifact is not None:
        artifact_name = os.path.basename(os.path.abspath(initial_artifact))
        try:
            source = initial_artifact.resolve()
        except RuntimeError:
            raise InitialArtifactError(
                f"Initial artifact '{initial_artifact}' does not exist: its links form a cycle."
            ) from None
        entries = _validate_initial_artifact(source, folder, description.import_paths)
    record = new_record(name, description, artifact_name)
    created = _Created()
    try:
        for directory in _missing_ancestors(folder):
            created.directory(directory)
    except BaseException:
        created.remove()
        raise
    _claim(folder, created)
    try:
        if {child.name for child in folder.iterdir()} != {WATCH_FILE}:
            raise DestinationNotEmptyError(folder)
        root = folder.resolve()
        if source is not None and artifact_name is not None:
            try:
                _copy_initial(source, root, artifact_name, entries, created)
            except (OSError, shutil.Error) as e:
                raise InitialArtifactError(
                    f"Cannot copy initial artifact '{source}': {e}"
                ) from e
        created.file(root / f"{RECORD_FILE}.tmp")
        store_record(root, record)
    except BaseException:
        created.remove()
        raise


def _copy_initial(
    source: Path, root: Path, name: str, entries: list[str] | None, created: _Created
) -> None:
    """Copy `source` to the recorded copy, then the copy to the editable export."""
    for parent in ("artifacts", "exports"):
        created.directory(root / parent)
        created.directory(root / parent / INITIAL_ID)
    copy = artifact_copy_path(root, INITIAL_ID, name)
    export = artifact_export_path(root, INITIAL_ID, name)
    created.claim_tree(copy, directory=source.is_dir())
    copy_source(source, copy, entries)
    created.claim_tree(export, directory=copy.is_dir())
    copy_source(copy, export, None)


class ArtifactCopyError(Exception):
    """An artifact copy or export could not be made; the message names the path."""


def _staging(root: Path) -> Path:
    return root / f".staging-{uuid.uuid4().hex}"


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _make_copy(source: Path, destination: Path) -> None:
    try:
        copy_source(source, destination, None)
    except (OSError, shutil.Error) as e:
        raise ArtifactCopyError(f"Cannot copy '{source}': {e}") from e


def _place(staged: Path, final: Path) -> None:
    """Place a staged copy at `final` without ever replacing what is there.

    An export that another reader placed first is kept and the staged copy is left for the
    caller to remove. A file is linked into place, which fails when `final` exists; a directory
    is renamed, which fails when `final` is a non-empty directory.
    """
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists() or final.is_symlink():
            return
        if staged.is_dir():
            staged.rename(final)
        else:
            os.link(staged, final)
    except OSError as e:
        if final.exists() or final.is_symlink():
            return
        raise ArtifactCopyError(f"Cannot place '{final}': {e}") from e


def restore_export(root: Path, artifact_id: str, name: str) -> Path:
    """Return the editable export, re-creating it from the recorded copy when it is missing.

    An existing export, edited or not, is never replaced. The copy is staged and renamed into
    place, so a failure leaves no partial export.
    """
    copy = artifact_copy_path(root, artifact_id, name)
    export = artifact_export_path(root, artifact_id, name)
    if export.exists() or export.is_symlink():
        return export
    if not copy.exists():
        raise ArtifactCopyError(f"The recorded copy '{copy}' is missing.")
    staging = _staging(root)
    try:
        _make_copy(copy, staging / name)
        _place(staging / name, export)
    finally:
        _remove(staging)
    return export


def read_project(folder: Path) -> Project:
    """Return the caller `Project` with paths resolved against the folder's present location."""
    from clo.core.activity import current
    from clo.core.explorations import reserved

    root = folder.resolve()
    record = load_record(root)
    running = current(root)

    def offered(name: str) -> list[Literal["change", "explore", "integrate", "discard"]]:
        if running is not None or reserved(root, name):
            return []
        if name == record.default_branch:
            return ["change", "integrate"]
        return ["change", "explore", "integrate", "discard"]

    initial_artifact = (
        str(restore_export(root, INITIAL_ID, record.initial_artifact))
        if record.initial_artifact is not None
        else None
    )
    branches = [
        Branch.model_validate(
            {"name": b.name, "from": b.from_, "current": b.current, "actions": offered(b.name)}
        )
        for b in record.branches
    ]
    return Project(
        project=record.project,
        plugin=record.plugin.plugin,
        initial_artifact=initial_artifact,
        watch=str(root / record.watch),
        default_branch=record.default_branch,
        running=running,
        branches=branches,
    )
