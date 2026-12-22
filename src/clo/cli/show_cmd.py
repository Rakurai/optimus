from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from pydantic import JsonValue

from clo.cli.abandon_render import format_detail, format_score
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    exit_with_error,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.cli.constraint_render import constraint_line
from clo.cli.evidence import evidence_available
from clo.cli.record_json import record_json
from clo.cli.request_document import merge_flags, read_request
from clo.core.batches import batches_at, entry_of, unreadable_batches, validate_combine
from clo.core.combined import combine_batches
from clo.core.git_ops import GitError, get_card, get_commit_diff, resolve_commit
from clo.core.operation_error import OperationError
from clo.core.rubric import read_rubric
from clo.models.caller import BatchesResult


def _vector(values: dict[str, float]) -> str:
    return ", ".join(f"{name}={value:g}" for name, value in values.items())


def _request_errors(document: dict[str, JsonValue]) -> list[JsonValue]:
    """The field errors of a batches-view request apart from ``combine``, all listed together."""
    errors: list[JsonValue] = []

    def add(path: str, code: str, correction: str) -> None:
        errors.append({"path": path, "code": code, "correction": correction})

    if "ref" not in document:
        add("ref", "FIELD_REQUIRED", "Give the revision as the argument or the ref key.")
    elif not isinstance(document["ref"], str):
        add("ref", "FIELD_TYPE", "Give ref as a revision string.")
    if document.get("view", "batches") != "batches":
        add("view", "FIELD_VALUE", "Only the batches view is answered so far.")
    for key in document:
        if key == "path":
            add(key, "FIELD_COMBINATION", "Remove path; it belongs to the artifact view.")
        elif key not in ("ref", "view", "combine"):
            add(key, "FIELD_UNKNOWN", "Remove it; show reads ref, view and combine.")
    return errors


def _invalid(errors: list[JsonValue]) -> OperationError:
    return OperationError(
        "INVALID_REQUEST",
        "input",
        "The request cannot be used.",
        "Correct the listed fields and run again.",
        {"errors": errors},
    )


def _batches_view(
    ref: str | None,
    project: Path,
    view: str | None,
    request: str | None,
    combine: list[str] | None,
) -> BatchesResult:
    """The batches recorded at ``ref`` and, when asked, their combined view; reads only."""
    document = merge_flags(
        read_request(request),
        {"ref": ref, "view": view, "combine": list(combine) if combine else None},
    )
    errors = _request_errors(document)
    if errors:
        raise _invalid(errors)
    ref = str(document["ref"])
    try:
        revision = resolve_commit(ref, cwd=project)
    except GitError:
        revision = None
    if revision is None:
        raise OperationError(
            "REVISION_NOT_FOUND",
            "project_state",
            f"The revision {ref!r} names no commit in this project.",
            "Name a commit, tag or branch the project holds.",
            {"revision": ref},
        )
    stored = batches_at(project, revision)

    def add(path: str, code: str, correction: str) -> None:
        errors.append({"path": path, "code": code, "correction": correction})

    if "combine" in document:
        validate_combine(document["combine"], {batch.batch_id for batch in stored}, add)
    if errors:
        raise _invalid(errors)
    entries = [entry_of(project, batch) for batch in stored]
    combined = None
    named = document.get("combine")
    if isinstance(named, list):
        by_id = {entry.batch_id: entry for entry in entries}
        combined = combine_batches(
            revision,
            read_rubric(project, revision).summaries,
            [by_id[str(name)] for name in named],
        )
    return BatchesResult(batches=entries, combined=combined, warnings=unreadable_batches(project))


@app.command()
def show(
    sha: Annotated[
        str | None, typer.Argument(help="Commit that recorded the card, or the batches ref")
    ] = None,
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    project: Annotated[
        Path, typer.Option(help="Project directory for the batches view (default: cwd)")
    ] = Path(),
    view: Annotated[str | None, typer.Option(help="View to show: record or batches")] = None,
    combine: Annotated[
        list[str] | None,
        typer.Option(help="Batch id to include in the combined view; repeat for more"),
    ] = None,
    request: Annotated[
        str | None, typer.Option(help="Request document path, or - for stdin")
    ] = None,
) -> None:
    """Show one card's recorded facts and its changes against its parent commit."""
    if (view is not None and view != "record") or combine or request is not None:
        try:
            result = _batches_view(sha, project.resolve(), view, request, combine)
        except OperationError as error:
            exit_with_error(error, "show", output)
        if output == OutputFormat.json:
            typer.echo(result.model_dump_json(exclude_none=True, indent=2))
        else:
            output_result(result.model_copy(), output)
        return

    if sha is None:
        raise typer.BadParameter("Missing argument 'SHA'.", param_hint="SHA")
    base = Path(get_plugin_dir(plugin_dir))

    full = resolve_commit(sha, cwd=base)
    record = get_card(full, cwd=base) if full else None
    if full is None or record is None:
        output_error("NOT_FOUND", f"No card recorded by '{sha}'.", output)
        return

    available = evidence_available(record.evidence_ref, base)
    diff = get_commit_diff(full, cwd=base)

    if output == OutputFormat.json:
        data = record_json(record, available)
        if diff:
            data["diff"] = diff
        output_result(data, output)
        return

    lines = [
        f"Commit: {full}",
        f"Experiment: {record.experiment_id}",
        f"Outcome: {record.outcome}",
    ]
    if record.outcome == "abandoned":
        lines += [
            f"Stage: {record.abandon_stage or 'not recorded'}",
            f"Reason: {record.abandon_reason}",
            f"Detail: {format_detail(record)}",
        ]
    else:
        lines.append(f"Primary: {record.primary_metric} {format_score(record.primary_after)}")
        if record.metrics_after:
            lines.append(f"Metrics: {_vector(record.metrics_after)}")
        lines.append(f"Eligible: {'yes' if record.eligible else 'no'}")
    if record.request:
        lines.append(f"Request: {record.request}")
    if record.hypothesis:
        lines.append(f"Hypothesis: {record.hypothesis}")
    if (constraints := constraint_line(record.constraints)) is not None:
        lines.append(constraints)
    if record.evidence_ref is not None:
        lines.append(
            f"Evidence: {record.evidence_ref} ({'available' if available else 'unavailable'})"
        )
    if record.check_retries is not None:
        lines.append(f"Check retries: {record.check_retries}")
    if record.repairs is not None:
        lines.append(f"Repairs: {record.repairs}")
    if record.lesson:
        lines.append(f"Lesson: {record.lesson}")
    if diff:
        lines += ["", f"Diff:\n{diff}"]
    typer.echo("\n".join(lines))
