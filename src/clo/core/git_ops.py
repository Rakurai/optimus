from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import os
import re
import shutil
import tempfile
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import git

from clo.core.experiment_history import (
    RawCommit,
    derive_experiment_log,
    escape_narrative,
    own_run_commits,
)
from clo.core.metrics_envelope import write as write_metrics_envelope
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import SurfaceEntry

# Commit schema version stamped on every CLO commit. Readers branch on it
# when fields are added; absence means a pre-versioning commit.
CLO_SCHEMA_VERSION = 1

_POLICY_PATH = "clo/policy.yaml"

__all__ = [
    "DirtySurfaceError",
    "GitError",
    "HistoryCommit",
    "RawCommit",
    "RecordConflictError",
    "advance_branch",
    "apply_patch",
    "branch_checked_out_elsewhere",
    "branch_checked_out_here",
    "branch_exists",
    "candidate_changes",
    "candidate_tree",
    "changed_paths",
    "cleanup_orphaned_worktrees",
    "commit_abandoned",
    "commit_baseline",
    "commit_experiment",
    "commit_record",
    "committed_file_digests",
    "create_worktree",
    "detached_worktree",
    "dirty_surface_paths",
    "experiment_branch_name",
    "first_parent_commits",
    "follow_checked_out_branch",
    "generate_run_id",
    "get_comparison_diff",
    "get_diff_stat",
    "get_diff_text",
    "get_experiment_log",
    "get_head_sha",
    "get_raw_experiment_commits",
    "install_surface",
    "is_tree",
    "list_branches",
    "list_remote_tracking_branches",
    "local_work_at",
    "read_record",
    "remote_rank",
    "remove_worktree",
    "resolve_commit",
    "snapshot_surface",
    "starting_tree_commit",
    "worktree_context",
]


class GitError(Exception):
    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class DirtySurfaceError(Exception):
    """The declared surface has uncommitted edits, so a run cannot start from ``HEAD``."""

    def __init__(self, paths: list[str]):
        self.paths = paths
        super().__init__(
            "The surface has uncommitted changes; commit or discard them before optimizing: "
            + ", ".join(paths)
        )


def _wrap_git_error(exc: git.GitCommandError) -> GitError:
    return GitError(
        str(exc),
        returncode=exc.status if isinstance(exc.status, int) else 1,
        stderr=exc.stderr.strip() if exc.stderr else "",
    )


def _repo(cwd: Path) -> git.Repo:
    try:
        return git.Repo(cwd, search_parent_directories=True)
    except (git.InvalidGitRepositoryError, git.NoSuchPathError) as exc:
        raise GitError(f"Not a git repository: {cwd}") from exc


# ---------------------------------------------------------------------------
# Git plumbing
# ---------------------------------------------------------------------------


def _add_surface_path(repo: git.Repo, rel: str) -> None:
    """Stage ``rel`` in the current index without force-adding ignored files.

    Ignored files inside a surface directory are skipped by ``git add``. An
    explicitly named surface file that is ignored and not tracked is skipped
    too, so a ``.env`` or cache can never enter the recorded tree.
    """
    try:
        repo.git.add("-A", "--", rel)
    except git.GitCommandError as add_exc:
        try:
            repo.git.check_ignore("-q", "--", rel)
        except git.GitCommandError:
            raise add_exc from None


def dirty_surface_paths(surface: list[SurfaceEntry], *, cwd: Path) -> list[str]:
    """Return the sorted repo-relative paths under the surface that differ from ``HEAD``.

    Counts modified, staged and deleted tracked files and untracked files that Git
    does not ignore. Paths outside the surface and ignored files are not reported.
    """
    repo = _repo(cwd)
    dirty: set[str] = set()
    try:
        for entry in surface:
            spec = f":(literal){entry.path.rstrip('/')}"
            changed = repo.git.diff("--name-only", "--no-renames", "-z", "HEAD", "--", spec)
            untracked = repo.git.ls_files("-z", "--others", "--exclude-standard", "--", spec)
            dirty.update(p for p in f"{changed}\0{untracked}".split("\0") if p)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return sorted(dirty)


def snapshot_surface(worktree: Path, surface: list[SurfaceEntry], *, parent: str) -> str:
    """Return the sha of a tree holding ``parent``'s tree with the surface re-read from disk.

    Works in a temporary index so the worktree's own index is untouched. Only
    declared surface paths change: each is staged from the worktree when it
    still exists and removed from the seeded index when it does not, so edits,
    additions and deletions all follow. Unrelated files, run output and ignored
    untracked files never enter the tree.
    """
    repo = _repo(worktree)
    root = Path(repo.working_tree_dir or worktree)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree(parent)
            for entry in surface:
                rel = entry.path.rstrip("/")
                if (root / rel).exists():
                    _add_surface_path(repo, rel)
                else:
                    repo.git.rm("-r", "--cached", "--ignore-unmatch", "-q", "--", rel)
            return str(repo.git.write_tree()).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def resolve_commit(rev: str, *, cwd: Path) -> str | None:
    """Return the full sha of the commit ``rev`` names, or ``None`` when it names no commit."""
    if not rev or rev.startswith("-"):
        return None
    repo = _repo(cwd)
    try:
        return _sha(repo, f"{rev}^{{commit}}")
    except git.GitCommandError:
        return None


def starting_tree_commit(
    surface: list[SurfaceEntry], *, rev: str, parent: str, cwd: Path
) -> tuple[str, str]:
    """Build an unreferenced commit holding ``parent``'s tree with the surface taken from ``rev``.

    Every declared surface path is replaced by its state at ``rev``: files ``rev`` lacks are
    removed and files it adds are added. Works in a temporary index; no ref, checkout or
    working tree changes. Returns ``(commit sha, tree sha)``; the commit's parent is ``parent``.
    """
    repo = _repo(cwd)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree(parent)
            for entry in surface:
                rel = entry.path.rstrip("/")
                repo.git.rm("-r", "--cached", "--ignore-unmatch", "-q", "--", rel)
                listing = str(repo.git.ls_tree("-r", "-z", rev, "--", rel))
                for line in filter(None, listing.split("\0")):
                    meta, path = line.split("\t", 1)
                    mode, _kind, blob = meta.split()
                    repo.git.update_index("--add", "--cacheinfo", f"{mode},{blob},{path}")
            tree = str(repo.git.write_tree()).strip()
        sha = str(
            repo.git.commit_tree(tree, "-p", parent, "-m", f"clo: starting tree from {rev}")
        ).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return sha, tree


_SYMLINK_MODE = 0o120000
_EXEC_BITS = 0o111


def _commit_files(repo: git.Repo, commit: str, rel: str) -> dict[str, tuple[bytes, int]]:
    """Return ``(data, mode)`` of the blobs of ``commit`` at or under ``rel``."""
    tree = repo.commit(commit).tree
    try:
        node = tree if rel in ("", ".") else tree[rel]
    except KeyError:
        return {}
    if isinstance(node, git.Blob):
        return {rel: (node.data_stream.read(), node.mode)}
    if not isinstance(node, git.Tree):
        return {}
    return {
        str(item.path): (item.data_stream.read(), item.mode)
        for item in node.traverse()
        if isinstance(item, git.Blob)
    }


def _clear_conflicts(root: Path, path: str, rel: str) -> None:
    """Remove what blocks writing ``path``: a file in place of a parent directory, or a directory
    in place of the file. Only paths at or under the surface path ``rel`` are removed."""
    target = root / path
    parent = target.parent
    surface_root = root / rel
    for blocker in [*reversed(parent.parents), parent]:
        inside = blocker == surface_root or surface_root in blocker.parents
        if inside and (blocker.is_symlink() or blocker.is_file()):
            blocker.unlink()
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)


def _write_blob(target: Path, data: bytes, mode: int) -> bool:
    """Make ``target`` hold ``data`` with ``mode``. Returns whether anything changed."""
    if mode == _SYMLINK_MODE:
        link = data.decode()
        if target.is_symlink() and os.readlink(target) == link:
            return False
        if target.is_symlink() or target.exists():
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(link, target)
        return True
    executable = bool(mode & _EXEC_BITS)
    if target.is_symlink():
        target.unlink()
    elif (
        target.is_file()
        and target.read_bytes() == data
        and bool(target.stat().st_mode & _EXEC_BITS) == executable
    ):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    target.chmod(0o755 if executable else 0o644)
    return True


def install_surface(
    commit: str, surface: list[SurfaceEntry], *, cwd: Path
) -> tuple[list[str], list[str]]:
    """Make each declared surface path equal to ``commit``'s tree in the working tree.

    Files from the commit are written when missing or different. Files under a
    surface path that the commit lacks are deleted, unless Git ignores them.
    Nothing outside the surface paths is read or written. Returns the written
    and deleted repo-relative paths, each sorted.
    """
    repo = _repo(cwd)
    root = Path(repo.working_tree_dir or cwd)
    written: set[str] = set()
    deleted: set[str] = set()
    try:
        for entry in surface:
            rel = entry.path.rstrip("/")
            wanted = _commit_files(repo, commit, rel)
            for path, (data, mode) in wanted.items():
                _clear_conflicts(root, path, rel)
                if _write_blob(root / path, data, mode):
                    written.add(path)
            present = str(
                repo.git.ls_files(
                    "-z", "--cached", "--others", "--exclude-standard", "--", f":(literal){rel}"
                )
            )
            for path in filter(None, present.split("\0")):
                target = root / path
                if path not in wanted and (target.is_file() or target.is_symlink()):
                    target.unlink()
                    deleted.add(path)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    except (git.BadName, ValueError, OSError) as exc:
        raise GitError(
            f"Cannot install surface from {commit}: {exc}. "
            f"Already written: {sorted(written)}; already deleted: {sorted(deleted)}"
        ) from exc
    return sorted(written), sorted(deleted)


def branch_exists(branch: str, *, cwd: Path) -> bool:
    repo = _repo(cwd)
    return any(h.name == branch for h in repo.heads)


def branch_checked_out_here(branch: str, *, cwd: Path) -> bool:
    """Whether ``cwd``'s own checkout has ``branch`` as its current branch."""
    head = _repo(cwd).head
    return not head.is_detached and head.reference.path == f"refs/heads/{branch}"


def branch_checked_out_elsewhere(branch: str, *, cwd: Path) -> list[Path]:
    """The other worktrees of the repository that have ``branch`` checked out."""
    repo = _repo(cwd)
    here = Path(str(repo.working_tree_dir)).resolve()
    try:
        listing = str(repo.git.worktree("list", "--porcelain"))
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    found: list[Path] = []
    for block in listing.split("\n\n"):
        lines = dict(line.partition(" ")[::2] for line in block.splitlines())
        where = Path(lines.get("worktree", "")).resolve()
        if lines.get("branch") == f"refs/heads/{branch}" and where != here:
            found.append(where)
    return found


def _obstructing_ancestor(root: Path, path: str, changed: set[str]) -> str | None:
    """The nearest ancestor of ``path`` that exists as a file or symlink and is not itself replaced.

    An ancestor the result also changes is judged as its own path, so it is not reported here.
    """
    parts = path.split("/")[:-1]
    for depth in range(len(parts), 0, -1):
        ancestor = "/".join(parts[:depth])
        where = root / ancestor
        if os.path.lexists(where) and (where.is_symlink() or not where.is_dir()):
            return None if ancestor in changed else ancestor
    return None


def _behind_non_directory(root: Path, path: str) -> bool:
    """Whether a file or symlink lies on the way to ``path``, where Git cannot report on it."""
    parts = path.split("/")[:-1]
    return any(
        (where := root / "/".join(parts[:depth])).is_symlink()
        or (os.path.lexists(where) and not where.is_dir())
        for depth in range(1, len(parts) + 1)
    )


def local_work_at(paths: set[str], *, cwd: Path) -> list[str]:
    """The ``paths`` where this checkout holds staged, modified, untracked or ignored work.

    Ignored files count, including inside a directory Git reports only as ignored. Git's optional
    locks are off so the read cannot contend with another writer. Nothing is changed.
    """
    if not paths:
        return []
    repo = _repo(cwd)
    root = Path(str(repo.working_tree_dir))
    obstructed = {path for path in paths if _obstructing_ancestor(root, path, paths) is not None}
    paths = paths - {path for path in paths if _behind_non_directory(root, path)}
    if not paths:
        return sorted(obstructed)
    try:
        with repo.git.custom_environment(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1"):
            raw = str(
                repo.git.status(
                    "--porcelain", "--ignored=matching", "--untracked-files=all", "-z",
                    "--", *sorted(paths),
                )
            )
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    records = iter(raw.split("\0"))
    reported: list[str] = []
    for record in records:
        status, entry = record[:2], record[3:]
        if not entry:
            continue
        reported.append(entry.rstrip("/") if status == "!!" else entry)
        if status[0] in "RC":
            next(records, None)  # the rename or copy source
    blocked: set[str] = set(obstructed)
    for path in paths:
        for entry in reported:
            if (
                entry == path
                or entry.startswith(f"{path}/")
                or (path.startswith(f"{entry}/") and os.path.lexists(root / path))
            ):
                blocked.add(path)
    return sorted(blocked)


def get_head_sha(*, cwd: Path) -> str:
    repo = _repo(cwd)
    return repo.head.commit.hexsha


_ARTIFACT_EXCLUDES = (":(exclude)clo/traces", ":(exclude)clo/output")


def _diff_with_added_files(
    repo: git.Repo,
    baseline: str | None,
    *diff_args: str,
    excludes: tuple[str, ...] = _ARTIFACT_EXCLUDES,
    strip_newline: bool = True,
) -> str:
    """Diff the working tree against ``baseline`` including untracked, non-ignored files.

    The worktree's own index is untouched: the working tree is staged into a
    temporary index, and by default framework artifacts under ``clo/traces/`` and
    ``clo/output/`` are left out.
    """
    with (
        tempfile.TemporaryDirectory() as tmp,
        repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
    ):
        repo.git.read_tree("HEAD")
        repo.git.add("-A", "--", ".", *excludes)
        return str(
            repo.git.diff(
                "--cached",
                *diff_args,
                baseline or "HEAD",
                strip_newline_in_stdout=strip_newline,
            )
        )


def candidate_changes(
    baseline: str, *, cwd: Path
) -> tuple[dict[str, Literal["added", "modified", "deleted"]], str]:
    """Return ``({path: "added"|"modified"|"deleted"}, patch)`` of the working tree against ``baseline``.

    Nothing is left out, so an edit under a framework artifact directory is seen too. Renames are
    reported as a deletion and an addition.
    """
    repo = _repo(cwd)
    try:
        listing = _diff_with_added_files(
            repo, baseline, "--name-status", "--no-renames", "-z", excludes=()
        )
        patch = _diff_with_added_files(
            repo,
            baseline,
            "--no-renames",
            "--binary",
            "--full-index",
            excludes=(),
            strip_newline=False,
        )
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    tokens = [t for t in listing.split("\0") if t]
    changes: dict[str, Literal["added", "modified", "deleted"]] = {}
    for code, path in zip(tokens[::2], tokens[1::2], strict=True):
        changes[path] = "added" if code[0] == "A" else "deleted" if code[0] == "D" else "modified"
    return changes, patch


def apply_patch(patch: str, *, cwd: Path) -> None:
    """Apply ``patch`` (as :func:`candidate_changes` writes it) to the working tree at ``cwd``.

    Git refuses a path outside the checkout, under ``.git`` or beyond a symbolic link, and a patch
    that does not apply exactly, so nothing outside ``cwd`` is written. The index and refs are
    untouched.
    """
    repo = _repo(cwd)
    with tempfile.TemporaryDirectory(prefix="clo-patch-") as tmp:
        file = Path(tmp) / "candidate.patch"
        file.write_bytes(patch.encode())
        try:
            repo.git.apply("--whitespace=nowarn", str(file))
        except git.GitCommandError as exc:
            raise _wrap_git_error(exc) from exc


def candidate_tree(*, cwd: Path) -> str:
    """Write the working tree at ``cwd`` as a Git tree object and return its id.

    The tree is the checked-out commit's tree with the working changes applied, untracked files
    included and ignored files left out, so it holds exactly what ``candidate_changes`` describes.
    A temporary index is used: the checkout's index, HEAD and refs are untouched. The tree is
    unreachable until a record keeps it.
    """
    repo = _repo(cwd)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree("HEAD")
            repo.git.add("-A", "--", ".")
            return str(repo.git.write_tree()).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def is_tree(tree: str, *, cwd: Path) -> bool:
    """Whether ``tree`` names a tree object present in this repository."""
    repo = _repo(cwd)
    try:
        return str(repo.git.cat_file("-t", tree)).strip() == "tree"
    except git.GitCommandError:
        return False


def committed_file_digests(rev: str, *, cwd: Path) -> dict[str, str]:
    """Return the SHA-256 of every file's bytes at the commit or tree ``rev``, keyed by path.

    A symlink's bytes are its target text. Submodules are not files and are left out.
    """
    repo = _repo(cwd)
    try:
        return {
            str(item.path): hashlib.sha256(item.data_stream.read()).hexdigest()
            for item in git.Tree(repo, repo.rev_parse(f"{rev}^{{tree}}").binsha, path="").traverse()
            if isinstance(item, git.Blob)
        }
    except (git.GitCommandError, git.BadName, ValueError) as exc:
        raise GitError(f"Cannot read the files of {rev}: {exc}") from exc


def changed_paths(before: str, after: str, *, cwd: Path) -> set[str]:
    """The paths whose entry differs between the commits or trees ``before`` and ``after``.

    Git compares the two trees, so a change of mode alone, of file type or of a submodule is
    listed with a change of content. A rename lists both its old and new path. Unchanged files are
    not read.
    """
    repo = _repo(cwd)
    try:
        raw = str(
            repo.git.diff_tree(
                "-r", "-M", "--no-ext-diff", "--name-status", "-z", before, after,
                strip_newline_in_stdout=False,
            )
        )
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    tokens = [token for token in raw.split("\0") if token]
    paths: set[str] = set()
    index = 0
    while index < len(tokens):
        width = 2 if tokens[index][0] in "RC" else 1
        paths.update(tokens[index + 1 : index + 1 + width])
        index += 1 + width
    return paths


def read_committed_file(rev: str, path: str, *, cwd: Path) -> bytes | None:
    """The bytes of ``path`` at commit ``rev``, or ``None`` when that commit has no such file.

    No checkout is made. An unreadable commit is an error, never an absent file.
    """
    repo = _repo(cwd)
    try:
        return bytes(repo.commit(rev).tree[path].data_stream.read())
    except KeyError:
        return None
    except (git.GitCommandError, git.BadName, ValueError, AttributeError) as exc:
        raise GitError(f"Cannot read {path} at {rev}: {exc}") from exc


def get_diff_stat(*, cwd: Path, baseline: str | None = None) -> list[str]:
    """Return changed paths against ``baseline`` (or HEAD), including added files."""
    repo = _repo(cwd)
    try:
        output = _diff_with_added_files(repo, baseline, "--name-only")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return output.splitlines() if output else []


def get_diff_text(*, cwd: Path, baseline: str | None = None) -> str:
    """Return the unified diff text against ``baseline`` (or HEAD if None).

    Includes committed and uncommitted (working-tree, staged and untracked
    non-ignored) changes, so the Check stage sees the iteration's full
    edit state whether or not the model committed.
    """
    repo = _repo(cwd)
    try:
        return _diff_with_added_files(repo, baseline)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def get_comparison_diff(parent: str, commit: str, *, cwd: Path) -> tuple[list[str], str] | None:
    """Return ``(changed paths, patch)`` from the recorded comparison commit to ``commit``.

    ``parent`` must be a full commit id that exists in this repository; anything else, or a
    ``commit`` that is not present, gives ``None`` rather than a diff against a guessed revision.
    """
    if not _FULL_SHA.fullmatch(parent) or resolve_commit(parent, cwd=cwd) != parent:
        return None
    if not _FULL_SHA.fullmatch(commit) or resolve_commit(commit, cwd=cwd) != commit:
        return None
    repo = _repo(cwd)
    try:
        names = str(repo.git.diff("--name-only", "-z", parent, commit, strip_newline_in_stdout=False))
        patch = str(repo.git.diff(parent, commit))
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return [n for n in names.split("\0") if n], patch.rstrip("\n")


def generate_run_id() -> str:
    now = datetime.now(UTC)
    return f"run-{now.strftime('%Y%m%d-%H%M%S')}"


def experiment_branch_name(run_id: str) -> str:
    return f"clo/experiments/{run_id}"


def _sha(repo: git.Repo, rev: str) -> str:
    return str(repo.git.rev_parse("--verify", rev)).strip()


def _commit_on_branch(*, message: str, branch: str, tree: str | None, cwd: Path) -> str:
    """Commit ``tree`` (default: the tip's own tree) on top of ``branch``'s tip.

    No checkout, index or ``git add`` is involved: what is committed is exactly
    ``tree``, or an empty marker when ``tree`` is omitted. HEAD, the index and the working
    tree of the checkout are never touched.
    """
    repo = _repo(cwd)
    try:
        tip = _sha(repo, f"refs/heads/{branch}^{{commit}}")
        if tree is None:
            tree = _sha(repo, f"{tip}^{{tree}}")
        sha = str(repo.git.commit_tree(tree, "-p", tip, "-m", message)).strip()
        # Compare-and-swap: fails when the branch has moved since ``tip`` was read.
        repo.git.update_ref(f"refs/heads/{branch}", sha, tip)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return sha


class RecordConflictError(GitError):
    """The record branch was not at the tip the caller expected, or already existed."""


def advance_branch(*, branch: str, tree: str, expected: str, message: str, cwd: Path) -> str:
    """Commit ``tree`` as the only child of ``expected`` and make it the tip of ``branch``.

    The move is a compare-and-swap against ``expected``: when the branch is anywhere else,
    :class:`RecordConflictError` is raised and no ref changes. The checkout's HEAD, index and
    working tree are never touched.
    """
    repo = _repo(cwd)
    try:
        sha = str(repo.git.commit_tree(tree, "-p", expected, "-m", message)).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    try:
        repo.git.update_ref(f"refs/heads/{branch}", sha, expected)
    except git.GitCommandError as exc:
        raise RecordConflictError(f"Branch '{branch}' is not at the expected tip") from exc
    return sha


def follow_checked_out_branch(branch: str, *, old: str, new: str, cwd: Path) -> None:
    """Bring the index and working tree from ``old`` to ``new`` when ``branch`` is checked out.

    A two-way merge, so edits to files the two commits share are kept and a file that would be
    overwritten makes it fail with :class:`GitError`. Nothing happens when another branch or no
    branch is checked out.
    """
    repo = _repo(cwd)
    try:
        if repo.head.is_detached or repo.head.reference.path != f"refs/heads/{branch}":
            return
        repo.git.read_tree("-m", "-u", old, new)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


@dataclass(frozen=True)
class HistoryCommit:
    sha: str
    parent: str | None
    tree: str
    message: str


def first_parent_commits(ref: str, *, cwd: Path) -> list[HistoryCommit]:
    """The commits reachable from ``ref`` through first parents only, newest first."""
    repo = _repo(cwd)
    try:
        return [
            HistoryCommit(
                sha=c.hexsha,
                parent=c.parents[0].hexsha if c.parents else None,
                tree=c.tree.hexsha,
                message=str(c.message),
            )
            for c in repo.iter_commits(ref, first_parent=True)
        ]
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def commit_record(
    *,
    branch: str,
    files: Mapping[str, bytes],
    message: str,
    tip: str | None,
    cwd: Path,
    trees: Mapping[str, str] | None = None,
) -> str:
    """Make ``files`` the whole tree of a new commit on ``branch`` and return its sha.

    Each ``trees`` entry places an existing tree object under that directory name, which keeps the
    tree reachable from the commit and so through any clone of the branch.

    ``tip`` is the commit the branch must still be at, or ``None`` when it must not exist yet;
    otherwise :class:`RecordConflictError` is raised and nothing changes. The commit parents ``tip``.
    The checkout's HEAD, index and working tree are never touched.
    """
    repo = _repo(cwd)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree("--empty")
            for directory, kept in sorted((trees or {}).items()):
                repo.git.read_tree(f"--prefix={directory}/", kept)
            for number, (name, data) in enumerate(sorted(files.items())):
                staged = Path(tmp) / f"file-{number}"
                staged.write_bytes(data)
                blob = str(repo.git.hash_object("-w", "--", str(staged))).strip()
                repo.git.update_index("--add", "--cacheinfo", f"100644,{blob},{name}")
            tree = str(repo.git.write_tree()).strip()
        parents = ["-p", tip] if tip else []
        sha = str(repo.git.commit_tree(tree, *parents, "-m", message)).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    try:
        repo.git.update_ref(f"refs/heads/{branch}", sha, tip or "0" * 40)
    except git.GitCommandError as exc:
        raise RecordConflictError(f"Record branch '{branch}' is not at the expected tip") from exc
    return sha


def remote_rank(remote: str) -> tuple[int, str]:
    """Order remotes for reading: ``origin`` first, then alphabetical."""
    return (0 if remote == "origin" else 1, remote)


def read_record(branch: str, name: str, *, cwd: Path) -> bytes | None:
    """The bytes of ``name`` at the tip of ``branch``; ``None`` when no ref holds the branch.

    A local head wins over a remote-tracking ref, and among remotes ``origin`` comes first, then
    alphabetical. Only refs already present are read: nothing is fetched or written. A ref that
    exists but cannot be read is an error, never an absent record.
    """
    repo = _repo(cwd)
    remotes = sorted(
        (r for r, b in list_remote_tracking_branches(branch, cwd=cwd) if b == branch),
        key=remote_rank,
    )
    try:
        for ref in [f"refs/heads/{branch}", *(f"refs/remotes/{r}/{branch}" for r in remotes)]:
            if _has_ref(repo, ref):
                tip = _sha(repo, f"{ref}^{{commit}}")
                return bytes(repo.git.cat_file("blob", f"{tip}:{name}", stdout_as_string=False))
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return None


def _has_ref(repo: git.Repo, ref: str) -> bool:
    try:
        repo.git.show_ref("--verify", "--quiet", ref)
    except git.GitCommandError as exc:
        if exc.status == 1:
            return False
        raise
    return True


def _constraint_trailers(constraints: Mapping[str, str] | None, evidence_ref: str | None) -> list[str]:
    """One ``CLO-Constraint`` trailer per constraint, then ``CLO-Evidence`` when there is one."""
    lines = [f"CLO-Constraint: {name}={status}" for name, status in (constraints or {}).items()]
    if evidence_ref is not None:
        lines.append(f"CLO-Evidence: {evidence_ref}")
    return lines


def _count_trailers(check_retries: int | None, repairs: int | None) -> list[str]:
    """The ``CLO-Check-Retries`` and ``CLO-Repairs`` trailers for each count that is known."""
    counts = {"CLO-Check-Retries": check_retries, "CLO-Repairs": repairs}
    return [f"{name}: {count}" for name, count in counts.items() if count is not None]


def commit_baseline(
    *,
    run_id: str,
    primary_metric: str,
    metrics: dict[str, float],
    constraints: Mapping[str, str] | None = None,
    evidence_ref: str | None = None,
    start: str,
    policy: bytes,
    branch: str,
    cwd: Path,
    parent: str | None = None,
    from_sha: str | None = None,
) -> str:
    """Create ``branch`` with the measured baseline as its first commit.

    The commit's parent is ``parent`` (default ``start``); its tree is ``start``'s tree plus the
    ``policy`` bytes stored as ``clo/policy.yaml``. ``from_sha`` is recorded as ``CLO-From``. The
    primary checkout is not touched.
    """
    score = metrics.get(primary_metric)
    trailers = "\n".join(
        [
            f"CLO-Run: {run_id}",
            "CLO-Baseline: measured",
            f"CLO-Primary-Metric: {primary_metric}",
            f"CLO-Primary-After: {score if score is not None else 'N/A'}",
            *_constraint_trailers(constraints, evidence_ref),
            *([f"CLO-From: {from_sha}"] if from_sha else []),
            f"CLO-Schema: {CLO_SCHEMA_VERSION}",
        ]
    )
    message = (
        f"clo: baseline {run_id}\n\n{trailers}\n\n" + write_metrics_envelope(None, metrics)
    )
    repo = _repo(cwd)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree(start)
            staged = Path(tmp) / "policy.yaml"
            staged.write_bytes(policy)
            blob = str(repo.git.hash_object("-w", "--", str(staged))).strip()
            repo.git.update_index("--add", "--cacheinfo", f"100644,{blob},{_POLICY_PATH}")
            tree = str(repo.git.write_tree()).strip()
        sha = str(repo.git.commit_tree(tree, "-p", parent or start, "-m", message)).strip()
        repo.git.update_ref(f"refs/heads/{branch}", sha, "0" * 40)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return sha


def commit_experiment(
    *,
    run_id: str,
    experiment_id: str,
    hypothesis: str,
    primary_metric: str,
    primary_before: float | None,
    primary_after: float | None,
    metrics_before: dict[str, float] | None = None,
    metrics_after: dict[str, float] | None = None,
    measured_parent: str | None = None,
    check_retries: int | None = None,
    repairs: int | None = None,
    constraints: Mapping[str, str] | None = None,
    evidence_ref: str | None = None,
    lesson: str = "",
    output_subpath: str = "",
    branch: str,
    tree: str | None = None,
    cwd: Path,
) -> str:
    """Record a measured experiment on ``branch`` and return the new commit sha.

    ``measured_parent``, ``primary_before`` and ``metrics_before`` describe the one measurement the
    experiment was compared with. ``tree`` is the evaluated surface tree; omit it for a marker
    commit that keeps the tip's tree. Narrative sections are written only when supplied.
    """
    first_line = hypothesis.splitlines()[0] if hypothesis.strip() else ""
    subject = f"clo-exp: {first_line[:60]}"

    result_lines = []
    if metrics_before and metrics_after:
        for key in metrics_after:
            before_val = metrics_before.get(key)
            after_val = metrics_after[key]
            if before_val is not None:
                result_lines.append(f"{key}: {before_val} → {after_val}")
            else:
                result_lines.append(f"{key}: {after_val}")

    primary_after_str = str(primary_after) if primary_after is not None else "N/A"
    primary_before_str = str(primary_before) if primary_before is not None else "N/A"

    body_parts = []
    if hypothesis.strip():
        body_parts.append(f"Hypothesis:\n{escape_narrative(hypothesis)}")
    if result_lines:
        body_parts.append("Result:\n" + "\n".join(result_lines))
    if lesson:
        body_parts.append(f"Lesson:\n{escape_narrative(lesson)}")

    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        "CLO-Outcome: measured",
        f"CLO-Primary-Metric: {primary_metric}",
        f"CLO-Primary-Before: {primary_before_str}",
        f"CLO-Primary-After: {primary_after_str}",
        *([f"CLO-Measured-Parent: {measured_parent}"] if measured_parent else []),
        *_count_trailers(check_retries, repairs),
        *_constraint_trailers(constraints, evidence_ref),
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    trailers = "\n".join(trailer_lines)

    # The fenced metrics block follows the trailers, which end the narrative, so the block is
    # never read as prose.
    metrics_block = write_metrics_envelope(metrics_before, metrics_after)

    message = "\n\n".join([subject, *body_parts, trailers, metrics_block])
    return _commit_on_branch(message=message, branch=branch, tree=tree, cwd=cwd)


def commit_abandoned(
    *,
    run_id: str,
    experiment_id: str,
    reason: str,
    attempts: int = 0,
    check_retries: int | None = None,
    repairs: int | None = None,
    measured_parent: str | None = None,
    primary_metric: str = "",
    primary_before: float | None = None,
    evidence_ref: str | None = None,
    output_subpath: str = "",
    branch: str,
    cwd: Path,
) -> str:
    """Empty marker commit for an abandoned iteration; it keeps the tip's tree.

    The trailers carry the outcome, the ``reason``, the ``attempts`` that ran out and the Check
    retries and repairs that actually ran. ``CLO-Output-Dir`` (when set) lets tooling locate
    iteration artifacts after the worktree is torn down. ``CLO-Measured-Parent``,
    ``CLO-Primary-Metric`` and ``CLO-Primary-Before`` record the comparison measurement, and
    ``CLO-Evidence`` the evidence reference when the evaluator supplied one. No model output is
    committed.
    """
    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        "CLO-Outcome: abandoned",
        f"CLO-Abandoned: {reason}",
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if attempts:
        trailer_lines.append(f"CLO-Attempts: {attempts}")
    trailer_lines.extend(_count_trailers(check_retries, repairs))
    if measured_parent:
        trailer_lines.append(f"CLO-Measured-Parent: {measured_parent}")
    if primary_metric:
        trailer_lines.append(f"CLO-Primary-Metric: {primary_metric}")
        before = "N/A" if primary_before is None else str(primary_before)
        trailer_lines.append(f"CLO-Primary-Before: {before}")
    trailer_lines.extend(_constraint_trailers(None, evidence_ref))
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    message = f"clo-abandoned: {experiment_id} ({reason})\n\n" + "\n".join(trailer_lines)
    return _commit_on_branch(message=message, branch=branch, tree=None, cwd=cwd)


# ---------------------------------------------------------------------------
# Higher-level helpers (replace direct run_git calls in callers)
# ---------------------------------------------------------------------------


def list_branches(pattern: str, *, cwd: Path) -> list[str]:
    repo = _repo(cwd)
    return sorted(h.name for h in repo.heads if fnmatch.fnmatch(h.name, pattern))


def list_remote_tracking_branches(pattern: str, *, cwd: Path) -> list[tuple[str, str]]:
    """Return ``(remote, branch)`` for each ``refs/remotes/<remote>/<branch>`` matching ``pattern``.

    The pattern matches the branch name without the remote prefix. The symbolic
    ``<remote>/HEAD`` ref is skipped.
    """
    repo = _repo(cwd)
    found: list[tuple[str, str]] = []
    for remote in repo.remotes:
        for ref in remote.refs:
            if ref.remote_head != "HEAD" and fnmatch.fnmatch(ref.remote_head, pattern):
                found.append((remote.name, ref.remote_head))
    return sorted(found)


# ---------------------------------------------------------------------------
# Experiment log (composed from git plumbing + pure parsing)
# ---------------------------------------------------------------------------


def get_raw_experiment_commits(branch: str, *, cwd: Path) -> list[RawCommit]:
    """The commits of the run ``branch`` records, oldest first, without those it descends from."""
    repo = _repo(cwd)
    try:
        commits = list(repo.iter_commits(branch))
    except git.GitCommandError:
        return []

    commits.reverse()
    return own_run_commits([RawCommit(sha=c.hexsha, message=str(c.message)) for c in commits])


def get_experiment_log(branch: str, *, cwd: Path) -> list[ExperimentRecord]:
    raw = get_raw_experiment_commits(branch, cwd=cwd)
    return derive_experiment_log(raw)


# ---------------------------------------------------------------------------
# Worktree lifecycle
# ---------------------------------------------------------------------------


def create_worktree(repo_path: Path, start: str, worktree_name: str) -> Path:
    worktree_dir = repo_path / ".clo-worktrees" / worktree_name
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    repo = _repo(repo_path)
    try:
        repo.git.worktree("add", "--detach", str(worktree_dir), start)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return worktree_dir


def remove_worktree(repo_path: Path, worktree_path: Path) -> None:
    try:
        repo = _repo(repo_path)
        repo.git.worktree("remove", "--force", str(worktree_path))
    except GitError:
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        with contextlib.suppress(GitError, git.GitCommandError):
            _repo(repo_path).git.worktree("prune")


def cleanup_orphaned_worktrees(repo_path: Path, active_run_id: str | None = None) -> list[Path]:
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return []

    cleaned: list[Path] = []
    for entry in worktrees_dir.iterdir():
        if not entry.is_dir():
            continue
        if active_run_id and active_run_id in entry.name:
            continue
        remove_worktree(repo_path, entry)
        cleaned.append(entry)

    return cleaned


def baseline_worktree_name(run_id: str) -> str:
    """Name of the worktree a run's baseline is measured in (never contains ``-exp-``)."""
    return f"wt-{run_id}-baseline"


def discard_run_worktrees(repo_path: Path, run_id: str) -> list[Path]:
    """Remove the worktrees a killed attempt of ``run_id`` left behind.

    Only worktrees git has registered are evidence of interrupted work; a look-alike directory git
    does not know is left alone.

    Matches ``wt-<run_id>-exp-<n>`` and the baseline worktree exactly, so ``run-1`` never matches ``run-10``.
    """
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return []
    pattern = re.compile(rf"wt-{re.escape(run_id)}-(?:exp-\d+|baseline)")
    listing = _repo(repo_path).git.worktree("list", "--porcelain")
    registered = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listing.splitlines()
        if line.startswith("worktree ")
    }
    discarded: list[Path] = []
    for entry in sorted(worktrees_dir.iterdir()):
        if entry.is_dir() and pattern.fullmatch(entry.name) and entry.resolve() in registered:
            remove_worktree(repo_path, entry)
            discarded.append(entry)
    return discarded


@contextmanager
def worktree_context(repo_path: Path, start: str, name: str) -> Generator[Path]:
    worktree_path = create_worktree(repo_path, start, name)
    try:
        yield worktree_path
    finally:
        remove_worktree(repo_path, worktree_path)


@contextmanager
def detached_worktree(repo_path: Path, rev: str) -> Generator[Path]:
    """Check ``rev`` out detached in temporary storage outside the project and remove it on exit.

    The project's checkout, index, refs and ignored files are not touched.
    """
    repo = _repo(repo_path)
    with tempfile.TemporaryDirectory(prefix="clo-candidate-") as tmp:
        path = Path(tmp) / "candidate"
        try:
            repo.git.worktree("add", "--detach", str(path), rev)
        except git.GitCommandError as exc:
            raise _wrap_git_error(exc) from exc
        try:
            yield path
        finally:
            remove_worktree(repo_path, path)
