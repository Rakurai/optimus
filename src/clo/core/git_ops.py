from __future__ import annotations

import contextlib
import fnmatch
import os
import re
import shutil
import tempfile
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import git

from clo.core.abandon_envelope import AbandonedEnvelope
from clo.core.abandon_envelope import write as write_abandon_envelope
from clo.core.experiment_history import (
    RawCommit,
    derive_experiment_log,
)
from clo.core.metrics_envelope import write as write_metrics_envelope
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import SurfaceEntry

# Commit schema version stamped on every CLO commit. Readers branch on it
# when fields are added; absence means a pre-versioning commit.
CLO_SCHEMA_VERSION = 1

__all__ = [
    "DirtySurfaceError",
    "GitError",
    "RawCommit",
    "add_and_commit",
    "branch_exists",
    "checkout_branch",
    "cleanup_orphaned_worktrees",
    "commit_abandoned",
    "commit_baseline",
    "commit_experiment",
    "commit_tree_to_branch",
    "create_branch",
    "create_branch_ref",
    "create_worktree",
    "current_branch",
    "dirty_surface_paths",
    "experiment_branch_name",
    "generate_run_id",
    "get_branch_tip",
    "get_commit_diff",
    "get_diff_stat",
    "get_diff_text",
    "get_experiment_log",
    "get_head_sha",
    "get_raw_experiment_commits",
    "init_repo",
    "install_surface",
    "interrupted_attempts",
    "list_branches",
    "list_remote_tracking_branches",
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


def init_repo(path: Path) -> None:
    repo = git.Repo.init(path)
    with repo.config_writer() as cw:
        cw.set_value("user", "email", "clo@local")
        cw.set_value("user", "name", "CLO")


def create_branch(branch: str, *, cwd: Path) -> None:
    repo = _repo(cwd)
    try:
        repo.create_head(branch).checkout()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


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


class MeasuredInputsChanged(Exception):  # noqa: N818 - an integrity halt, not a generic error
    """A declared surface file changed after the measured inputs were captured."""


def verify_measured_surface(
    worktree: Path, surface: list[SurfaceEntry], *, parent: str, measured: str, when: str
) -> None:
    """Raise :class:`MeasuredInputsChanged` unless the surface still equals the ``measured`` tree.

    Edits, additions and deletions all count; the operator's checkout is never touched.
    """
    if snapshot_surface(worktree, surface, parent=parent) != measured:
        raise MeasuredInputsChanged(
            f"Integrity halt: the measured surface changed {when}, so nothing was recorded for it"
        )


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


def create_branch_ref(branch: str, *, at: str, cwd: Path) -> None:
    """Create ``branch`` at commit ``at`` without checking it out.

    Fails if the branch already exists.
    """
    repo = _repo(cwd)
    try:
        repo.git.update_ref(f"refs/heads/{branch}", at, "0" * 40)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def commit_tree_to_branch(
    *, tree: str, message: str, branch: str, parent: str, cwd: Path
) -> str:
    """Commit ``tree`` on ``branch`` as a child of ``parent`` and advance the branch.

    The ref moves with a compare-and-swap against ``parent``, so the call fails
    with ``GitError`` when the branch has moved since ``parent`` was read. HEAD,
    the index and the working tree of the checkout are never touched.
    """
    repo = _repo(cwd)
    try:
        sha = str(repo.git.commit_tree(tree, "-p", parent, "-m", message)).strip()
        repo.git.update_ref(f"refs/heads/{branch}", sha, parent)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return sha


def checkout_branch(branch: str, *, cwd: Path) -> None:
    repo = _repo(cwd)
    try:
        repo.heads[branch].checkout()
    except (git.GitCommandError, IndexError) as exc:
        if isinstance(exc, IndexError):
            raise GitError(f"Branch not found: {branch}") from exc
        raise _wrap_git_error(exc) from exc


def current_branch(*, cwd: Path) -> str:
    repo = _repo(cwd)
    try:
        return repo.active_branch.name
    except TypeError as exc:
        raise GitError("HEAD is detached") from exc


def branch_exists(branch: str, *, cwd: Path) -> bool:
    repo = _repo(cwd)
    return any(h.name == branch for h in repo.heads)


def get_head_sha(*, cwd: Path) -> str:
    repo = _repo(cwd)
    return repo.head.commit.hexsha


_ARTIFACT_DIRS = ("clo/traces", "clo/output")


def _diff_with_added_files(repo: git.Repo, baseline: str | None, *diff_args: str) -> str:
    """Diff the working tree against ``baseline`` including untracked, non-ignored files.

    The worktree's own index is untouched: the working tree is staged into a
    temporary index. Framework artifacts under ``clo/traces/`` and ``clo/output/`` are
    filtered out of the candidate list before anything is staged, so Git never reads or
    hashes them: no artifact bytes reach the object database, and the index keeps
    ``HEAD``'s entries for those paths. The candidates are passed as literal pathspecs in
    a file, which keeps the command short however many files changed.
    """
    excludes = [f":(exclude,literal){path}" for path in _ARTIFACT_DIRS]
    with (
        tempfile.TemporaryDirectory() as tmp,
        repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
    ):
        repo.git.read_tree("HEAD")
        candidates = str(
            repo.git.ls_files(
                "-z", "--cached", "--others", "--exclude-standard", "--", ".", *excludes
            )
        )
        paths = sorted({p for p in candidates.split("\0") if p})
        if paths:
            pathspecs = Path(tmp) / "pathspecs"
            pathspecs.write_bytes(b"".join(f":(literal){p}".encode() + b"\0" for p in paths))
            repo.git.add("-A", f"--pathspec-from-file={pathspecs}", "--pathspec-file-nul")
        return str(repo.git.diff("--cached", *diff_args, baseline or "HEAD"))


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
    proposer-edit state regardless of whether the proposer committed.
    """
    repo = _repo(cwd)
    try:
        return _diff_with_added_files(repo, baseline)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def get_commit_diff(sha: str, *, cwd: Path) -> str:
    repo = _repo(cwd)
    try:
        return str(repo.git.show("--format=", "--patch", sha))
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def generate_run_id() -> str:
    now = datetime.now(UTC)
    return f"run-{now.strftime('%Y%m%d-%H%M%S')}"


def experiment_branch_name(run_id: str) -> str:
    return f"clo/experiments/{run_id}"


def _sha(repo: git.Repo, rev: str) -> str:
    return str(repo.git.rev_parse("--verify", rev)).strip()


def get_branch_tip(branch: str, *, cwd: Path) -> str:
    """Return the commit sha ``branch`` points at."""
    repo = _repo(cwd)
    try:
        return _sha(repo, f"refs/heads/{branch}^{{commit}}")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def _commit_on_branch(
    *, message: str, branch: str, tree: str | None, cwd: Path
) -> str:
    """Commit ``tree`` (default: the tip's own tree) on top of ``branch``'s tip.

    No checkout, index or ``git add`` is involved: what is committed is exactly
    ``tree``, or an empty marker when ``tree`` is omitted.
    """
    repo = _repo(cwd)
    try:
        tip = _sha(repo, f"refs/heads/{branch}^{{commit}}")
        if tree is None:
            tree = _sha(repo, f"{tip}^{{tree}}")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return commit_tree_to_branch(tree=tree, message=message, branch=branch, parent=tip, cwd=cwd)


def _constraint_trailers(constraints: Mapping[str, str] | None, evidence_ref: str | None) -> list[str]:
    """One ``CLO-Constraint`` trailer per constraint, then ``CLO-Evidence`` when there is one."""
    lines = [f"CLO-Constraint: {name}={status}" for name, status in (constraints or {}).items()]
    if evidence_ref is not None:
        lines.append(f"CLO-Evidence: {evidence_ref}")
    return lines


def commit_baseline(
    *,
    run_id: str,
    primary_metric: str,
    metrics: dict[str, float],
    constraints: Mapping[str, str] | None = None,
    evidence_ref: str | None = None,
    start: str,
    policy_path: Path | None,
    branch: str,
    cwd: Path,
    parent: str | None = None,
    from_sha: str | None = None,
    policy_snapshot_as: str | None = None,
) -> str:
    """Create ``branch`` with the measured baseline as its first commit.

    The commit's parent is ``parent`` (default ``start``); its tree is ``start``'s tree plus a
    snapshot of the policy file, stored at ``policy_snapshot_as`` (default: the file's
    repo-relative path). The file's bytes are written with ``hash-object``, so it may lie
    outside the repository. ``from_sha`` is recorded as ``CLO-From``. The primary checkout is
    not touched.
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
            if policy_path is not None and policy_path.exists():
                dest = policy_snapshot_as
                if dest is None:
                    root = Path(repo.working_tree_dir or cwd).resolve()
                    dest = policy_path.resolve().relative_to(root).as_posix()
                blob = str(repo.git.hash_object("-w", "--", str(policy_path))).strip()
                repo.git.update_index("--add", "--cacheinfo", f"100644,{blob},{dest}")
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
    outcome: str,
    hypothesis: str,
    change_description: str,
    primary_metric: str,
    primary_before: float | None,
    primary_after: float | None,
    metrics_before: dict[str, float] | None = None,
    metrics_after: dict[str, float] | None = None,
    constraints: Mapping[str, str] | None = None,
    evidence_ref: str | None = None,
    lesson: str = "",
    output_subpath: str = "",
    branch: str,
    tree: str | None = None,
    cwd: Path,
) -> str:
    """Record an experiment on ``branch`` and return the new commit sha.

    ``tree`` is the evaluated surface tree for a success; omit it for an empty
    marker commit that keeps the tip's tree.
    """
    subject = f"clo-exp: {hypothesis[:60]}"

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

    body_parts = [
        f"Hypothesis:\n{hypothesis}",
        f"Change:\n{change_description}",
        "Result:\n" + ("\n".join(result_lines) if result_lines else "No metrics."),
    ]
    if lesson:
        body_parts.append(f"Lesson:\n{lesson}")

    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        f"CLO-Outcome: {outcome}",
        f"CLO-Primary-Metric: {primary_metric}",
        f"CLO-Primary-Before: {primary_before_str}",
        f"CLO-Primary-After: {primary_after_str}",
        *_constraint_trailers(constraints, evidence_ref),
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    trailers = "\n".join(trailer_lines)

    # The fenced metrics block lives past the trailers (parallel to the
    # adapter-private clo-envelope block); trailers reset the parser's
    # section state, so the block never pollutes the prose sections.
    metrics_block = write_metrics_envelope(metrics_before, metrics_after)

    message = (
        f"{subject}\n\n" + "\n\n".join(body_parts) + "\n\n" + trailers + "\n\n" + metrics_block
    )
    return _commit_on_branch(message=message, branch=branch, tree=tree, cwd=cwd)


def commit_abandoned(
    *,
    run_id: str,
    experiment_id: str,
    envelope: AbandonedEnvelope,
    measured_parent: str | None = None,
    primary_metric: str = "",
    primary_before: float | None = None,
    output_subpath: str = "",
    branch: str,
    cwd: Path,
) -> str:
    """Empty marker commit for an abandoned iteration (PRD #16 Slice 5).

    The marker keeps the tip's tree. The body is a fenced JSON block produced
    by ``abandon_envelope.write``; the ``CLO-Outcome: abandoned`` and
    ``CLO-Abandoned: <reason>`` trailers survive for cheap routing.
    ``CLO-Output-Dir`` (when set) lets forensic tooling locate iteration
    artifacts after the worktree is torn down. ``CLO-Measured-Parent``,
    ``CLO-Primary-Metric`` and ``CLO-Primary-Before`` record the measured
    parent. The caller passes the released envelope.
    """
    reason = envelope.reason
    subject = f"clo-abandoned: {experiment_id} ({reason})"

    body = write_abandon_envelope(envelope)

    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        "CLO-Outcome: abandoned",
        f"CLO-Abandoned: {reason}",
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if measured_parent:
        trailer_lines.append(f"CLO-Measured-Parent: {measured_parent}")
    if primary_metric:
        trailer_lines.append(f"CLO-Primary-Metric: {primary_metric}")
        before = "N/A" if primary_before is None else str(primary_before)
        trailer_lines.append(f"CLO-Primary-Before: {before}")
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    message = f"{subject}\n\n{body}\n\n" + "\n".join(trailer_lines)
    return _commit_on_branch(message=message, branch=branch, tree=None, cwd=cwd)


# ---------------------------------------------------------------------------
# Higher-level helpers (replace direct run_git calls in callers)
# ---------------------------------------------------------------------------


def add_and_commit(message: str, *, cwd: Path, paths: list[str] | None = None) -> str:
    repo = _repo(cwd)
    try:
        if paths:
            repo.git.add(*paths)
        else:
            repo.git.add("-A")
        repo.git.commit(allow_empty=True, m=message)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return repo.head.commit.hexsha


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
    repo = _repo(cwd)
    try:
        commits = list(repo.iter_commits(branch))
    except git.GitCommandError:
        return []

    commits.reverse()
    return [RawCommit(sha=c.hexsha, message=str(c.message)) for c in commits]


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


def interrupted_attempts(repo_path: Path, run_id: str) -> set[str]:
    """Attempts of ``run_id`` a killed process left a worktree for: ``baseline`` or ``exp-<n>``.

    A leftover worktree is the evidence that the attempt, and so its output, belongs to the run.
    """
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return set()
    pattern = re.compile(rf"wt-{re.escape(run_id)}-(exp-\d+|baseline)")
    return {
        match.group(1)
        for entry in worktrees_dir.iterdir()
        if entry.is_dir() and (match := pattern.fullmatch(entry.name))
    }


def discard_run_worktrees(repo_path: Path, run_id: str) -> list[Path]:
    """Remove the worktrees a killed attempt of ``run_id`` left behind.

    Matches ``wt-<run_id>-exp-<n>`` and the baseline worktree exactly, so ``run-1`` never matches ``run-10``.
    """
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return []
    pattern = re.compile(rf"wt-{re.escape(run_id)}-(?:exp-\d+|baseline)")
    discarded: list[Path] = []
    for entry in sorted(worktrees_dir.iterdir()):
        if entry.is_dir() and pattern.fullmatch(entry.name):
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
