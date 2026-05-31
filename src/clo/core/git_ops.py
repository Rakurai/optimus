from __future__ import annotations

import contextlib
import fnmatch
import shutil
from collections.abc import Generator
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
from clo.models.agents import FailedDirection, Lesson, MemoryUpdate
from clo.models.experiment import ExperimentRecord

__all__ = [
    "FAILED_DIRECTIONS_FILE",
    "LESSONS_FILE",
    "GitError",
    "RawCommit",
    "add_and_commit",
    "append_failed_directions",
    "append_lessons",
    "branch_exists",
    "checkout_branch",
    "checkout_paths",
    "cleanup_orphaned_worktrees",
    "commit_abandoned",
    "commit_experiment",
    "create_branch",
    "create_worktree",
    "current_branch",
    "experiment_branch_name",
    "generate_run_id",
    "get_commit_diff",
    "get_diff_stat",
    "get_diff_text",
    "get_experiment_log",
    "get_head_sha",
    "get_raw_experiment_commits",
    "init_repo",
    "list_branches",
    "read_failed_directions",
    "read_lessons",
    "remove_worktree",
    "worktree_context",
    "write_memory_update",
]


class GitError(Exception):
    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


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


def get_diff_stat(*, cwd: Path, baseline: str | None = None) -> list[str]:
    repo = _repo(cwd)
    try:
        output = repo.git.diff("--name-only", baseline or "HEAD")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    if not output:
        return []
    return str(output).splitlines()


def get_diff_text(*, cwd: Path, baseline: str | None = None) -> str:
    """Return the unified diff text against ``baseline`` (or HEAD if None).

    Includes both committed and uncommitted (working-tree + staged) changes,
    so the validator sees the iteration's full proposer-edit state regardless
    of whether the proposer committed.
    """
    repo = _repo(cwd)
    try:
        return str(repo.git.diff(baseline or "HEAD"))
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
    lesson: str = "",
    output_subpath: str = "",
    cwd: Path,
) -> str:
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
    ]
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    trailers = "\n".join(trailer_lines)

    message = f"{subject}\n\n" + "\n\n".join(body_parts) + "\n\n" + trailers

    repo = _repo(cwd)
    try:
        repo.git.add("-A")
        repo.git.commit(allow_empty=True, m=message)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return repo.head.commit.hexsha


def commit_abandoned(
    *,
    run_id: str,
    experiment_id: str,
    envelope: AbandonedEnvelope,
    output_subpath: str = "",
    cwd: Path,
) -> str:
    """Marker commit for an abandoned iteration (PRD #16 Slice 5).

    The body is a fenced JSON block produced by ``abandon_envelope.write``;
    the ``CLO-Outcome: abandoned`` and ``CLO-Abandoned: <reason>`` trailers
    survive for cheap routing. ``CLO-Output-Dir`` (when set) lets forensic
    tooling locate iteration artifacts after the worktree is torn down.
    """
    reason = envelope.reason
    subject = f"clo-abandoned: {experiment_id} ({reason})"

    body = write_abandon_envelope(envelope)

    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        "CLO-Outcome: abandoned",
        f"CLO-Abandoned: {reason}",
    ]
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    message = f"{subject}\n\n{body}\n\n" + "\n".join(trailer_lines)

    repo = _repo(cwd)
    try:
        repo.git.add("-A")
        repo.git.commit(allow_empty=True, m=message)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return repo.head.commit.hexsha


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


def checkout_paths(ref: str, paths: list[str], *, cwd: Path) -> None:
    repo = _repo(cwd)
    try:
        repo.git.checkout(ref, "--", *paths)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def list_branches(pattern: str, *, cwd: Path) -> list[str]:
    repo = _repo(cwd)
    return sorted(h.name for h in repo.heads if fnmatch.fnmatch(h.name, pattern))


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


def create_worktree(repo_path: Path, branch: str, worktree_name: str) -> Path:
    worktree_dir = repo_path / ".clo-worktrees" / worktree_name
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    repo = _repo(repo_path)
    try:
        repo.git.worktree("add", "--detach", str(worktree_dir), branch)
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


@contextmanager
def worktree_context(repo_path: Path, branch: str, name: str) -> Generator[Path]:
    worktree_path = create_worktree(repo_path, branch, name)
    try:
        yield worktree_path
    finally:
        remove_worktree(repo_path, worktree_path)


# ---------------------------------------------------------------------------
# Memory I/O
# ---------------------------------------------------------------------------

LESSONS_FILE = "clo/memory/lessons.md"
FAILED_DIRECTIONS_FILE = "clo/memory/failed_directions.md"


def read_lessons(repo_path: Path) -> str:
    path = repo_path / LESSONS_FILE
    if path.exists():
        return path.read_text()
    return ""


def read_failed_directions(repo_path: Path) -> str:
    path = repo_path / FAILED_DIRECTIONS_FILE
    if path.exists():
        return path.read_text()
    return ""


def append_lessons(repo_path: Path, lessons: list[Lesson]) -> None:
    if not lessons:
        return
    path = repo_path / LESSONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else ""
    new_entries = "\n".join(f"## {lesson.title}\n\n{lesson.body}\n" for lesson in lessons)
    path.write_text(existing + new_entries + "\n")


def append_failed_directions(repo_path: Path, directions: list[FailedDirection]) -> None:
    if not directions:
        return
    path = repo_path / FAILED_DIRECTIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else ""
    new_entries = "\n".join(f"## {d.title}\n\n{d.body}\n\nReason: {d.reason}\n" for d in directions)
    path.write_text(existing + new_entries + "\n")


def write_memory_update(repo_path: Path, update: MemoryUpdate) -> None:
    append_lessons(repo_path, update.lessons)
    append_failed_directions(repo_path, update.failed_directions)
