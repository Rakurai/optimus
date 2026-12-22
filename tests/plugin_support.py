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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Literal

from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.models.plugin import (
    AnalysisRequest,
    AnalysisResult,
    AnswerValue,
    CheckContext,
    DomainDescription,
    EvidenceReference,
    ExecutionRequest,
    ExecutionResult,
    GuidanceContext,
    Identity,
    Measurement,
    Objection,
    Observation,
    ObservationRequest,
    OutputRecord,
    Provenance,
    QuestionSource,
    Role,
    SampleRecord,
    Subject,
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


@dataclass(frozen=True)
class Unanswered:
    """An answer a fake plugin reports as unavailable, with the reason it gives."""

    reason: str


Answer = AnswerValue | Unanswered

MEASUREMENTS = ("run_duration", "warning_count", "tick_count", "flag", "note")
"""The measurement ids ``ObservingPlugin`` declares, so a rubric question may name any of them."""


def make_observation(
    question_id: str,
    answer: Answer,
    *,
    subject: Subject | None = None,
    source: QuestionSource = "run",
    measurement: str | None = None,
    output: OutputRecord | None = None,
) -> Observation:
    """A valid observation: available with the value for an ``AnswerValue``, else unavailable."""
    unavailable = isinstance(answer, Unanswered)
    return Observation(
        subject=subject or Subject(execution_id="exec-1"),
        question_id=question_id,
        source=source,
        availability="unavailable" if unavailable else "available",
        value=None if isinstance(answer, Unanswered) else answer,
        reason=answer.reason if isinstance(answer, Unanswered) else None,
        output=output,
        provenance=Provenance(
            plugin="fake-plugin",
            revision="r1",
            measurement=measurement if source == "run" else None,
            settings={},
            evidence=[],
        ),
    )


class ObservingPlugin(SamplingPlugin):
    """Answers each requested ``run`` question from ``answers``, one entry per subject in order.

    Subjects follow the question's scope: the execution, each realized sample, or each output, in
    the order the execution result lists them. ``answers[question_id]`` holds one ``Answer`` per
    subject, and a list shorter than the subjects leaves the rest unreturned, so the plugin never
    mentions them. A question with no entry is not answered at all. The description declares
    ``MEASUREMENTS``.
    """

    description: ClassVar[DomainDescription] = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        measurements=[Measurement(measurement_id=m, label=m) for m in MEASUREMENTS],
    )
    answers: ClassVar[dict[str, Sequence[Answer]]] = {}

    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        self.calls.append("observe")
        self.seen["observe"] = request
        execution_id = request.request.execution_id
        observations: list[Observation] = []
        for question in request.questions:
            subjects: list[tuple[Subject, OutputRecord | None]]
            if question.subject_scope == "execution":
                subjects = [(Subject(execution_id=execution_id), None)]
            elif question.subject_scope == "sample":
                subjects = [
                    (Subject(execution_id=execution_id, sample_id=s.sample_id), None)
                    for s in request.result.samples
                ]
            else:
                subjects = [
                    (
                        Subject(
                            execution_id=execution_id,
                            sample_id=o.sample_id,
                            output_id=o.output_id,
                        ),
                        o,
                    )
                    for o in request.result.outputs
                ]
            for (subject, output), answer in zip(
                subjects, self.answers.get(question.question_id, ()), strict=False
            ):
                observations.append(
                    make_observation(
                        question.question_id,
                        answer,
                        subject=subject,
                        measurement=question.measurement,
                        output=output,
                    )
                )
        return observations


class AnalyzingPlugin(ObservingPlugin):
    """An ``ObservingPlugin`` that also defines ``analyze``.

    ``vlm_answers[question_id][output_id]`` is the answer for that output, and an output or
    question with no entry gets no observation. Each call appends its request to
    ``seen["analyze"]`` and the bytes it read from ``request.path`` to ``seen["analyzed"]``, keyed
    by output id. An output id in ``failing_outputs`` raises after recording. The observations it
    returns carry a placeholder subject, because ``AnalysisRequest`` holds no execution identity.
    """

    vlm_answers: ClassVar[dict[str, dict[str, Answer]]] = {}
    failing_outputs: ClassVar[frozenset[str]] = frozenset()

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        self.calls.append("analyze")
        self.seen.setdefault("analyze", []).append(request)
        self.seen.setdefault("analyzed", {})[request.output.output_id] = request.path.read_bytes()
        if request.output.output_id in self.failing_outputs:
            raise RuntimeError("do not leak")
        return AnalysisResult(
            observations=[
                make_observation(
                    question.question_id,
                    self.vlm_answers[question.question_id][request.output.output_id],
                    subject=Subject(execution_id="analysis"),
                    source="vlm",
                    output=request.output,
                )
                for question in request.questions
                if request.output.output_id in self.vlm_answers.get(question.question_id, {})
            ]
        )


class ReusingPlugin(AnalyzingPlugin):
    """A plugin that declares ``reuse`` and answers each ``vlm`` question from ``computed_answers``.

    Every output carries a ``content_digest`` and ``measurement_context``. Sample ``i`` is
    ``sample-<i>`` holding ``output-<i>-1``, and every output holds the bytes ``identical`` unless
    ``distinct`` is set, which gives each its own bytes. ``analyze`` reuses an earlier answer whose
    digest, question and context all match, reporting ``reused_from`` as the answer's source
    identity, and otherwise computes the answer and appends ``(output_id, question_id)`` to
    ``seen["computed"]``.
    """

    description: ClassVar[DomainDescription] = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        measurements=[Measurement(measurement_id=m, label=m) for m in MEASUREMENTS],
        reuse=True,
    )
    context: ClassVar[str] = "ctx-a"
    distinct: ClassVar[bool] = False
    computed_answers: ClassVar[dict[str, AnswerValue]] = {}

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        RecordingPlugin.execute(self, request)
        indexes = range(request.first_sample_index, request.first_sample_index + request.count)
        outputs: list[OutputRecord] = []
        for i in indexes:
            record = write_output(
                request,
                f"image {i}".encode() if self.distinct else b"identical",
                path=f"outputs/sample-{i}/output-{i}-1.txt",
                output_id=f"output-{i}-1",
                sample_id=f"sample-{i}",
            )
            outputs.append(
                record.model_copy(
                    update={
                        "content_digest": record.evidence.digest,
                        "measurement_context": self.context,
                    }
                )
            )
        samples = [SampleRecord(sample_id=f"sample-{i}", index=i) for i in indexes]
        return ExecutionResult(samples=samples, outputs=outputs)

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        self.calls.append("analyze")
        self.seen.setdefault("analyze", []).append(request)
        observations: list[Observation] = []
        for question in request.questions:
            earlier = next(
                (
                    e
                    for e in request.earlier_answers
                    if e.question_id == question.question_id
                    and e.content_digest == request.output.content_digest
                    and e.measurement_context == self.context
                ),
                None,
            )
            if earlier is not None:
                answer = make_observation(
                    question.question_id,
                    earlier.answer,
                    subject=Subject(execution_id="analysis"),
                    source="vlm",
                    output=request.output,
                ).model_copy(update={"reused_from": earlier.source_identity})
            else:
                self.seen.setdefault("computed", []).append(
                    (request.output.output_id, question.question_id)
                )
                answer = make_observation(
                    question.question_id,
                    self.computed_answers[question.question_id],
                    subject=Subject(execution_id="analysis"),
                    source="vlm",
                    output=request.output,
                )
            observations.append(answer)
        return AnalysisResult(observations=observations)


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


def rubric_text(
    questions: Sequence[dict[str, Any]] = (), summaries: Sequence[dict[str, Any]] = ()
) -> str:
    """The text of a ``clo/rubric.json`` holding these question and summary declarations."""
    return json.dumps({"questions": list(questions), "summaries": list(summaries)})


def run_question(
    question_id: str,
    scope: str = "execution",
    answer_type: str = "integer",
    **extra: Any,
) -> dict[str, Any]:
    """A ``run``-source question declaration naming a measurement that ``ObservingPlugin`` declares."""
    return {
        "question_id": question_id,
        "text": f"Question {question_id}?",
        "answer_type": answer_type,
        "source": "run",
        "subject_scope": scope,
        "measurement": "tick_count",
        **extra,
    }


def vlm_question(question_id: str, answer_type: str = "boolean", **extra: Any) -> dict[str, Any]:
    """A ``vlm``-source question declaration, which is always output scope."""
    return {
        "question_id": question_id,
        "text": f"Question {question_id}?",
        "answer_type": answer_type,
        "source": "vlm",
        "subject_scope": "output",
        **extra,
    }


def summary_declaration(
    summary_id: str, question_id: str, scope: str, operation: str, **extra: Any
) -> dict[str, Any]:
    """A summary declaration over every subject of the scope."""
    return {
        "summary_id": summary_id,
        "question_id": question_id,
        "subject_scope": scope,
        "grouping": "all",
        "operation": operation,
        **extra,
    }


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


def run_directory(project: Path, run_id: str) -> Path:
    """The directory ``clo run`` keeps its output in for ``run_id``."""
    return project / "clo" / "output" / run_id


def batch_files(project: Path) -> list[Path]:
    """Every batch record under the project's run output, in path order."""
    return sorted((project / "clo" / "output").glob("*/batch.json"))


def output_snapshot(project: Path) -> dict[str, bytes]:
    """Every file under ``clo/output`` by relative path, so a test can show nothing changed."""
    root = project / "clo" / "output"
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def event_lines(path: Path) -> list[dict[str, Any]]:
    """The JSON objects of an event file, one per line."""
    return [json.loads(line) for line in path.read_text().splitlines()]


def evidence_file(attempt_dir: Path, output: dict[str, Any]) -> Path:
    """The local file a result's output record points at, given the attempt's evidence directory."""
    return attempt_dir / output["evidence"]["path"]
