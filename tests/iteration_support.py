"""Helpers for the iteration store tests: a started project, cards written through the store
writer and the CLI invocations that read them back.

The store is imported inside the helpers that need it so that a test of a reader that does not
write a card fails on behavior, not on a missing module.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from clo.cli.app import app
from clo.models.caller import Assignment
from clo.models.plugin import Identity, Question
from tests.plugin_support import PLUGIN_ID

cli = CliRunner(mix_stderr=False)

T0 = datetime(2026, 12, 28, 14, 0, tzinfo=UTC)
PLUGIN_AT_THE_TIME = Identity(plugin=PLUGIN_ID, revision="0.0.9")
QUESTION = Question(
    question_id="q1",
    text="Does the poster read well?",
    answer_type="boolean",
    source="vlm",
    subject_scope="output",
)


def start_project(tmp_path: Path, initial_artifact: Path | None = None) -> Path:
    """Start a project through the CLI in ``tmp_path/poster``; the minimal plugin must be installed."""
    folder = tmp_path / "poster"
    request: dict[str, str] = {"folder": str(folder), "name": "poster", "plugin": PLUGIN_ID}
    if initial_artifact is not None:
        request["initial_artifact"] = str(initial_artifact)
    path = tmp_path / "start-request.json"
    path.write_text(json.dumps(request))
    started = cli.invoke(app, ["start", "--request", str(path), "--output", "json"])
    assert started.exit_code == 0, started.stderr
    return folder


def assignment(branch: str = "main", **changes: object) -> Assignment:
    base = Assignment(branch=branch, questions=[QUESTION], sample_count=2)
    return base.model_copy(update=changes)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def accept(folder: Path, number: int = 0, **changes: object) -> str:
    """Accept a card on ``main`` started ``number`` minutes after ``T0``; return its ID."""
    from clo.core import iteration_store

    previous = changes.pop("previous", None)
    assert previous is None or isinstance(previous, str)
    branch = changes.pop("branch", "main")
    assert isinstance(branch, str)
    return iteration_store.accept_iteration(
        folder,
        assignment(branch, **changes),
        previous=previous,
        plugin=PLUGIN_AT_THE_TIME,
        started_at=at(number),
    )


def record_candidate(folder: Path, iteration: str, candidate: Path) -> Path:
    from clo.core import iteration_store

    return iteration_store.record_artifact(folder, iteration, candidate)


def update(folder: Path, iteration: str, **fields: object) -> None:
    from clo.core import iteration_store
    from clo.models.project import IterationUpdate

    iteration_store.update_iteration(folder, iteration, IterationUpdate(**fields))


def make_candidate(root: Path, text: str = "candidate\n") -> Path:
    """A directory artifact with a nested file, the shape of a checked candidate."""
    (root / "src").mkdir(parents=True)
    (root / "document.txt").write_text(text)
    (root / "src" / "extra.txt").write_text("extra\n")
    return root


def history(folder: Path, branch: str = "main", page: int | None = None):  # noqa: ANN201
    request: dict[str, object] = {"branch": branch}
    if page is not None:
        request["page"] = page
    path = folder.parent / "history-request.json"
    path.write_text(json.dumps(request))
    return cli.invoke(
        app, ["history", "--project", str(folder), "--request", str(path), "--output", "json"]
    )


def show(folder: Path, iteration: str):  # noqa: ANN201
    path = folder.parent / "show-request.json"
    path.write_text(json.dumps({"id": iteration}))
    return cli.invoke(
        app, ["show", "--project", str(folder), "--request", str(path), "--output", "json"]
    )


def status(folder: Path):  # noqa: ANN201
    return cli.invoke(app, ["status", "--project", str(folder), "--output", "json"])


def error_of(result) -> dict[str, object]:  # noqa: ANN001
    """The caller `Error` of a refused command: exit 1, one JSON object on stderr, no traceback."""
    assert result.exit_code == 1, result.stdout
    assert isinstance(result.exception, SystemExit), result.exception
    return json.loads(result.stderr)


def current_of(folder: Path, branch: str = "main") -> str | None:
    result = status(folder)
    assert result.exit_code == 0, result.stderr
    (found,) = [b for b in json.loads(result.stdout)["branches"] if b["name"] == branch]
    return found["current"]


def card_file(folder: Path, iteration: str) -> Path:
    return folder / "iterations" / f"{iteration}.json"


def add_branch(folder: Path, name: str) -> None:
    """Add a second branch to the root record, as the branching feature will."""
    path = folder / "project.json"
    record = json.loads(path.read_text())
    record["branches"].append({"name": name, "from": None, "current": None})
    path.write_text(json.dumps(record))
