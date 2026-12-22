from __future__ import annotations

import contextlib
import os
import shutil
import stat
import tempfile
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import git

from clo.core.experiment_history import (
    RawCommit,
    derive_experiment_log,
    escape_narrative,
    goal_history,
    parse_commit_message,
    recent_cards,
)
from clo.core.metrics_envelope import write as write_metrics_envelope
from clo.models.experiment import ExperimentRecord

# Commit schema version stamped on every CLO commit. Readers branch on it
# when fields are added; absence means a pre-versioning commit.
CLO_SCHEMA_VERSION = 2

__all__ = [
    "BranchInUseError",
    "BranchMovedError",
    "DirtyCheckoutError",
    "GitError",
    "RawCommit",
    "branch_exists",
    "branch_tip",
    "commit_abandoned",
    "commit_experiment",
    "create_worktree",
    "delete_branch",
    "generate_run_id",
    "get_card",
    "get_commit_diff",
    "get_diff_stat",
    "get_diff_text",
    "get_experiment_log",
    "get_goal_history",
    "get_recent_cards",
    "is_ancestor",
    "latest_output_card",
    "read_blob",
    "refuse_any_checkout",
    "refuse_dirty_checkout",
    "refuse_other_checkout",
    "registered_worktrees",
    "remove_worktree",
    "repo_root",
    "resolve_commit",
    "snapshot_surface",
    "tree_of",
    "worktree_context",
]


class GitError(Exception):
    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class DirtyCheckoutError(Exception):
    """The branch is checked out here with uncommitted work, so a commit cannot follow it."""

    code = "DIRTY_CHECKOUT"

    def __init__(self, branch: str, status: str):
        self.branch = branch
        super().__init__(
            f"Branch {branch} is checked out here with uncommitted changes; commit or discard "
            f"them first:\n{status}"
        )

    @property
    def message(self) -> str:
        return str(self)


class BranchInUseError(Exception):
    """The branch is checked out in another worktree, which a commit would leave out of step."""

    code = "BRANCH_IN_USE"

    def __init__(self, branch: str, worktree: str):
        self.branch = branch
        super().__init__(f"Branch {branch} is checked out in another worktree: {worktree}")

    @property
    def message(self) -> str:
        return str(self)


class BranchMovedError(Exception):
    """A try's commit exists but could not become the branch tip; its output was kept."""

    code = "BRANCH_MOVED"

    def __init__(self, branch: str, sha: str, output_dir: Path | None = None):
        self.branch = branch
        self.sha = sha
        self.output_dir = output_dir
        super().__init__(branch)

    @property
    def message(self) -> str:
        where = f" Its output is in {self.output_dir}." if self.output_dir else ""
        return (
            f"Branch {self.branch} moved or changed during the run, so commit {self.sha} "
            f"was not added to it.{where} Merge that commit to keep the try."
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


def _add_surface_path(repo: git.Repo, rel: str, *, force: bool = False) -> None:
    """Stage ``rel`` in the current index; ignored files are skipped unless ``force``.

    Ignored files inside a surface directory are skipped by ``git add``. An
    explicitly named surface file that is ignored and not tracked is skipped
    too, so a ``.env`` or cache can never enter the recorded tree. A file the
    command supplied is forced in.
    """
    if force:
        repo.git.add("-f", "-A", "--", rel)
        return
    try:
        repo.git.add("-A", "--", rel)
    except git.GitCommandError as add_exc:
        try:
            repo.git.check_ignore("-q", "--", rel)
        except git.GitCommandError:
            raise add_exc from None


def snapshot_surface(
    worktree: Path, paths: Sequence[str], *, parent: str, supplied: Sequence[str] = ()
) -> str:
    """Return the sha of a tree holding ``parent``'s tree with ``paths`` re-read from disk.

    Works in a temporary index so the worktree's own index is untouched. Only the given paths
    change: each is staged from the worktree when it still exists and removed from the seeded
    index when it does not, so edits, additions and deletions all follow. Unrelated files, run
    output and ignored untracked files never enter the tree, except the ``supplied`` paths, which
    are always staged.
    """
    repo = _repo(worktree)
    root = Path(repo.working_tree_dir or worktree)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="clo-index-") as tmp,
            repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
        ):
            repo.git.read_tree(parent)
            for path in paths:
                rel = path.rstrip("/")
                if (root / rel).exists():
                    _add_surface_path(repo, rel, force=rel in supplied)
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


def branch_exists(branch: str, *, cwd: Path) -> bool:
    repo = _repo(cwd)
    return any(h.name == branch for h in repo.heads)


_ARTIFACT_EXCLUDES = (":(exclude)clo/traces", ":(exclude)clo/output")


def _diff_with_added_files(
    repo: git.Repo, baseline: str | None, supplied: Sequence[str], *diff_args: str
) -> str:
    """Diff the working tree against ``baseline`` including untracked, non-ignored files.

    The worktree's own index is untouched: the working tree is staged into a
    temporary index, and framework artifacts under ``clo/traces/`` and
    ``clo/output/`` are left out. A ``supplied`` file is staged even when ignored, as in
    :func:`snapshot_surface`.
    """
    with (
        tempfile.TemporaryDirectory() as tmp,
        repo.git.custom_environment(GIT_INDEX_FILE=str(Path(tmp) / "index")),
    ):
        repo.git.read_tree("HEAD")
        repo.git.add("-A", "--", ".", *_ARTIFACT_EXCLUDES)
        for rel in supplied:
            if (Path(repo.working_tree_dir or ".") / rel).exists():
                repo.git.add("-f", "--", rel)
        return str(repo.git.diff("--cached", *diff_args, baseline or "HEAD"))


def get_diff_stat(
    *, cwd: Path, baseline: str | None = None, supplied: Sequence[str] = ()
) -> list[str]:
    """Return changed paths against ``baseline`` (or HEAD), including added files."""
    repo = _repo(cwd)
    try:
        output = _diff_with_added_files(repo, baseline, supplied, "--name-only")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    return output.splitlines() if output else []


def get_diff_text(
    *, cwd: Path, baseline: str | None = None, supplied: Sequence[str] = ()
) -> str:
    """Return the unified diff text against ``baseline`` (or HEAD if None).

    Includes committed and uncommitted (working-tree, staged and untracked
    non-ignored) changes, so the Check stage sees the iteration's full
    edit state whether or not the model committed.
    """
    repo = _repo(cwd)
    try:
        return _diff_with_added_files(repo, baseline, supplied)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def read_blob(rev: str, path: str, *, cwd: Path) -> bytes | None:
    """The bytes of ``path`` at ``rev``, or ``None`` when ``rev`` has no such file."""
    try:
        return bytes(
            _repo(cwd).git.show(
                f"{rev}:{path}", stdout_as_string=False, strip_newline_in_stdout=False
            )
        )
    except git.GitCommandError:
        return None


def get_commit_diff(sha: str, *, cwd: Path) -> str:
    """The patch of commit ``sha`` against its first parent; empty for a root commit."""
    repo = _repo(cwd)
    try:
        return str(repo.git.diff(f"{sha}^1", sha)).rstrip("\n")
    except git.GitCommandError:
        return ""


def generate_run_id() -> str:
    now = datetime.now(UTC)
    return f"run-{now.strftime('%Y%m%d-%H%M%S')}"


def _sha(repo: git.Repo, rev: str) -> str:
    return str(repo.git.rev_parse("--verify", rev)).strip()


def branch_tip(branch: str, *, cwd: Path) -> str:
    """The commit the local ``branch`` points at."""
    try:
        return _sha(_repo(cwd), f"refs/heads/{branch}^{{commit}}")
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def _checked_out(repo: git.Repo, branch: str) -> bool:
    return not repo.head.is_detached and repo.active_branch.name == branch


def refuse_dirty_checkout(branch: str, *, cwd: Path) -> None:
    """Raise :class:`DirtyCheckoutError` when ``branch`` is checked out here with uncommitted work.

    Run output (``clo/output``) and ``.clo-worktrees`` are not work and are ignored.
    """
    repo = _repo(cwd)
    if not _checked_out(repo, branch):
        return
    status = str(
        repo.git.status(
            "--porcelain",
            "--untracked-files=all",
            "--",
            ".",
            ":(exclude)clo/output",
            ":(exclude).clo-worktrees",
        )
    )
    if status.strip():
        raise DirtyCheckoutError(branch, status)


def current_branch(cwd: Path) -> str | None:
    """The checked-out branch name, or ``None`` when ``HEAD`` is detached."""
    repo = _repo(cwd)
    return None if repo.head.is_detached else repo.active_branch.name


def changed_paths(cwd: Path) -> list[str]:
    """Uncommitted or untracked paths, ignoring run output and ``.clo-worktrees``."""
    status = str(
        _repo(cwd).git.status(
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--",
            ".",
            ":(exclude)clo/output",
            ":(exclude).clo-worktrees",
        )
    )
    paths: list[str] = []
    entries = iter(status.split("\0"))
    for entry in entries:
        if not entry:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            next(entries, None)
    return sorted(paths)


def _checkouts(repo: git.Repo, branch: str) -> list[str]:
    """The worktrees that have ``branch`` checked out."""
    listing = str(repo.git.worktree("list", "--porcelain"))
    found = []
    for block in listing.split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        if fields.get("branch") == f"refs/heads/{branch}":
            found.append(fields.get("worktree", ""))
    return found


def refuse_other_checkout(branch: str, *, cwd: Path) -> None:
    """Raise :class:`BranchInUseError` when ``branch`` is checked out in a worktree other than ``cwd``'s.

    Detached worktrees, such as the ones ``clo`` makes, do not count.
    """
    repo = _repo(cwd)
    here = Path(repo.working_tree_dir or cwd).resolve()
    for path in _checkouts(repo, branch):
        if Path(path).resolve() != here:
            raise BranchInUseError(branch, path)


def refuse_any_checkout(branch: str, *, cwd: Path) -> None:
    """Raise :class:`BranchInUseError` when ``branch`` is checked out in any worktree."""
    for path in _checkouts(_repo(cwd), branch):
        raise BranchInUseError(branch, path)


def repo_root(cwd: Path) -> Path:
    """The working tree directory of the repository that holds ``cwd``."""
    return Path(_repo(cwd).working_tree_dir or cwd)


def tree_of(rev: str, *, cwd: Path) -> str:
    """The tree sha of commit ``rev``."""
    return _sha(_repo(cwd), f"{rev}^{{tree}}")


def is_ancestor(ancestor: str, descendant: str, *, cwd: Path) -> bool:
    """Whether commit ``ancestor`` is ``descendant`` or reachable from it."""
    try:
        _repo(cwd).git.merge_base("--is-ancestor", ancestor, descendant)
    except git.GitCommandError:
        return False
    return True


def latest_output_card(branch: str, base: str, *, cwd: Path) -> tuple[ExperimentRecord, str] | None:
    """The newest result card with output among the commits ``branch`` adds to ``base``, with its tree.

    An abandoned try is a marker, not a result, and is skipped.
    """
    for commit in _repo(cwd).iter_commits(f"{base}..{branch}"):
        card = parse_commit_message(str(commit.message), sha=commit.hexsha)
        if card is not None and card.outcome != "abandoned" and card.output_subpath:
            return card, commit.tree.hexsha
    return None


def delete_branch(branch: str, tip: str, *, cwd: Path) -> None:
    """Delete ``branch`` only while it still points at ``tip``."""
    try:
        _repo(cwd).git.update_ref("-d", f"refs/heads/{branch}", tip)
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc


def _commit_on_branch(
    *, message: str, tree: str | None, tip: str, branch: str, cwd: Path
) -> str:
    """Commit ``tree`` (default: the tip's own tree) on top of ``tip`` and advance ``branch``.

    A branch checked out here follows with ``git merge --ff-only``, which refuses to overwrite
    local changes. Any other branch moves by compare-and-swap ``update_ref``.
    """
    repo = _repo(cwd)
    try:
        if tree is None:
            tree = _sha(repo, f"{tip}^{{tree}}")
        sha = str(repo.git.commit_tree(tree, "-p", tip, "-m", message)).strip()
    except git.GitCommandError as exc:
        raise _wrap_git_error(exc) from exc
    try:
        if _checked_out(repo, branch):
            repo.git.merge("--ff-only", sha)
        else:
            repo.git.update_ref(f"refs/heads/{branch}", sha, tip)
    except git.GitCommandError as exc:
        raise BranchMovedError(branch, sha) from exc
    return sha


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


REQUEST_LIMIT = 2000
"""The most characters of an instruction a commit keeps in its ``Request:`` section."""


def commit_experiment(
    *,
    run_id: str,
    experiment_id: str,
    hypothesis: str,
    primary_metric: str,
    primary_after: float | None,
    metrics_after: dict[str, float] | None = None,
    check_retries: int | None = None,
    repairs: int | None = None,
    constraints: Mapping[str, str] | None = None,
    evidence_ref: str | None = None,
    lesson: str = "",
    output_subpath: str = "",
    instruction: str | None = None,
    goal: str | None = None,
    subject: str | None = None,
    branch: str,
    tip: str,
    tree: str,
    cwd: Path,
) -> str:
    """Record one try on ``branch`` and return the new commit sha.

    A try with ``instruction`` is a change (``clo-change:``); one without is an experiment try
    (``clo-exp:``) and carries ``goal``. An explicit ``subject`` replaces the generated
    one. A try with no ``primary_after`` is recorded ``unscored``. ``tree`` is the surface tree captured before the render. Narrative sections are written only
    when supplied.
    """
    if subject is None:
        if instruction is not None:
            first_line = instruction.strip().splitlines()[0] if instruction.strip() else ""
            subject = f"clo-change: {first_line[:60]}"
        else:
            first_line = hypothesis.splitlines()[0] if hypothesis.strip() else ""
            subject = f"clo-exp: {first_line[:60]}"

    result_lines = [f"{key}: {value}" for key, value in (metrics_after or {}).items()]

    body_parts = []
    if instruction is not None and (request := instruction.strip()):
        if len(request) > REQUEST_LIMIT:
            request = request[:REQUEST_LIMIT] + "\n(cut)"
        body_parts.append(f"Request:\n{escape_narrative(request)}")
    if hypothesis.strip():
        body_parts.append(f"Hypothesis:\n{escape_narrative(hypothesis)}")
    if result_lines:
        body_parts.append("Result:\n" + "\n".join(result_lines))
    if lesson:
        body_parts.append(f"Lesson:\n{escape_narrative(lesson)}")

    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        f"CLO-Outcome: {'unscored' if primary_after is None else 'measured'}",
        f"CLO-Primary-Metric: {primary_metric}",
        *([f"CLO-Primary-After: {primary_after}"] if primary_after is not None else []),
        *_count_trailers(check_retries, repairs),
        *_constraint_trailers(constraints, evidence_ref),
        *([f"CLO-Goal: {goal}"] if goal else []),
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    trailers = "\n".join(trailer_lines)

    # The fenced metrics block follows the trailers, which end the narrative, so the block is
    # never read as prose.
    metrics_block = write_metrics_envelope(None, metrics_after)

    message = "\n\n".join([subject, *body_parts, trailers, metrics_block])
    return _commit_on_branch(message=message, tree=tree, tip=tip, branch=branch, cwd=cwd)


def commit_abandoned(
    *,
    run_id: str,
    experiment_id: str,
    reason: str,
    stage: str | None = None,
    hypothesis: str = "",
    attempts: int = 0,
    check_retries: int | None = None,
    repairs: int | None = None,
    evidence_ref: str | None = None,
    output_subpath: str = "",
    goal: str | None = None,
    branch: str,
    tip: str,
    tree: str | None = None,
    cwd: Path,
) -> str:
    """Empty marker commit for a failed experiment try; it keeps the parent's tree.

    The ``Hypothesis:`` section holds the idea. The trailers carry the outcome, the ``reason``,
    the ``stage``, the ``attempts`` that ran out and the Check retries and repairs that actually
    ran. No logs and no model output beyond the hypothesis are committed.
    """
    trailer_lines = [
        f"CLO-Run: {run_id}",
        f"CLO-Experiment: {experiment_id}",
        "CLO-Outcome: abandoned",
        f"CLO-Abandoned: {reason}",
        *([f"CLO-Stage: {stage}"] if stage else []),
        *([f"CLO-Goal: {goal}"] if goal else []),
        f"CLO-Schema: {CLO_SCHEMA_VERSION}",
    ]
    if attempts:
        trailer_lines.append(f"CLO-Attempts: {attempts}")
    trailer_lines.extend(_count_trailers(check_retries, repairs))
    trailer_lines.extend(_constraint_trailers(None, evidence_ref))
    if output_subpath:
        trailer_lines.append(f"CLO-Output-Dir: {output_subpath}")
    body = f"Hypothesis:\n{escape_narrative(hypothesis)}\n\n" if hypothesis.strip() else ""
    message = f"clo-abandoned: {experiment_id} ({reason})\n\n{body}" + "\n".join(trailer_lines)
    return _commit_on_branch(message=message, tree=tree, tip=tip, branch=branch, cwd=cwd)


# ---------------------------------------------------------------------------
# Experiment log (composed from git plumbing + pure parsing)
# ---------------------------------------------------------------------------


def _newest_first(branch: str, cwd: Path) -> Generator[RawCommit]:
    try:
        for commit in _repo(cwd).iter_commits(branch):
            yield RawCommit(sha=commit.hexsha, message=str(commit.message))
    except git.GitCommandError:
        return


def get_experiment_log(branch: str, *, cwd: Path) -> list[ExperimentRecord]:
    """Every card on ``branch``, oldest first."""
    return derive_experiment_log(list(_newest_first(branch, cwd))[::-1])


def get_card(sha: str, *, cwd: Path) -> ExperimentRecord | None:
    """The card recorded by commit ``sha``, or ``None`` when it is not a card."""
    try:
        commit = _repo(cwd).commit(sha)
    except (git.BadName, ValueError):
        return None
    return parse_commit_message(str(commit.message), sha=commit.hexsha)


def get_recent_cards(branch: str, count: int, *, cwd: Path) -> list[ExperimentRecord]:
    """The latest ``count`` cards on ``branch``, whatever made them, oldest first."""
    return recent_cards(_newest_first(branch, cwd), count)


def get_goal_history(branch: str, goal: str, *, cwd: Path) -> list[ExperimentRecord]:
    """The unbroken run of experiment tries at the tip of ``branch`` carrying ``goal``."""
    return goal_history(_newest_first(branch, cwd), goal)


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


def _restore_owner_write(tree: Path) -> None:
    """Give the owner write permission across ``tree``, leaving symbolic links alone.

    A killed ``clo run`` leaves its worktree read-only, directories included, and Git cannot
    force-remove such a tree.
    """
    paths = [tree]
    for directory, directories, files in os.walk(tree):
        paths.extend(Path(directory, entry) for entry in (*directories, *files))
    for path in paths:
        if path.is_symlink() or not path.exists():
            continue
        with contextlib.suppress(OSError):
            path.chmod(path.stat().st_mode | stat.S_IWUSR)


def remove_worktree(repo_path: Path, worktree_path: Path) -> None:
    if worktree_path.is_dir():
        _restore_owner_write(worktree_path)
    try:
        repo = _repo(repo_path)
        repo.git.worktree("remove", "--force", str(worktree_path))
    except GitError:
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        with contextlib.suppress(GitError, git.GitCommandError):
            _repo(repo_path).git.worktree("prune")


def registered_worktrees(repo_path: Path) -> list[Path]:
    """The directories in ``.clo-worktrees`` that Git has registered as worktrees.

    A look-alike directory Git does not know is not evidence of interrupted work and is left out.
    """
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return []
    listing = _repo(repo_path).git.worktree("list", "--porcelain")
    registered = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listing.splitlines()
        if line.startswith("worktree ")
    }
    return [
        entry
        for entry in sorted(worktrees_dir.iterdir())
        if entry.is_dir() and entry.resolve() in registered
    ]


@contextmanager
def worktree_context(repo_path: Path, start: str, name: str) -> Generator[Path]:
    worktree_path = create_worktree(repo_path, start, name)
    try:
        yield worktree_path
    finally:
        remove_worktree(repo_path, worktree_path)
