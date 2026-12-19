from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

import typer

from clo.adapters.base_adapter import PlatformFailure
from clo.adapters.registry import AdapterLoadError, load_adapter
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.directed import DirectedError, discover, reopen, review, run
from clo.core.directed_recovery import recover
from clo.core.directed_retry import retry
from clo.core.git_ops import GitError
from clo.core.plugin_context import PluginError
from clo.core.project_start import start_project
from clo.core.publication import (
    Acceptance,
    CheckoutObstructed,
    PublicationError,
    Receipt,
    publish,
    receipt,
)
from clo.models.directed import Attempt, DirectedReview, Iteration
from clo.models.domain import OutputSlot

direct_app = typer.Typer(
    name="direct", no_args_is_help=True, help="Review one exact change, then run it once."
)
app.add_typer(direct_app, name="direct")


def render_review(doc: DirectedReview) -> str:
    lines = [
        f"Base: {doc.base.commit} (requested '{doc.base.requested}')",
        f"Project head: {doc.project_head}",
        "Request: none; BASE runs unchanged"
        if doc.unchanged
        else f"Request: {json.dumps(doc.request, sort_keys=True)}",
        "",
        f"Actual change ({len(doc.difference.files)} file(s)):",
        *(f"  {f.change} {f.path}" for f in doc.difference.files),
        "",
        doc.difference.diff,
        "",
        f"Protected files: {len(doc.protected)} outside the scope, each digest recorded",
        "Allowed paths: " + (", ".join(doc.scope.allowed_paths) or "(none)"),
        *(
            ["Structural paths: " + (", ".join(doc.scope.structural_paths) or "(none)")]
            if doc.structural
            else []
        ),
        "Targets: " + (", ".join(doc.targets) or "(none)"),
        "Inputs:",
        *(f"  {i.slot}: {i.path} sha256 {i.sha256}" for i in doc.inputs),
        "Settings:",
        *(f"  {name} = {value}" for name, value in sorted(doc.settings.items())),
        "Seed: " + ", ".join(f"{k} {v}" for k, v in doc.seed.items()),
        f"Expected work: {doc.expected_work.submissions} submission(s), "
        f"{doc.expected_work.replicas} replica(s), {doc.expected_work.outputs} output(s)",
        f"Candidate: {doc.candidate_digest}",
        "",
    ]
    if doc.blockers:
        lines.append("Blockers (this candidate cannot be authorized):")
        lines.extend(f"  [{b.code}] {b.message}" for b in doc.blockers)
    else:
        lines.append("No blockers.")
    lines.append("Nothing was submitted; the project was not changed.")
    return "\n".join(lines)


def _reported_differently(doc: Iteration, attempt: Attempt) -> bool:
    if attempt.reported_settings is None:
        return False
    return (attempt.reported_settings, attempt.reported_seed) != (
        doc.reviewed_settings,
        doc.reviewed_seed,
    )


def _render_slot(slot: OutputSlot, file_status: Mapping[str, str]) -> str:
    if slot.file is not None:
        lost = file_status.get(slot.file, "verified") != "verified"
        return f"  {slot.slot}: {slot.file}" + (" (file lost or changed locally since)" if lost else "")
    if slot.failure is not None:
        reason = " ".join(slot.failure.split())
        return f"  {slot.slot}: (no file) failed at execution: {reason}"
    return f"  {slot.slot}: (no file)"


def render_iteration(doc: Iteration) -> str:
    attempt = doc.attempts[-1]
    banner = {
        "succeeded": "SUCCEEDED",
        "failed": "FAILED: the platform reported a failure; any partial output is kept",
        "partial": "PARTIAL: the platform settled the batch with failed members; "
        "not scored, not a success",
        "uncertain": "UNCERTAIN: the submission may have been accepted; it will not be resubmitted",
        "not_submitted": "NOT SUBMITTED: nothing reached the platform",
    }[doc.outcome]
    file_status = {f.path: f.status for f in attempt.files}
    lines = [
        f"Outcome: {banner}",
        f"Operation: {doc.operation_id}",
        f"Iteration: {doc.iteration_id}",
        f"Attempt: {attempt.attempt_id}",
        *(
            [
                "Earlier attempts (kept):",
                *(f"  {a.attempt_id}: {a.outcome}" for a in doc.attempts[:-1]),
            ]
            if len(doc.attempts) > 1
            else []
        ),
        f"Parent: {doc.parent.commit} (requested '{doc.parent.requested}')",
        f"Request: {json.dumps(doc.requested, sort_keys=True)}",
        f"Actual change: {len(doc.actual.files)} file(s)",
        *(f"  {f.change} {f.path}" for f in doc.actual.files),
        "Inputs:",
        *(f"  {i.slot}: {i.path} sha256 {i.sha256}" for i in doc.inputs),
        "Reviewed settings:",
        *(f"  {name} = {value}" for name, value in sorted(doc.reviewed_settings.items())),
        "Reviewed seed: " + ", ".join(f"{k} {v}" for k, v in doc.reviewed_seed.items()),
        *(
            [
                "Reported settings (differ from the reviewed ones):",
                *(f"  {n} = {v}" for n, v in sorted((attempt.reported_settings or {}).items())),
                "Reported seed: "
                + ", ".join(f"{k} {v}" for k, v in (attempt.reported_seed or {}).items()),
            ]
            if _reported_differently(doc, attempt)
            else []
        ),
        f"Submissions: {len(attempt.submissions)}",
        *(f"  replica {s.replica}: {s.state} {s.reference or '(no reference)'}" for s in attempt.submissions),
        "Realized seeds:",
        *(f"  replica {s.replica} {s.location}: {s.value}" for s in attempt.seeds),
        "Output slots:",
        *(_render_slot(o, file_status) for o in attempt.outputs),
        "Files:",
        *(f"  {f.path} sha256 {f.sha256 or '-'} {f.status}" for f in attempt.files),
    ]
    if attempt.detail:
        lines.append(attempt.detail)
    return "\n".join(lines)


def _read_object(path: str, what: str) -> dict[str, object]:
    try:
        document = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise ValueError(f"Cannot read the {what} file: {e}") from e
    if not isinstance(document, dict):
        raise ValueError(f"The {what} must be a JSON object")
    return document


@direct_app.command("start")
def start_cmd(
    platform: Annotated[str, typer.Option("--platform", help="Registered platform to start on")],
    project: Annotated[str, typer.Option("--project", help="Name of the new project")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Start an empty project: commit the platform's own manifest alone on main.

    The platform supplies the manifest in memory. Nothing is submitted, executed or assessed, and
    the starting commit is not an accepted result. A refusal exits 1 and leaves the directory as
    it was; an existing project is never overwritten.
    """
    root = Path(get_plugin_dir(plugin_dir))
    try:
        started = start_project(root, platform, project, load_adapter)
    except (PluginError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(
            {"commit": started.commit, "platform": started.platform, "project": started.project},
            output,
        )
    else:
        typer.echo(
            f"Started project {started.project} on platform {started.platform} "
            f"at commit {started.commit}"
        )


@direct_app.command("review")
def review_cmd(
    base: Annotated[str, typer.Option("--base", help="Commit to start from, however old")],
    request: Annotated[
        str | None, typer.Option("--request", help="JSON file describing the change")
    ] = None,
    unchanged: Annotated[
        bool, typer.Option("--unchanged", help="Review BASE as it is, with no edit")
    ] = False,
    structural: Annotated[
        bool,
        typer.Option(
            "--structural", help="Also offer the platform's structural paths to this change"
        ),
    ] = False,
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show the exact change a request makes on BASE and what executing it would do.

    With --unchanged nothing is edited, so the review shows no difference and the settings and
    inputs BASE would run with. With --structural the review also offers the paths the platform
    declares for a structural change, and run and retry authorize under that mode; a platform that
    declares none refuses it. Nothing is submitted, and the checkout, refs and ignored files
    stay as they are.
    """
    project = Path(get_plugin_dir(plugin_dir))
    if (request is not None) == unchanged:
        output_error("REQUEST_INVALID", "Give either --request or --unchanged", output)
        return
    if structural and unchanged:
        output_error("REQUEST_INVALID", "--structural cannot be combined with --unchanged", output)
        return
    try:
        document = {} if request is None else _read_object(request, "request")
    except ValueError as e:
        output_error("REQUEST_INVALID", str(e), output)
        return
    try:
        result = review(
            project, base, document, load_adapter, unchanged=unchanged, structural=structural
        )
    except (PluginError, DirectedError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_review(result))


@direct_app.command("run")
def run_cmd(
    review_file: Annotated[str, typer.Option("--review", help="The review document to authorize")],
    grant_file: Annotated[str, typer.Option("--grant", help="JSON file with the operator's grant")],
    operation: Annotated[str, typer.Option("--operation", help="Identity of this operation")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Execute the reviewed change once if the grant allows exactly it.

    Exit 0 means an iteration was returned; read its outcome, which may be failed or uncertain.
    Repeating the same request recovers the retained iteration and submits nothing. Any refusal
    exits 1 with nothing submitted. Search branches, the checkout and Main are untouched.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        review_doc = _read_object(review_file, "review")
    except ValueError as e:
        output_error("REVIEW_INVALID", str(e), output)
        return
    try:
        grant_doc = _read_object(grant_file, "grant")
    except ValueError as e:
        output_error("GRANT_INVALID", str(e), output)
        return
    try:
        result = run(project, review_doc, grant_doc, operation, load_adapter)
    except (PluginError, DirectedError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_iteration(result))


@direct_app.command("show")
def show_cmd(
    iteration: Annotated[str, typer.Option("--iteration", help="Stable identity of the iteration")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Read one retained iteration and check its files against their recorded digests.

    Reads only refs already in the repository: nothing is fetched, submitted or written.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        result = reopen(project, iteration)
    except DirectedError as e:
        output_error(e.code, e.message, output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_iteration(result))


@direct_app.command("list")
def list_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """List retained iterations from local branches and already fetched remote-tracking refs."""
    project = Path(get_plugin_dir(plugin_dir))
    try:
        found = discover(project)
    except DirectedError as e:
        output_error(e.code, e.message, output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result([s.model_dump(mode="json") for s in found], output)
    elif not found:
        typer.echo("No retained iterations.")
    else:
        for s in found:
            typer.echo(f"{s.iteration_id} {s.outcome} operation {s.operation_id} parent {s.parent.commit}")


@direct_app.command("recover")
def recover_cmd(
    iteration: Annotated[str, typer.Option("--iteration", help="Stable identity of the iteration")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Resolve an uncertain attempt from the platform's own record of its job.

    Asks the platform about the job the attempt journaled, never submits and needs no candidate
    checkout. Exit 0 means the iteration is returned with whatever outcome the platform's report
    supports, still uncertain when no job was acknowledged. A refusal exits 1 and leaves the
    record as it was.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        result = recover(project, iteration, load_adapter)
    except (PluginError, DirectedError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_iteration(result))


@direct_app.command("retry")
def retry_cmd(
    iteration: Annotated[str, typer.Option("--iteration", help="Stable identity of the iteration")],
    attempt: Annotated[str, typer.Option("--attempt", help="The failed attempt to retry")],
    review_file: Annotated[str, typer.Option("--review", help="The review the iteration ran under")],
    grant_file: Annotated[str, typer.Option("--grant", help="The grant the iteration ran under")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Start one new attempt under the same iteration after a known failure.

    Only the latest attempt, and only when its outcome is failed, can be retried, with the review
    and grant the iteration was authorized with, checked again against the project as it is. The
    new attempt is retained before the platform is called, and every earlier attempt stays. An
    uncertain or successful attempt is refused. Repeating the command starts nothing more: it
    returns the retained iteration. Any refusal exits 1 with nothing submitted.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        review_doc = _read_object(review_file, "review")
    except ValueError as e:
        output_error("REVIEW_INVALID", str(e), output)
        return
    try:
        grant_doc = _read_object(grant_file, "grant")
    except ValueError as e:
        output_error("GRANT_INVALID", str(e), output)
        return
    try:
        result = retry(project, iteration, attempt, review_doc, grant_doc, load_adapter)
    except (PluginError, DirectedError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_iteration(result))


def _emit_receipt(found: Receipt, output: OutputFormat) -> None:
    if output == OutputFormat.json:
        output_result(found, output)
    else:
        typer.echo(
            "\n".join(
                [
                    f"Commit: {found.commit}",
                    f"Parent: {found.parent}",
                    f"Tree: {found.tree}",
                    f"Iteration: {found.iteration_id}",
                    f"Attempt: {found.attempt_id}",
                ]
            )
        )


@direct_app.command("accept")
def accept_cmd(
    iteration: Annotated[str, typer.Option("--iteration", help="Stable identity of the iteration")],
    attempt: Annotated[str, typer.Option("--attempt", help="The successful attempt to accept")],
    expected_main: Annotated[
        str, typer.Option("--expected-main", help="The Main commit this approval was made against")
    ],
    acceptance: Annotated[
        Acceptance,
        typer.Option(
            "--acceptance",
            help="'first' for a project's first accepted result, 'advance' for an established Main",
        ),
    ],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Advance Main once to the exact result a successful attempt retained.

    Takes no tree: the commit holds the iteration's own retained candidate tree, and it is made
    only when --expected-main is both the actual Main and the iteration's starting commit.
    Exit 0 prints the publication receipt. Repeating an accepted identity with the same approval
    returns its receipt and changes nothing. Any refusal exits 1 and moves nothing. When the
    checkout cannot follow the advance the exit is 1 with CHECKOUT_OBSTRUCTED, naming the
    published commit and the obstructed paths. Nothing is submitted, edited or evaluated.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        found = publish(
            project,
            iteration_id=iteration,
            attempt_id=attempt,
            expected_main=expected_main,
            acceptance=acceptance,
        )
    except CheckoutObstructed as e:
        output_error(
            "CHECKOUT_OBSTRUCTED",
            f"Main was advanced to {e.receipt.commit}, but the checkout could not follow at: "
            + ", ".join(e.paths),
            output,
        )
        return
    except (PublicationError, DirectedError) as e:
        output_error(e.code, e.message, output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    _emit_receipt(found, output)


@direct_app.command("receipt")
def receipt_cmd(
    iteration: Annotated[str, typer.Option("--iteration", help="Stable identity of the iteration")],
    attempt: Annotated[str, typer.Option("--attempt", help="The attempt that was accepted")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Read back the publication Main's history records for an accepted attempt.

    Reads only the project's own history, whatever Main has become since. An identity Main does
    not record exits 1 with RECEIPT_NOT_FOUND.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        found = receipt(project, iteration_id=iteration, attempt_id=attempt)
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if found is None:
        output_error(
            "RECEIPT_NOT_FOUND",
            f"Main records no publication of attempt '{attempt}' of iteration '{iteration}'",
            output,
        )
        return
    _emit_receipt(found, output)
