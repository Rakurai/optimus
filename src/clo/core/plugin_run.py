"""``clo run`` on the current tree through a project's plugin (O4, G2).

The success path: read the manifest at ``HEAD``, load the plugin, ``describe``, materialize ``HEAD``
as a read-only detached worktree, ``execute`` once, ``observe`` once and report the outputs with
their local evidence. Neither a branch nor a commit is created and no model is called.
"""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue

from clo.core.active_operation import hold_project
from clo.core.git_ops import (
    GitError,
    changed_paths,
    create_worktree,
    current_branch,
    read_blob,
    remove_worktree,
    resolve_commit,
)
from clo.core.operation_error import OperationError
from clo.core.plugin_hooks import (
    DESCRIBE_DEADLINE_SECONDS,
    EXECUTE_DEADLINE_SECONDS,
    OBSERVE_DEADLINE_SECONDS,
    call_hook,
)
from clo.core.plugin_loader import load_plugin
from clo.core.project_lock import RunInProgressError
from clo.models.caller import Counts, RunResult
from clo.models.manifest import Manifest
from clo.models.plugin import (
    DomainDescription,
    DomainPlugin,
    ExecutionRequest,
    ObservationRequest,
    ObservedExecutionRequest,
)

MANIFEST_PATH = "clo/manifest.json"
RUBRIC_PATH = "clo/rubric.json"
RUBRIC_WARNING = "the project's rubric was not observed: this slice of clo run passes an empty rubric"


def run_on_current_tree(project: Path, request: Mapping[str, JsonValue]) -> RunResult:
    """Preflight, hold the project as its writer, then execute and observe once on ``HEAD``."""
    try:
        head = resolve_commit("HEAD", cwd=project)
    except GitError:
        head = None
    if head is None:
        raise OperationError(
            "NOT_A_PROJECT",
            "project_state",
            "The directory is not a repository with commits.",
            "Run clo start.",
            None,
        )
    if read_blob(head, MANIFEST_PATH, cwd=project) is None:
        raise OperationError(
            "NOT_A_PROJECT",
            "project_state",
            "The project has no clo/manifest.json at HEAD.",
            "Run clo start.",
            None,
        )
    run_id = _new_run_id()
    try:
        with hold_project(
            project,
            kind="run",
            run_id=run_id,
            branch=current_branch(project),
            events_file=f"clo/output/{run_id}/events.jsonl",
        ):
            _refuse_changes(project)
            return _run_held(project, request, head, run_id)
    except RunInProgressError as refused:
        active = refused.active
        details: dict[str, JsonValue] | None = None
        if active is not None:
            details = {
                "run_id": active.run_id,
                "kind": active.kind,
                "events_file": active.events_file,
            }
        raise OperationError(
            "RUN_IN_PROGRESS",
            "project_state",
            "Another clo command holds this project.",
            "Wait for it to finish; clo status names it.",
            details,
        ) from None


def _refuse_changes(project: Path) -> None:
    paths = changed_paths(project)
    if paths:
        raise OperationError(
            "DIRTY_CHECKOUT",
            "project_state",
            "The checkout has uncommitted changes.",
            "Commit or discard them, then run again.",
            {"paths": list(paths)},
        )


def _run_held(
    project: Path, request: Mapping[str, JsonValue], head: str, run_id: str
) -> RunResult:
    """Execute and observe the plugin once on ``head`` while the project is held."""
    blob = read_blob(head, MANIFEST_PATH, cwd=project)
    assert blob is not None
    plugin = load_plugin(Manifest.model_validate_json(blob))
    description = call_hook(
        "describe", plugin.describe, deadline_seconds=DESCRIBE_DEADLINE_SECONDS, stage="input"
    )

    count = request.get("count", 1)
    controls = request.get("execution_controls", {})
    settings = controls if isinstance(controls, dict) else {}
    warnings: list[str] = []
    if read_blob(head, RUBRIC_PATH, cwd=project) is not None:
        warnings.append(RUBRIC_WARNING)

    run_dir = _create_run_directory(project, run_id)
    execution_id, attempt_id = _new_id("exec"), _new_id("attempt")
    evidence_dir = run_dir / "evidence" / attempt_id
    evidence_dir.mkdir(parents=True)

    with _read_only_tree(project, head, f"wt-{run_id}") as tree:
        fields = {
            "project_dir": tree,
            "evidence_dir": evidence_dir,
            "execution_id": execution_id,
            "attempt_id": attempt_id,
            "rubric": [],
            "first_sample_index": 1,
            "count": count,
            "settings": settings,
            "deadline_seconds": EXECUTE_DEADLINE_SECONDS,
        }
        execution = ExecutionRequest(
            **fields, environment=_environment(description, "execute")
        )
        result = call_hook(
            "execute",
            lambda: plugin.execute(execution),
            deadline_seconds=EXECUTE_DEADLINE_SECONDS,
            stage="execution",
            cancel=_cancel_of(plugin),
        )
        observation = ObservationRequest(
            request=ObservedExecutionRequest(**fields),
            result=result,
            questions=[],
            environment=_environment(description, "observe"),
        )
        observations = call_hook(
            "observe",
            lambda: plugin.observe(observation),
            deadline_seconds=OBSERVE_DEADLINE_SECONDS,
            stage="observation",
        )

    return RunResult(
        run_id=run_id,
        pinned_revision=head,
        at=head,
        execution_id=execution_id,
        batch_id=_new_id("batch"),
        counts=Counts(
            samples_requested=int(count) if isinstance(count, int) else 1,
            samples_actual=len(result.samples),
            attempts=1,
            completed=1,
            abandoned=0,
        ),
        outputs=list(result.outputs),
        observations=list(observations),
        summaries=[],
        warnings=warnings,
    )


def _new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4)}"


def _cancel_of(plugin: DomainPlugin) -> Callable[[], object] | None:
    cancel = getattr(plugin, "cancel", None)
    return cancel if callable(cancel) else None


def _environment(description: DomainDescription, hook: str) -> dict[str, str]:
    """The declared variables for ``hook`` that the process environment holds."""
    return {
        declaration.name: os.environ[declaration.name]
        for declaration in description.environment
        if hook in declaration.hooks and declaration.name in os.environ
    }


def _new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{secrets.token_hex(3)}"


def _create_run_directory(project: Path, run_id: str) -> Path:
    """Reserve ``clo/output/<run_id>/`` with an exclusive ``mkdir``; the id is unique per run."""
    output = project / "clo" / "output"
    output.mkdir(parents=True, exist_ok=True)
    (output / run_id).mkdir()
    return output / run_id


@contextmanager
def _read_only_tree(project: Path, revision: str, name: str) -> Iterator[Path]:
    tree = create_worktree(project, revision, name)
    try:
        _set_writable(tree, writable=False)
        yield tree
    finally:
        _set_writable(tree, writable=True)
        remove_worktree(project, tree)


def _set_writable(tree: Path, *, writable: bool) -> None:
    """Add or remove write permission across ``tree``, leaving symbolic links alone."""
    write = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
    paths = [tree]
    for directory, directories, files in os.walk(tree):
        paths.extend(Path(directory, entry) for entry in (*directories, *files))
    if not writable:
        paths.reverse()
    for path in paths:
        if path.is_symlink() or not path.exists():
            continue
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IWUSR if writable else mode & ~write)
