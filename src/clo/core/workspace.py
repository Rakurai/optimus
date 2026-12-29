"""Disposable working copies of an artifact: stage inputs, Check a candidate and diff it.

A `Workspace` copies the basis (the recorded artifact of `previous`, else the initial artifact,
else nothing) into a temporary directory outside the project folder. The builder edits the
candidate there; the executor gets a fresh copy of the candidate on every request. The caller
records `work.artifact`; this module never writes to the project folder.
"""

from __future__ import annotations

import filecmp
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from types import TracebackType

from clo.core.iteration_store import _read_card
from clo.core.project_store import INITIAL_ID, artifact_copy_path, load_record
from clo.models.caller import Assignment
from clo.models.plugin import (
    CheckContext,
    DomainDescription,
    DomainPlugin,
    InputDeclaration,
)

Inputs = dict[str, Path | list[Path]]


class WorkspaceError(Exception):
    """A working copy could not be made; the message names the path."""


def _copy(source: Path, destination: Path) -> None:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, destination, symlinks=True)
        else:
            shutil.copy2(source, destination, follow_symlinks=False)
    except (OSError, shutil.Error) as e:
        raise WorkspaceError(f"Cannot copy '{source}' to '{destination}': {e}") from e


def _relative(value: str, what: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise WorkspaceError(f"{what} '{value}' must be a relative path inside the working copy.")
    return path


def _files(base: Path, relative: PurePosixPath) -> dict[str, Path]:
    """Every file or symlink of the artifact at `base/relative`, keyed by path under `base`."""
    top = base / relative
    if top.is_symlink() or top.is_file():
        return {relative.as_posix(): top}
    if not top.is_dir():
        return {}
    return {
        p.relative_to(base).as_posix(): p
        for p in sorted(top.rglob("*"))
        if p.is_symlink() or p.is_file()
    }


def _glob(pattern: str) -> re.Pattern[str]:
    """Translate a surface pattern: `*` and `?` stay in one segment, `**` crosses segments."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out)


def _on_surface(path: str, patterns: list[re.Pattern[str]]) -> bool:
    """A path is editable when a pattern matches it or a directory above it."""
    parts = PurePosixPath(path).parts
    prefixes = ["/".join(parts[: n + 1]) for n in range(len(parts))]
    return any(p.fullmatch(prefix) for p in patterns for prefix in prefixes)


class Workspace:
    """Use as `with Workspace(root, previous, request, plugin) as work:`."""

    def __init__(
        self, root: Path, previous: str | None, request: Assignment, plugin: DomainPlugin
    ) -> None:
        self._root = root.resolve()
        self._previous = previous
        self._request = request
        self._plugin = plugin
        self._description: DomainDescription = plugin.describe()
        self._artifact = _relative(self._description.artifact, "Artifact")
        self._temp: Path | None = None
        self._copies = 0
        self.project_dir: Path
        self.artifact: Path
        self.inputs: Inputs

    def __enter__(self) -> Workspace:
        self._temp = Path(tempfile.mkdtemp(prefix="optimus-work-")).resolve()
        try:
            if self._temp.is_relative_to(self._root) or self._root.is_relative_to(self._temp):
                raise WorkspaceError(f"Working copy '{self._temp}' overlaps the project folder.")
            self._basis.mkdir()
            source = self._basis_source()
            if source is not None:
                _copy(source, self._basis / self._artifact)
            self.project_dir = self._temp / "work"
            self.project_dir.mkdir()
            if source is not None:
                _copy(self._basis / self._artifact, self.project_dir / self._artifact)
            self.artifact = self.project_dir / self._artifact
            self.inputs = self._stage(self.project_dir)
        except BaseException:
            self._cleanup()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        if self._temp is not None:
            shutil.rmtree(self._temp, ignore_errors=True)
            self._temp = None

    @property
    def _basis(self) -> Path:
        assert self._temp is not None
        return self._temp / "basis"

    def _basis_source(self) -> Path | None:
        """The recorded copy of the basis artifact, or None when there is none."""
        if self._previous is None:
            name = load_record(self._root).initial_artifact
            identifier = INITIAL_ID
        else:
            name = _read_card(self._root, self._previous).artifact
            identifier = self._previous
        if name is None:
            return None
        source = artifact_copy_path(self._root, identifier, name)
        if not (source.exists() or source.is_symlink()):
            raise WorkspaceError(f"The recorded copy '{source}' is missing.")
        return source

    def _stage(self, directory: Path) -> Inputs:
        """Copy destination inputs under `directory`; other inputs keep their absolute paths."""
        staged: Inputs = {}
        declared: dict[str, InputDeclaration] = {d.name: d for d in self._description.inputs}
        for name, value in self._request.inputs.items():
            for path in value if isinstance(value, list) else [value]:
                if not Path(path).exists():
                    raise WorkspaceError(f"Input '{name}' path '{path}' does not exist.")
            declaration = declared.get(name)
            if declaration is None:
                raise WorkspaceError(f"Input '{name}' is not declared by the plugin.")
            if isinstance(value, list):
                if not declaration.multiple:
                    raise WorkspaceError(f"Input '{name}' takes one path, not a list.")
                staged[name] = [Path(v).absolute() for v in value]
            elif declaration.multiple:
                staged[name] = [Path(value).absolute()]
            elif declaration.destination is None:
                staged[name] = Path(value).absolute()
            else:
                target = directory / _relative(
                    declaration.destination, f"Input '{name}' destination"
                )
                source = Path(value)
                if not (source.exists() or source.is_symlink()):
                    raise WorkspaceError(f"Input '{name}' path '{source}' does not exist.")
                _copy(source.resolve(), target)
                staged[name] = target
        return staged

    def execution_copy(self) -> tuple[Path, Inputs]:
        """A fresh disposable directory holding the candidate and staged inputs, with its inputs.

        Each call makes a new copy of the candidate as it is now; the builder copy is untouched.
        """
        assert self._temp is not None
        self._copies += 1
        directory = self._temp / f"exec-{self._copies}"
        directory.mkdir()
        if self.artifact.exists() or self.artifact.is_symlink():
            _copy(self.artifact, directory / self._artifact)
        return directory, self._stage(directory)

    def _changes(self) -> dict[str, str]:
        """Candidate paths that differ from the basis: `added`, `modified` or `removed`."""
        before = _files(self._basis, self._artifact)
        after = _files(self.project_dir, self._artifact)
        changes = dict.fromkeys(before.keys() - after.keys(), "removed")
        changes.update(dict.fromkeys(after.keys() - before.keys(), "added"))
        for path in before.keys() & after.keys():
            old, new = before[path], after[path]
            if old.is_symlink() or new.is_symlink():
                differs = old.is_symlink() != new.is_symlink() or old.readlink() != new.readlink()
            else:
                differs = not filecmp.cmp(old, new, shallow=False)
            if differs:
                changes[path] = "modified"
        return dict(sorted(changes.items()))

    def diff(self) -> str:
        """The exact git diff from the basis artifact to the candidate, binary files included.

        Staged inputs are outside it; paths read `a/<path>` and `b/<path>`. Empty means no change.
        """
        assert self._temp is not None
        scratch = self._temp / "diff"
        shutil.rmtree(scratch, ignore_errors=True)
        (scratch / "a").mkdir(parents=True)
        (scratch / "b").mkdir()
        for side, base in (("a", self._basis), ("b", self.project_dir)):
            if (base / self._artifact).exists() or (base / self._artifact).is_symlink():
                _copy(base / self._artifact, scratch / side / self._artifact)
        result = subprocess.run(
            [
                *("git", "-c", "core.quotepath=false", "-c", "core.autocrlf=false"),
                *("diff", "--no-index", "--binary", "--no-color", "--no-ext-diff"),
                *("--no-prefix", "--", "a", "b"),
            ],
            cwd=scratch,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
        if result.returncode not in (0, 1):
            raise WorkspaceError(f"git diff failed: {result.stderr.strip()}")
        return result.stdout

    def check(self) -> list[str]:
        """Objections to the candidate: surface, then syntax, then the plugin's own Check.

        The plugin is asked only when the first two find nothing. Empty means accepted.
        """
        if not (self.artifact.exists() or self.artifact.is_symlink()):
            return [f"The artifact '{self._artifact}' is missing."]
        patterns = [_glob(p) for p in self._description.surface]
        objections = [
            f"{path}: {change} outside the editable surface {self._description.surface}."
            for path, change in self._changes().items()
            if not _on_surface(path, patterns)
        ]
        for path in _files(self.project_dir, self._artifact):
            if path.endswith(".json") and not (self.project_dir / path).is_symlink():
                try:
                    json.loads((self.project_dir / path).read_bytes())
                except ValueError as e:
                    objections.append(f"{path}: not valid JSON: {e}")
        if objections:
            return objections
        context = CheckContext(
            project_dir=self.project_dir,
            parent_dir=self._basis,
            settings=self._request.controls,
        )
        return [
            f"{o.path}: {o.message}" if o.path else o.message
            for o in self._plugin.check(self.diff(), context)
        ]
