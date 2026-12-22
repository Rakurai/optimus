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
from typing import Any, ClassVar, Literal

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
        marker = tree / "marker.txt"
        self.seen["marker"] = marker.read_text() if marker.is_file() else None
        return ExecutionResult(
            samples=[SampleRecord(sample_id="sample-1", index=1)],
            outputs=[write_output(request, self.output_bytes)],
        )

    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        self.calls.append("observe")
        self.seen["observe"] = request
        return []


class SamplingPlugin(RecordingPlugin):
    """Realizes the requested samples, one output each, up to ``realizable`` of them.

    Sample ``i`` is ``sample-<i>`` with index ``i``, counted from ``first_sample_index``, and holds
    ``outputs_per_sample`` outputs. A subclass sets ``realizable`` and ``limitation`` as its test
    needs; ``None`` means every requested sample is realized.
    """

    realizable: ClassVar[int | None] = None
    limitation: ClassVar[Literal["single_realization"] | None] = None
    outputs_per_sample: ClassVar[int] = 1

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        count = request.count if self.realizable is None else min(request.count, self.realizable)
        indexes = range(request.first_sample_index, request.first_sample_index + count)
        samples = [SampleRecord(sample_id=f"sample-{i}", index=i) for i in indexes]
        outputs = [
            write_output(
                request,
                f"sample {i} output {n}".encode(),
                path=f"outputs/sample-{i}/output-{n}.txt",
                output_id=f"output-{i}-{n}",
                sample_id=f"sample-{i}",
            )
            for i in indexes
            for n in range(1, self.outputs_per_sample + 1)
        ]
        return ExecutionResult(
            samples=samples, outputs=outputs, sampling_limitation=self.limitation
        )


def write_output(
    request: ExecutionRequest,
    data: bytes,
    *,
    path: str = OUTPUT_PATH,
    media_type: str = "text/plain",
    output_id: str = "output-1",
    sample_id: str = "sample-1",
) -> OutputRecord:
    """Write ``data`` under the attempt's evidence directory and return its output record."""
    target = request.evidence_dir / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return OutputRecord(
        output_id=output_id,
        sample_id=sample_id,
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


def project_history(tmp_path: Path, revisions: Sequence[dict[str, str]]) -> tuple[Path, list[str]]:
    """A repository whose commits each hold the given files, oldest first, with run output excluded.

    A revision's files are written over the previous ones, so give ``clo/manifest.json`` in every
    revision a test needs it. Returns the project and the commit SHAs, oldest first.
    """
    project = tmp_path / "project"
    project.mkdir()
    init_repo(project)
    exclude = project / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("clo/output/\n.clo-worktrees/\n")
    shas: list[str] = []
    for number, files in enumerate(revisions, start=1):
        for rel, text in files.items():
            (project / rel).parent.mkdir(parents=True, exist_ok=True)
            (project / rel).write_text(text)
        shas.append(add_and_commit(f"revision {number}", cwd=project))
    return project, shas


def manifest(plugin: str | None) -> str:
    """The text of a ``clo/manifest.json`` that names ``plugin``, or names none."""
    document: dict[str, object] = {"id": "p", "name": "p"}
    if plugin is not None:
        document["plugin"] = plugin
    return json.dumps(document)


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
