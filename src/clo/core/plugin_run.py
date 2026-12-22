"""``clo run`` on the current tree through a project's plugin (O4, G2).

The success path: read the manifest at ``HEAD``, load the plugin, ``describe``, materialize ``HEAD``
as a read-only detached worktree, ``execute`` once, ``observe`` once and report the outputs with
their local evidence. Neither a branch nor a commit is created and no model is called.
"""

from __future__ import annotations

import os
import secrets
import shutil
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import NoReturn

from pydantic import JsonValue

from clo.core.active_operation import hold_project
from clo.core.batches import (
    batch_time,
    batches_at,
    earlier_answers_of,
    entry_of,
    next_sample_index,
    unreadable_batches,
    validate_combine,
    write_batch,
)
from clo.core.combined import combine_batches
from clo.core.events import EventWriter
from clo.core.git_ops import (
    GitError,
    branch_exists,
    changed_paths,
    create_worktree,
    current_branch,
    read_blob,
    registered_worktrees,
    remove_worktree,
    resolve_commit,
)
from clo.core.observations import NOT_RETURNED, complete_observations
from clo.core.operation_error import OperationError
from clo.core.plugin_hooks import (
    ANALYZE_DEADLINE_SECONDS,
    DESCRIBE_DEADLINE_SECONDS,
    EXECUTE_DEADLINE_SECONDS,
    OBSERVE_DEADLINE_SECONDS,
    call_hook,
)
from clo.core.plugin_loader import load_plugin
from clo.core.project_lock import RunInProgressError
from clo.core.rubric import load_rubric
from clo.core.summaries import summarize
from clo.models.batch import StoredBatch
from clo.models.caller import BatchCounts, Counts, RunResult
from clo.models.manifest import Manifest
from clo.models.plugin import (
    AnalysisRequest,
    AnalysisResult,
    DomainDescription,
    DomainPlugin,
    EarlierAnswer,
    ExecutionRequest,
    ExecutionResult,
    FailureFact,
    Observation,
    ObservationRequest,
    ObservedExecutionRequest,
    OutputRecord,
    Question,
    Subject,
)

MANIFEST_PATH = "clo/manifest.json"
REQUEST_KEYS = ("at", "count", "combine", "execution_controls", "inputs")


def run_on_current_tree(
    project: Path, request: Mapping[str, JsonValue], events: Path | None = None
) -> RunResult:
    """Preflight, hold the project as its writer, then execute and observe once.

    The revision is ``HEAD`` of the operator's checkout, or the one the request's ``at`` names; an
    ``at`` run never reads or requires a clean checkout. The run's progress is appended to
    ``events``, or to ``clo/output/<run_id>/events.jsonl`` when none is named.
    """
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
    at = request.get("at")
    revision = head
    if isinstance(at, str):
        try:
            resolved = resolve_commit(at, cwd=project)
        except GitError:
            resolved = None
        if resolved is None:
            raise OperationError(
                "REVISION_NOT_FOUND",
                "project_state",
                f"The revision {at!r} names no commit in this project.",
                "Name a commit, tag or branch the project holds.",
                {"revision": at},
            )
        revision = resolved
    if read_blob(revision, MANIFEST_PATH, cwd=project) is None:
        where = "HEAD" if revision == head and not isinstance(at, str) else f"revision {revision}"
        raise OperationError(
            "NOT_A_PROJECT",
            "project_state",
            f"The project has no clo/manifest.json at {where}.",
            "Run clo start.",
            None,
        )
    run_id = _new_run_id()
    try:
        return _run_identified(project, request, events, head, revision, run_id)
    except OperationError as ended:
        ended.run_id = run_id
        ended.pinned_revision = revision
        raise


def _known_branch(project: Path, at: object) -> str | None:
    """The branch the run is on: the checkout's with no ``at``, ``at`` only if it names a branch."""
    if not isinstance(at, str):
        return current_branch(project)
    return at if branch_exists(at, cwd=project) else None


def _run_identified(
    project: Path,
    request: Mapping[str, JsonValue],
    events: Path | None,
    head: str,
    revision: str,
    run_id: str,
) -> RunResult:
    """Hold the project and run once under ``run_id``; the caller stamps its identity on errors."""
    at = request.get("at")
    branch = _known_branch(project, at)
    events_name, events_path = _events_location(project, run_id, events, head)
    writer = EventWriter(events_path, run_id=run_id, operation="run")
    outcome: RunResult | OperationError
    try:
        with hold_project(
            project,
            kind="run",
            run_id=run_id,
            branch=branch,
            events_file=events_name,
            at=revision,
            pinned_revision=revision,
        ):
            try:
                _remove_run_orphans(project)
                if not isinstance(at, str):
                    _refuse_changes(project)
                outcome = _run_held(
                    project, request, revision, run_id, writer, events_name, branch
                )
            except OperationError as ended:
                outcome = ended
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
    if writer.started:
        try:
            _write_terminal(writer, outcome)
        except OSError:
            if isinstance(outcome, RunResult):
                outcome.warnings.append("infrastructure: could not write the event file")
    if isinstance(outcome, OperationError):
        raise outcome
    return outcome


def _events_location(
    project: Path, run_id: str, events: Path | None, head: str
) -> tuple[str, Path]:
    """The name a result and ``clo status`` report for the event file, and the file itself.

    A file inside the project is named relative to it with forward slashes; one outside is named as
    the caller gave it. An existing file that holds earlier evidence is refused, so a run never
    modifies it.
    """
    if events is None:
        name = f"clo/output/{run_id}/events.jsonl"
        return name, project / name
    path = Path(os.path.abspath(events))
    _require_appendable(path)
    _refuse_protected(project, path, head)
    for candidate, root in ((path, project), (path.resolve(), project.resolve())):
        if candidate.is_relative_to(root):
            return candidate.relative_to(root).as_posix(), path
    return str(events), path


OUTPUT_ROOT = ("clo", "output")


def _refuse_protected(project: Path, path: Path, head: str) -> None:
    """Refuse an existing ``--events`` file that is evidence, a recorded batch or tracked at HEAD."""
    if not path.is_file():
        return
    relative = _relative_by_identity(project.resolve(), path.resolve())
    if relative is not None:
        parts = relative.parts
        inside_run = parts[: len(OUTPUT_ROOT)] == OUTPUT_ROOT and len(parts) > len(OUTPUT_ROOT) + 1
        below_run = parts[len(OUTPUT_ROOT) + 1 :]
        recorded = inside_run and (
            (below_run[0] == "evidence" and len(below_run) > 1) or below_run == ("batch.json",)
        )
        if recorded or read_blob(head, relative.as_posix(), cwd=project) is not None:
            _refuse_events("Name a file that is not earlier evidence or tracked by Git.")


def _relative_by_identity(root: Path, resolved: Path) -> Path | None:
    """``resolved`` below ``root``, each component spelled as the directory itself spells it.

    A case-insensitive filesystem opens the same file under any casing, so the guard cannot trust
    the caller's spelling. Each component is matched to the directory entry that is the same file
    (``os.path.samestat``), found through that directory's listing: one listing per ancestor, not
    one stat per tracked file, and Git is then asked about the real spelling. ``None`` when the
    path is not below ``root``.
    """
    base = next((a for a in (resolved, *resolved.parents) if _same_file(a, root)), None)
    if base is None:
        return None
    current = root
    names: list[str] = []
    for part in resolved.relative_to(base).parts:
        actual = _entry_named(current, part)
        names.append(actual)
        current = current / actual
    return Path(*names)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _entry_named(directory: Path, name: str) -> str:
    """The entry of ``directory`` that is the same file as ``directory/name``, else ``name``."""
    try:
        wanted = os.stat(directory / name)
        entries = os.listdir(directory)
    except OSError:
        return name
    if name in entries:
        return name
    folded = name.casefold()
    candidates = [e for e in entries if e.casefold() == folded] or entries
    for entry in candidates:
        try:
            if os.path.samestat(wanted, os.stat(directory / entry)):
                return entry
        except OSError:
            continue
    return name


def _refuse_events(correction: str) -> NoReturn:
    raise OperationError(
        "INVALID_REQUEST",
        "input",
        "The request document cannot be used.",
        "Correct the request document and run again.",
        {"errors": [{"path": "events", "code": "FIELD_VALUE", "correction": correction}]},
    )


def _require_appendable(path: Path) -> None:
    """Refuse an ``--events`` path ``clo`` could not append to, before anything is created."""
    if path.exists():
        usable = path.is_file() and os.access(path, os.W_OK)
    else:
        ancestor = next(parent for parent in path.parents if parent.exists())
        usable = ancestor.is_dir() and os.access(ancestor, os.W_OK | os.X_OK)
    if not usable:
        _refuse_events("Name a file clo can append to, not a directory.")


def _write_terminal(writer: EventWriter, outcome: RunResult | OperationError) -> None:
    """End the stream once the project is released: finished, abandoned or halted."""
    if isinstance(outcome, RunResult):
        writer.write("operation_finished", {"disposition": "succeeded"})
    elif outcome.code == "EXECUTION_FAILED":
        payload: dict[str, JsonValue] = {
            "disposition": "abandoned",
            "code": outcome.code,
            "message": outcome.message,
            **_failures_of(outcome),
        }
        writer.write("operation_finished", payload)
    else:
        halted: dict[str, JsonValue] = {
            "code": outcome.code,
            "stage": outcome.stage,
            "message": outcome.message,
            "guidance": outcome.guidance,
            "continuation": "none",
            **_failures_of(outcome),
        }
        writer.write("operation_halted", halted)


def _failures_of(error: OperationError) -> dict[str, JsonValue]:
    """The ``failures`` entry of the error's details, as a payload fragment, or nothing."""
    if error.details is not None and "failures" in error.details:
        return {"failures": error.details["failures"]}
    return {}


def _remove_run_orphans(project: Path) -> None:
    """Remove the registered worktrees a killed ``clo run`` left; other kinds are not its own."""
    for tree in registered_worktrees(project):
        if tree.name.startswith("wt-run-"):
            remove_worktree(project, tree)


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
    project: Path,
    request: Mapping[str, JsonValue],
    head: str,
    run_id: str,
    events: EventWriter,
    events_name: str,
    branch: str | None,
) -> RunResult:
    """Execute and observe the plugin once on ``head`` while the project is held."""
    blob = read_blob(head, MANIFEST_PATH, cwd=project)
    assert blob is not None
    plugin = load_plugin(Manifest.model_validate_json(blob))
    try:
        description = call_hook(
            "describe",
            plugin.describe,
            deadline_seconds=DESCRIBE_DEADLINE_SECONDS,
            stage="project_state",
            accepts=lambda value: isinstance(value, DomainDescription),
        )
    except OperationError as exc:
        raise OperationError(
            "PLUGIN_UNAVAILABLE",
            "project_state",
            exc.message,
            "Repair the plugin's describe hook so that it returns its description.",
            exc.details,
        ) from exc
    earlier = batches_at(project, head)
    _validate_request(request, description, {batch.batch_id for batch in earlier})
    rubric = load_rubric(project, head, description)
    sources = _input_sources(request)
    _require_files(sources)

    count = request.get("count", 1)
    controls = request.get("execution_controls", {})
    settings = controls if isinstance(controls, dict) else {}
    warnings: list[str] = unreadable_batches(project)

    run_dir = _create_run_directory(project, run_id)
    execution_id, attempt_id = _new_id("exec"), _new_id("attempt")
    events.write(
        "operation_started",
        {
            **({} if branch is None else {"branch": branch}),
            "at": head,
            "pinned_revision": head,
            "events_file": events_name,
        },
    )
    evidence_dir = run_dir / "evidence" / attempt_id
    evidence_dir.mkdir(parents=True)
    inputs = _freeze_inputs(run_dir, description, sources)

    earlier_answers = earlier_answers_of(earlier) if description.reuse else []
    run_questions = [q for q in rubric.questions if q.source == "run"]
    with _read_only_tree(project, head, f"wt-{run_id}") as tree:
        fields = {
            "project_dir": tree,
            "evidence_dir": evidence_dir,
            "execution_id": execution_id,
            "attempt_id": attempt_id,
            "rubric": rubric.questions,
            "inputs": inputs,
            "first_sample_index": next_sample_index(earlier),
            "count": count,
            "earlier_answers": earlier_answers,
            "settings": settings,
            "deadline_seconds": EXECUTE_DEADLINE_SECONDS,
        }
        execution = ExecutionRequest(
            **fields, environment=_environment(description, "execute")
        )
        events.write(
            "execution_started",
            {"samples_requested": int(count) if isinstance(count, int) else 1},
            execution_id=execution_id,
            attempt_id=attempt_id,
        )
        result = call_hook(
            "execute",
            lambda: plugin.execute(execution),
            deadline_seconds=EXECUTE_DEADLINE_SECONDS,
            stage="execution",
            cancel=_cancel_of(plugin),
            accepts=lambda value: isinstance(value, ExecutionResult),
        )
        _escaping_evidence(result, evidence_dir)
        warnings.extend(_failure_warnings(result))
        _halt_on_failures(result)
        _write_outputs(events, result, execution_id, attempt_id, count)
        observation = ObservationRequest(
            request=ObservedExecutionRequest(**fields),
            result=result,
            questions=run_questions,
            environment=_environment(description, "observe"),
        )
        returned: list[Observation] = []
        missing_reason = NOT_RETURNED
        try:
            returned = list(
                call_hook(
                    "observe",
                    lambda: plugin.observe(observation),
                    deadline_seconds=OBSERVE_DEADLINE_SECONDS,
                    stage="observation",
                    accepts=_is_observations,
                )
            )
        except OperationError as exc:
            warnings.append(f"infrastructure: {exc.message}")
            missing_reason = "The plugin's observe hook failed, so no answer was returned."
        vlm_observations = _analyze_outputs(
            plugin,
            description,
            [q for q in rubric.questions if q.source == "vlm"],
            result,
            evidence_dir,
            execution_id,
            settings,
            warnings,
            earlier_answers,
        )

    observations = complete_observations(
        run_questions,
        execution_id=execution_id,
        result=result,
        returned=returned,
        identity=description.identity,
        settings=settings,
        missing_reason=missing_reason,
    )
    observations.extend(vlm_observations)

    _write_observations(events, observations, execution_id)
    summaries = summarize(rubric.summaries, observations)
    batch_id = _new_id("batch")
    requested = int(count) if isinstance(count, int) else 1
    stored = StoredBatch(
        batch_id=batch_id,
        run_id=run_id,
        attempt_id=attempt_id,
        execution_id=execution_id,
        at=head,
        time=batch_time(),
        counts=BatchCounts(
            samples_requested=requested,
            samples_actual=len(result.samples),
            completed=len({output.sample_id for output in result.outputs}),
        ),
        sampling_limitation=result.sampling_limitation,
        failures=list(result.failures),
        samples=list(result.samples),
        outputs=list(result.outputs),
        observations=observations,
        summaries=summaries,
    )
    write_batch(project, stored)
    combine = request.get("combine")
    combined = None
    if isinstance(combine, list):
        by_id = {batch.batch_id: batch for batch in earlier}
        named = [by_id[str(name)] for name in combine]
        combined = combine_batches(
            head,
            rubric.summaries,
            [entry_of(project, batch) for batch in [*named, stored]],
        )
    return RunResult(
        run_id=run_id,
        pinned_revision=head,
        at=head,
        execution_id=execution_id,
        batch_id=batch_id,
        counts=Counts(
            samples_requested=requested,
            samples_actual=len(result.samples),
            attempts=1,
            completed=len({output.sample_id for output in result.outputs}),
            abandoned=0,
        ),
        sampling_limitation=result.sampling_limitation,
        outputs=list(result.outputs),
        observations=observations,
        summaries=summaries,
        combined=combined,
        failures=list(result.failures),
        warnings=warnings,
    )


def _write_outputs(
    events: EventWriter,
    result: ExecutionResult,
    execution_id: str,
    attempt_id: str,
    count: JsonValue,
) -> None:
    """One ``sample_available`` per sample in order, each followed by its outputs, then the rest."""
    requested = int(count) if isinstance(count, int) else 1
    listed = {sample.sample_id for sample in result.samples}
    identities = {"execution_id": execution_id, "attempt_id": attempt_id}
    for actual, sample in enumerate(result.samples, start=1):
        events.write(
            "sample_available",
            {"samples_requested": requested, "samples_actual": actual},
            sample_id=sample.sample_id,
            **identities,
        )
        for output in result.outputs:
            if output.sample_id == sample.sample_id:
                _write_output(events, output, identities)
    for output in result.outputs:
        if output.sample_id not in listed:
            _write_output(events, output, identities)


def _write_output(events: EventWriter, output: OutputRecord, identities: dict[str, str]) -> None:
    events.write(
        "output_available",
        {"output": output.model_dump(mode="json", exclude_none=True), "provisional": True},
        sample_id=output.sample_id,
        output_id=output.output_id,
        **identities,
    )


def _write_observations(
    events: EventWriter, observations: list[Observation], execution_id: str
) -> None:
    """One ``observation_available`` per stored observation, in stored order."""
    for observation in observations:
        subject = observation.subject
        events.write(
            "observation_available",
            {"observation": observation.model_dump(mode="json", exclude_none=True)},
            execution_id=execution_id,
            sample_id=subject.sample_id,
            output_id=subject.output_id,
        )


NO_ANALYZE = "The plugin defines no analyze hook, so no answer was returned."
ANALYZE_FAILED = "The plugin's analyze hook failed, so no answer was returned."


def _analyze_outputs(
    plugin: DomainPlugin,
    description: DomainDescription,
    questions: list[Question],
    result: ExecutionResult,
    evidence_dir: Path,
    execution_id: str,
    settings: dict[str, JsonValue],
    warnings: list[str],
    earlier_answers: list[EarlierAnswer],
) -> list[Observation]:
    """One observation per ``vlm`` question and output, asking ``analyze`` once per output.

    Each call receives only the earlier answers recorded for the analyzed output's bytes.
    """
    if not questions:
        return []
    analyze = getattr(plugin, "analyze", None)
    stored: list[Observation] = []
    for output in result.outputs:
        subject = Subject(
            execution_id=execution_id, sample_id=output.sample_id, output_id=output.output_id
        )
        returned: list[Observation] = []
        reason = NOT_RETURNED
        if not callable(analyze):
            reason = NO_ANALYZE
        else:
            request = AnalysisRequest(
                output=output,
                path=(evidence_dir / output.evidence.path).resolve(),
                questions=questions,
                earlier_answers=[
                    answer
                    for answer in earlier_answers
                    if answer.content_digest == output.content_digest
                ],
                deadline_seconds=ANALYZE_DEADLINE_SECONDS,
                environment=_environment(description, "analyze"),
            )
            try:
                analysis = call_hook(
                    "analyze",
                    partial(analyze, request),
                    deadline_seconds=ANALYZE_DEADLINE_SECONDS,
                    stage="observation",
                    accepts=lambda value: isinstance(value, AnalysisResult),
                )
                returned = [
                    answer.model_copy(update={"subject": subject})
                    for answer in analysis.observations
                ]
            except OperationError as exc:
                warnings.append(f"infrastructure: {exc.message}")
                reason = ANALYZE_FAILED
        stored.extend(
            complete_observations(
                questions,
                execution_id=execution_id,
                result=result.model_copy(update={"outputs": [output]}),
                returned=returned,
                identity=description.identity,
                settings=settings,
                missing_reason=reason,
            )
        )
    return stored


def _validate_request(
    request: Mapping[str, JsonValue], description: DomainDescription, batch_ids: set[str]
) -> None:
    """Refuse a request this slice or the plugin's description cannot honor, listing every field."""
    errors: list[dict[str, JsonValue]] = []

    def add(path: str, code: str, correction: str) -> None:
        errors.append({"path": path, "code": code, "correction": correction})

    for key in request:
        if key not in REQUEST_KEYS:
            add(key, "FIELD_UNKNOWN", f"Remove {key}; the request keys are {', '.join(REQUEST_KEYS)}.")
    if "combine" in request:
        validate_combine(request["combine"], batch_ids, add)
    if "at" in request and not isinstance(request["at"], str):
        add("at", "FIELD_TYPE", "Give at as a revision string.")
    if "count" in request:
        count = request["count"]
        if isinstance(count, bool) or not isinstance(count, int):
            add("count", "FIELD_TYPE", "Give count as an integer.")
        elif count < 1:
            add("count", "FIELD_BOUNDS", "Give a count of at least 1.")
    if "execution_controls" in request:
        controls = request["execution_controls"]
        if not isinstance(controls, dict):
            add("execution_controls", "FIELD_TYPE", "Give execution_controls as an object.")
        else:
            declared = {
                control["name"]
                for control in description.execution_controls
                if isinstance(control, dict) and isinstance(control.get("name"), str)
            }
            for name in controls:
                if name not in declared:
                    add(
                        f"execution_controls.{name}",
                        "ID_UNKNOWN",
                        "Name a control the plugin declares: "
                        + (", ".join(sorted(map(str, declared))) or "it declares none")
                        + ".",
                    )
    _validate_inputs(request, description, add)
    if errors:
        raise OperationError(
            "INVALID_REQUEST",
            "input",
            "The request is not valid for this plugin.",
            "Correct the listed fields and run again.",
            {"errors": list(errors)},
        )


def _validate_inputs(
    request: Mapping[str, JsonValue],
    description: DomainDescription,
    add: Callable[[str, str, str], None],
) -> None:
    """Add a field error for each supplied input the description does not accept."""
    supplied = request.get("inputs", {})
    if not isinstance(supplied, dict):
        add("inputs", "FIELD_TYPE", "Give inputs as an object mapping input names to path lists.")
        return
    declared = {declaration.name: declaration for declaration in description.inputs}
    for name, paths in supplied.items():
        where = f"inputs.{name}"
        if name not in declared:
            add(
                where,
                "INPUT_UNDECLARED",
                "Name an input the plugin declares: "
                + (", ".join(sorted(declared)) or "it declares none")
                + ".",
            )
        elif not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            add(where, "FIELD_TYPE", "Give the input as a list of path strings.")
        elif declared[name].kind == "file" and len(paths) != 1:
            add(where, "FIELD_BOUNDS", "Give exactly one path for a file input.")
        elif declared[name].kind == "directory" and not paths:
            add(where, "FIELD_BOUNDS", "Give at least one path for a directory input.")
        elif len({Path(str(p)).name for p in paths}) != len(paths):
            add(where, "FIELD_COMBINATION", "Give files with distinct base names.")
    for name, declaration in declared.items():
        if declaration.required and name not in supplied:
            add(f"inputs.{name}", "FIELD_REQUIRED", f"Supply the required input {name}.")


def _input_sources(request: Mapping[str, JsonValue]) -> dict[str, list[Path]]:
    """The validated request's input paths by name."""
    supplied = request.get("inputs", {})
    assert isinstance(supplied, dict)
    return {
        name: [Path(str(path)) for path in paths]
        for name, paths in supplied.items()
        if isinstance(paths, list)
    }


def _require_files(sources: Mapping[str, list[Path]]) -> None:
    missing: list[JsonValue] = [
        str(path) for paths in sources.values() for path in paths if not path.is_file()
    ]
    if missing:
        raise OperationError(
            "INVALID_FILE",
            "input",
            "A supplied input path is not an existing file.",
            "Give the path of an existing file.",
            {"paths": missing},
        )


def _freeze_inputs(
    run_dir: Path, description: DomainDescription, sources: Mapping[str, list[Path]]
) -> dict[str, Path]:
    """Copy each input under ``inputs/<name>/<base name>`` and map the name to its frozen path."""
    kinds = {declaration.name: declaration.kind for declaration in description.inputs}
    frozen: dict[str, Path] = {}
    for name, paths in sources.items():
        directory = run_dir / "inputs" / name
        directory.mkdir(parents=True)
        for path in paths:
            shutil.copyfile(path, directory / path.name)
        frozen[name] = directory / paths[0].name if kinds[name] == "file" else directory
    return {name: path.resolve() for name, path in frozen.items()}


def _escaping_evidence(result: ExecutionResult, evidence_dir: Path) -> None:
    """Reject an output whose evidence path is absolute or leaves the evidence directory."""
    root = evidence_dir.resolve()
    for output in result.outputs:
        path = output.evidence.path
        if Path(path).is_absolute() or not (root / path).resolve().is_relative_to(root):
            raise OperationError(
                "INFRASTRUCTURE_UNAVAILABLE",
                "execution",
                f"The plugin recorded evidence for output {output.output_id} outside the "
                "evidence directory.",
                "Record evidence paths relative to the attempt's evidence directory.",
                {"output_id": output.output_id},
            )


def _failure_warnings(result: ExecutionResult) -> list[str]:
    return [f"{fact.responsibility}: {fact.message}" for fact in result.failures]


def _halt_on_failures(result: ExecutionResult) -> None:
    """End the run when failures left no output: infrastructure halts, a candidate abandons."""
    if result.outputs or not result.failures:
        return
    infrastructure = [f for f in result.failures if f.responsibility == "infrastructure"]
    if infrastructure:
        kinds = [fact.kind for fact in infrastructure]
        authentication = "authentication_failed" in kinds
        raise OperationError(
            "AUTHENTICATION_FAILED" if authentication else "INFRASTRUCTURE_UNAVAILABLE",
            "execution",
            "The plugin could not authenticate." if authentication else infrastructure[0].message,
            "Check the plugin's credentials and services, then run again."
            if authentication
            else "Check the services the plugin depends on, then run again.",
            {"failures": [_fact_json(fact) for fact in infrastructure]},
        )
    raise OperationError(
        "EXECUTION_FAILED",
        "execution",
        "The execution failed and produced no output.",
        "Review the failure facts and the evidence they cite.",
        {"failures": [_fact_json(fact) for fact in result.failures]},
    )


def _fact_json(fact: FailureFact) -> JsonValue:
    return fact.model_dump(mode="json", exclude_none=True)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4)}"


def _is_observations(value: object) -> bool:
    """Whether an ``observe`` return is a sequence, not text, of ``Observation`` values."""
    return (
        isinstance(value, Sequence)
        and not isinstance(value, str | bytes)
        and all(isinstance(item, Observation) for item in value)
    )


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
