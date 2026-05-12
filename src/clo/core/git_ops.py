from __future__ import annotations

import shutil
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from clo.core.experiment_history import (
    RawCommit,
    derive_best_experiment,
    derive_experiment_log,
    derive_stall_count,
    parse_commit_message,
)
from clo.models.agents import FailedDirection, Lesson, MemoryUpdate
from clo.models.experiment import ExperimentRecord

# Re-export for backwards compatibility with callers that import from git_ops
__all__ = [
    "GitError",
    "RawCommit",
    "run_git",
    "init_repo",
    "create_branch",
    "checkout_branch",
    "current_branch",
    "branch_exists",
    "get_head_sha",
    "get_diff_stat",
    "get_commit_diff",
    "generate_run_id",
    "experiment_branch_name",
    "commit_experiment",
    "get_raw_experiment_commits",
    "get_experiment_log",
    # Re-exported from experiment_history
    "parse_commit_message",
    "derive_best_experiment",
    "derive_stall_count",
    # Absorbed from isolation
    "create_worktree",
    "remove_worktree",
    "cleanup_orphaned_worktrees",
    "worktree_context",
    # Absorbed from memory
    "LESSONS_FILE",
    "FAILED_DIRECTIONS_FILE",
    "read_lessons",
    "read_failed_directions",
    "append_lessons",
    "append_failed_directions",
    "write_memory_update",
]


class GitError(Exception):
    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


# ---------------------------------------------------------------------------
# Git plumbing
# ---------------------------------------------------------------------------


def run_git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed: {result.stderr.strip()}",
            returncode=result.returncode,
            stderr=result.stderr.strip(),
        )
    return result.stdout.strip()


def init_repo(path: Path) -> None:
    run_git("init", cwd=path)
    run_git("config", "user.email", "clo@local", cwd=path)
    run_git("config", "user.name", "CLO", cwd=path)


def create_branch(branch: str, *, cwd: Path) -> None:
    run_git("checkout", "-b", branch, cwd=cwd)


def checkout_branch(branch: str, *, cwd: Path) -> None:
    run_git("checkout", branch, cwd=cwd)


def current_branch(*, cwd: Path) -> str:
    return run_git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)


def branch_exists(branch: str, *, cwd: Path) -> bool:
    try:
        run_git("rev-parse", "--verify", f"refs/heads/{branch}", cwd=cwd)
        return True
    except GitError:
        return False


def get_head_sha(*, cwd: Path) -> str:
    return run_git("rev-parse", "HEAD", cwd=cwd)


def get_diff_stat(*, cwd: Path, baseline: str | None = None) -> list[str]:
    if baseline:
        output = run_git("diff", "--name-only", baseline, cwd=cwd)
    else:
        output = run_git("diff", "--name-only", "HEAD", cwd=cwd)
    if not output:
        return []
    return output.splitlines()


def get_commit_diff(sha: str, *, cwd: Path) -> str:
    return run_git("show", "--format=", "--patch", sha, cwd=cwd)


def generate_run_id() -> str:
    now = datetime.now(timezone.utc)
    return f"run-{now.strftime('%Y%m%d-%H%M%S')}"


def experiment_branch_name(run_id: str) -> str:
    return f"clo/experiments/{run_id}"


def commit_experiment(
    *,
    run_id: str,
    experiment_id: str,
    passed: bool,
    hypothesis: str,
    change_description: str,
    primary_metric: str,
    primary_before: float | None,
    primary_after: float | None,
    metrics_before: dict[str, float] | None = None,
    metrics_after: dict[str, float] | None = None,
    lesson: str = "",
    failure_summary: str | None = None,
    cwd: Path,
) -> str:
    subject = f"clo-exp: {hypothesis[:60]}"

    result_lines = []
    if not passed and failure_summary:
        result_lines.append(failure_summary)
    elif metrics_before and metrics_after:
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

    trailers = "\n".join(
        [
            f"CLO-Run: {run_id}",
            f"CLO-Experiment: {experiment_id}",
            f"CLO-Passed: {str(passed).lower()}",
            f"CLO-Primary-Metric: {primary_metric}",
            f"CLO-Primary-Before: {primary_before_str}",
            f"CLO-Primary-After: {primary_after_str}",
        ]
    )

    message = f"{subject}\n\n" + "\n\n".join(body_parts) + "\n\n" + trailers

    run_git("add", "-A", cwd=cwd)
    run_git("commit", "--allow-empty", "-m", message, cwd=cwd)
    return get_head_sha(cwd=cwd)


# ---------------------------------------------------------------------------
# Experiment log (composed from git plumbing + pure parsing)
# ---------------------------------------------------------------------------


def get_raw_experiment_commits(branch: str, *, cwd: Path) -> list[RawCommit]:
    try:
        output = run_git(
            "log",
            branch,
            "--format=%H%n%B%n---END---",
            "--reverse",
            cwd=cwd,
        )
    except GitError:
        return []

    commits: list[RawCommit] = []
    entries = output.split("---END---")
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        lines = entry.splitlines()
        if not lines:
            continue
        sha = lines[0]
        message = "\n".join(lines[1:])
        commits.append(RawCommit(sha=sha, message=message))
    return commits


def get_experiment_log(branch: str, *, cwd: Path) -> list[ExperimentRecord]:
    raw = get_raw_experiment_commits(branch, cwd=cwd)
    return derive_experiment_log(raw)


# ---------------------------------------------------------------------------
# Worktree lifecycle (absorbed from isolation.py)
# ---------------------------------------------------------------------------


def create_worktree(repo_path: Path, branch: str, worktree_name: str) -> Path:
    worktree_dir = repo_path / ".clo-worktrees" / worktree_name
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    run_git("worktree", "add", "--detach", str(worktree_dir), branch, cwd=repo_path)
    return worktree_dir


def remove_worktree(repo_path: Path, worktree_path: Path) -> None:
    try:
        run_git("worktree", "remove", str(worktree_path), "--force", cwd=repo_path)
    except GitError:
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        try:
            run_git("worktree", "prune", cwd=repo_path)
        except GitError:
            pass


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
def worktree_context(repo_path: Path, branch: str, name: str) -> Generator[Path, None, None]:
    worktree_path = create_worktree(repo_path, branch, name)
    try:
        yield worktree_path
    finally:
        remove_worktree(repo_path, worktree_path)


# ---------------------------------------------------------------------------
# Memory I/O (absorbed from memory.py)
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
