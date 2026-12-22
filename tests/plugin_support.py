"""A fake domain plugin and the project and command helpers the ``clo run`` tests share.

``RecordingPlugin`` implements ``DomainPlugin`` and writes one small text output per execution. A
test subclasses it in its own module and points a project manifest at the subclass with
:func:`ref`, so the loader imports it the way it imports a real plugin. Every hook appends its
name to ``calls`` and keeps the request it received in ``seen``; ``tests/conftest.py`` clears both
before each test. No plugin here makes a model call.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.models.plugin import (
    CheckContext,
    DomainDescription,
    EvidenceReference,
    ExecutionRequest,
    ExecutionResult,
    GuidanceContext,
    Identity,
    Objection,
    Observation,
    ObservationRequest,
    OutputRecord,
    Role,
    SampleRecord,
)
from tests.git_helpers import add_and_commit, init_repo

_runner = CliRunner(mix_stderr=False)

OUTPUT_PATH = "outputs/sample-1/output-1.txt"
HELLO_DIGEST = "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
"""The SHA-256 of the bytes ``hello``, which the default output holds."""


class RecordingPlugin:
    description: ClassVar[DomainDescription] = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"), surface=["src"], row_kinds=[]
    )
    output_bytes: ClassVar[bytes] = b"hello"
    calls: ClassVar[list[str]] = []
    seen: ClassVar[dict[str, Any]] = {}

    def describe(self) -> DomainDescription:
        self.calls.append("describe")
        return self.description

    def guidance(self, role: Role, context: GuidanceContext) -> str:
        self.calls.append("guidance")
        return ""

    def check(self, diff: str, context: CheckContext) -> Sequence[Objection]:
        self.calls.append("check")
        return []

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.calls.append("execute")
        self.seen["execute"] = request
        tree = request.project_dir
        self.seen["tree"] = {
            "has_manifest": (tree / "clo" / "manifest.json").is_file(),
            "writable": bool(tree.stat().st_mode & 0o222),
        }
        return ExecutionResult(
            samples=[SampleRecord(sample_id="sample-1", index=1)],
            outputs=[write_output(request, self.output_bytes)],
        )

    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        self.calls.append("observe")
        self.seen["observe"] = request
        return []


def write_output(
    request: ExecutionRequest, data: bytes, *, path: str = OUTPUT_PATH, media_type: str = "text/plain"
) -> OutputRecord:
    """Write ``data`` under the attempt's evidence directory and return its output record."""
    target = request.evidence_dir / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return OutputRecord(
        output_id="output-1",
        sample_id="sample-1",
        media_type=media_type,
        evidence=EvidenceReference(
            path=path, media_type=media_type, digest=f"sha256:{hashlib.sha256(data).hexdigest()}"
        ),
    )


def reset_plugin_log() -> None:
    RecordingPlugin.calls.clear()
    RecordingPlugin.seen.clear()


def ref(plugin: type) -> str:
    """The manifest's ``plugin`` value for a class a test module defines."""
    return f"{plugin.__module__}:{plugin.__qualname__}"


def make_project(
    tmp_path: Path, plugin: str | None, *, files: dict[str, str] | None = None
) -> Path:
    """A committed project under ``tmp_path/project`` whose manifest names ``plugin``.

    Run output and worktrees are excluded from Git as ``clo start`` excludes them.
    """
    project = tmp_path / "project"
    project.mkdir()
    init_repo(project)
    manifest: dict[str, object] = {"id": "p", "name": "p"}
    if plugin is not None:
        manifest["plugin"] = plugin
    for rel, text in {"clo/manifest.json": json.dumps(manifest), **(files or {})}.items():
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_text(text)
    exclude = project / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("clo/output/\n.clo-worktrees/\n")
    add_and_commit("project", cwd=project)
    return project


def clo(project: Path, *args: str, request: object | None = None, stdin: str | None = None) -> Result:
    """Run ``clo <args> --project <project> --output json``.

    A ``request`` document is written beside the project, never inside it, and passed with
    ``--request``.
    """
    extra: list[str] = []
    if request is not None:
        path = project.parent / "request.json"
        path.write_text(json.dumps(request))
        extra = ["--request", str(path)]
    return _runner.invoke(
        app, [*args, "--project", str(project), "--output", "json", *extra], input=stdin
    )


def run(project: Path, request: object | None = None) -> Result:
    return clo(project, "run", request=request)


def document(result: Result) -> dict[str, Any]:
    """The one JSON document a success wrote to stdout."""
    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)  # type: ignore[no-any-return]


def error(result: Result, exit_code: int) -> dict[str, Any]:
    """The one error document a failure wrote to stderr, with nothing on stdout."""
    assert result.exit_code == exit_code, result.stdout + result.stderr
    assert result.stdout == ""
    return json.loads(result.stderr)  # type: ignore[no-any-return]
