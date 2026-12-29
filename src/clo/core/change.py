"""Commission a directed change and publish the same card throughout the operation."""

from __future__ import annotations

import json
import os
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any
from uuid import uuid4

from clo.core import activity
from clo.core import iteration_store as store
from clo.core.forms import LIMITS, LOCAL_ATTEMPTS, _fits
from clo.core.iteration_store import _read_card
from clo.core.plugin_discovery import load_plugin
from clo.core.project_store import load_record, write_atomic
from clo.core.reports import Report, answers, summarize
from clo.core.roles import RoleError, commission
from clo.core.transcripts import SessionRef
from clo.core.workspace import Workspace
from clo.models.caller import (
    Answer,
    Assignment,
    ChangeRequest,
    Edit,
    Iteration,
    Run,
    Running,
    RunRequest,
    UnavailableAnswer,
)
from clo.models.plugin import (
    DomainPlugin,
    ExecutionRequest,
    GuidanceContext,
    ObservationRequest,
    Operation,
    Role,
    RoleUsage,
)
from clo.models.project import IterationUpdate


def now() -> datetime:
    return datetime.now(UTC)


class CandidateError(ValueError):
    """This try failed, but a later try can choose a different edit."""


@contextmanager
def bound_hook(seconds: float) -> Iterator[None]:
    """The CLI calls synchronous plugin hooks on the main thread."""

    def expired(_sig: int, _frame: FrameType | None) -> None:
        raise TimeoutError("Operation deadline reached in plugin hook")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class Change:
    def __init__(
        self,
        root: Path,
        request: ChangeRequest,
        plugin: DomainPlugin,
        iteration: str,
        deadline: float,
        *,
        operation: Operation = "change",
        exploration: str | None = None,
    ) -> None:
        self.operation = operation
        self.exploration = exploration
        self.earlier: list[Run] = []
        self.first_sample = 1
        self.mark = 0
        self.root = root
        self.request = request
        self.plugin = plugin
        self.iteration = iteration
        self.deadline = deadline
        self.usage: list[RoleUsage] = []
        self.repairs: list[str] = []
        self.run: Run | None = None
        self.report: Report | None = None
        self.promoted = False
        self.integration = os.environ.get("CLO_INTEGRATION_FALLBACK") == "1"

    def update(self, **fields: object) -> None:
        if self.operation == "run":
            fields = {k: v for k, v in fields.items() if k == "combined"}
        store.update_iteration(
            self.root,
            self.iteration,
            IterationUpdate(
                usage=self.usage,
                repairs=self.repairs,
                runs=[*self.earlier, *([self.run] if self.run else [])],
                **fields,
            ),
        )

    def remaining(self) -> float:
        activity.check_stop(self.root)
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("Operation deadline reached")
        return seconds

    def ask(self, role: Role, directory: Path, prompt: str, *, attempt: int = 0) -> str:
        self.remaining()
        context = GuidanceContext(
            project_dir=directory,
            settings=self.request.controls,
            operation=self.operation,
            inputs={
                name: [Path(p).absolute() for p in value]
                if isinstance(value, list)
                else Path(value).absolute()
                for name, value in self.request.inputs.items()
            }
            if role in {"builder", "executor"}
            else {},
        )
        while True:
            fallback = self.integration and attempt >= LOCAL_ATTEMPTS
            if fallback:
                self.repairs.append(f"{role}: using Bedrock Sonnet after two local attempts")
                self.update()
            try:
                text, usage = commission(
                    self.plugin,
                    role,
                    context,
                    prompt,
                    deadline=self.deadline,
                    session=SessionRef(
                        root=self.root,
                        iteration=self.iteration,
                        exploration=self.exploration,
                        run=self.run.id if self.run and role != "builder" else None,
                    ),
                    report=self.sample if role == "executor" else None,
                    fallback=fallback,
                )
                self.usage.append(usage)
                self.remaining()
                if (
                    role == "executor"
                    and self.report
                    and not self.report.complete
                    and not self.report.result().samples
                ):
                    raise RoleError(text or "No sample reported")
                if role == "observer":
                    json.loads(text[text.index("{") : text.rindex("}") + 1])
                return text
            except (RoleError, ValueError) as exc:
                self.remaining()
                if (
                    role == "builder"
                    or not self.integration
                    or fallback
                    or (role == "executor" and self.run and self.run.file_count)
                ):
                    raise
                self.repairs.append(f"{role}: {exc}")
                self.update()
                attempt += 1

    def sample(self, args: dict[str, Any]) -> bool:
        assert self.report is not None
        self.report.add(args)
        self.run = self.report.run(self.root)
        self.update()
        if self.operation == "change" and self.run.file_count and not self.promoted:
            store.set_current(self.root, self.request.branch, self.iteration)
            self.promoted = True
        return self.report.complete

    def build(self, work: Workspace, diagnostic: str) -> Edit:
        req = self.request
        desc = self.plugin.describe()
        retries = LIMITS["check_retries"]
        for attempt in range(retries + 1):
            self.update(phase="building")
            prompt = (
                f"Edit {desc.artifact} in the working directory. Allowed surface: {desc.surface}. "
                f"Use your tools to make the edit on disk. Return a short change summary.\n"
                f"Instruction: {req.instruction}\nContext: {req.context}\n"
                f"Inputs: {json.dumps(work.inputs, default=str)}\n"
                f"Controls: {json.dumps(req.controls)}\n{diagnostic}"
            )
            # Both SDK failures and rejected edits consume one builder attempt.
            try:
                summary = self.ask("builder", work.project_dir, prompt, attempt=attempt)
            except RoleError as exc:
                if not self.integration or attempt == retries:
                    raise
                self.repairs.append(f"builder: {exc}")
                continue
            edit = Edit(summary=summary, diff=work.diff())
            self.update(phase="checking", change=edit)
            with bound_hook(self.remaining()):
                objections = work.check()
            if not edit.diff and "unchanged" not in req.instruction.lower():
                objections.append("No edit. Apply the requested change to the artifact.")
            if not objections:
                return edit
            diagnostic = "\n".join(objections)
            self.repairs.extend(objections)
            self.update()
            if attempt == retries:
                raise CandidateError(f"Check retry limit reached: {diagnostic}")
        raise AssertionError

    def execute(self, work: Workspace) -> str:
        cwd, inputs = work.execution_copy()
        rid = uuid4().hex
        out = self.root / "outputs" / self.iteration / rid
        out.mkdir(parents=True)
        request = ExecutionRequest(
            project_dir=cwd,
            output_dir=out,
            execution_id=rid,
            attempt_id=rid,
            rubric=self.request.questions,
            inputs=inputs,
            first_sample_index=self.first_sample,
            count=self.request.sample_count,
            settings=self.request.controls,
            deadline_seconds=self.remaining(),
        )
        # Retain the definitions for this exact attempt, even after a plugin upgrade
        # or a later extension to an exploration rubric. Never serialize equipment.
        description = self.plugin.describe()
        evidence = {
            "id": rid,
            "owner": self.iteration,
            "operation": self.operation,
            "plugin": description.identity.model_dump(),
            "measurements": [m.model_dump() for m in description.measurements],
            "limits": LIMITS,
            "assignment": self.request.model_dump(
                mode="json", include=set(Assignment.model_fields)
            ),
            "first_sample_index": self.first_sample,
        }
        folder = self.root / "assignments"
        folder.mkdir(exist_ok=True)
        write_atomic(folder / f"{rid}.json", json.dumps(evidence, indent=2) + "\n")
        if self.run:
            self.earlier.append(self.run)
        self.report = Report(request)
        self.run = self.report.run(self.root)
        self.update(phase="executing")
        self.mark = len(self.usage)
        prompt = (
            f"Execute {self.plugin.describe().artifact} in {cwd}. "
            f"Put the output files in {out}. Report each sample immediately with "
            "mcp__optimus__report_sample, including failures. Use relative file names. "
            "Do not send a final report.\n" + request.model_dump_json(exclude={"rubric"})
        )
        text = self.ask("executor", cwd, prompt)
        result = self.report.result()
        self.run = self.report.run(self.root)
        errors = "\n".join(f.message for f in result.failures)
        if not result.outputs:
            message = errors or text or "Executor reported no output"
            self.run = self.run.model_copy(
                update={"state": "failed", "error": message, "usage": self.usage[self.mark :]}
            )
            self.update()
            if result.failures and all(f.responsibility == "candidate" for f in result.failures):
                return message
            raise RuntimeError(message)
        self.run = self.run.model_copy(
            update={"phase": "scoring", "usage": self.usage[self.mark :]}
        )
        self.update(phase="scoring")
        measured = [q for q in request.rubric if q.source == "run"]
        values: list[Answer | UnavailableAnswer] = []
        if measured:
            try:
                with bound_hook(self.remaining()):
                    observations = self.plugin.observe(
                        ObservationRequest(request=request, result=result, questions=measured)
                    )
                    values.extend(answers(observations, result))
            except (activity.Stopped, TimeoutError):
                raise
            except Exception as exc:
                values.extend(
                    UnavailableAnswer(question=q.question_id, unavailable=str(exc))
                    for q in measured
                )
        if values:
            self.score(values)
        judgments = [q for q in request.rubric if q.source == "vlm"]
        if judgments:
            for output in result.outputs:
                prompt = (
                    f"Read {out / output.path} and answer the questions. Return only a JSON "
                    "object mapping question_id to typed value.\n"
                    + json.dumps([q.model_dump() for q in judgments])
                )
                try:
                    raw = self.ask("observer", out, prompt)
                    data = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
                except (activity.Stopped, TimeoutError):
                    raise
                except Exception as exc:
                    values.extend(
                        UnavailableAnswer(
                            question=q.question_id, file=output.path, unavailable=str(exc)
                        )
                        for q in judgments
                    )
                    self.score(values)
                    continue
                for q in judgments:
                    value = data.get(q.question_id)
                    if value is None or not _fits(q.answer_type, value):
                        values.append(
                            UnavailableAnswer(
                                question=q.question_id,
                                file=output.path,
                                unavailable="No answer of the requested type returned",
                            )
                        )
                    else:
                        values.append(Answer(question=q.question_id, file=output.path, value=value))
                self.score(values)
        self.score(values, finished=True)
        return ""

    def score(self, values: list[Answer | UnavailableAnswer], *, finished: bool = False) -> None:
        """Publish observations as they arrive so a stop during the next output keeps them."""
        assert self.run is not None
        combined = summarize(self.request.summaries, values)
        pooled = summarize(
            self.request.summaries, [*(a for r in self.earlier for a in r.answers), *values]
        )
        self.run = self.run.model_copy(
            update={
                "answers": values,
                "summaries": combined,
                "usage": self.usage[self.mark :],
                "state": "finished" if finished else "running",
                "phase": "recording" if finished else "scoring",
            }
        )
        self.update(combined=pooled)

    def perform(self, work: Workspace) -> None:
        diagnostic = ""
        previous_diff = None
        try:
            for repair in range(LIMITS["repairs"] + 1):
                edit = self.build(work, diagnostic)
                if previous_diff == edit.diff:
                    self.repairs.append("Repair left the candidate unchanged")
                    continue
                store.record_artifact(self.root, self.iteration, work.artifact, repair=repair > 0)
                previous_diff = edit.diff
                diagnostic = self.execute(work)
                if not diagnostic:
                    break
                self.repairs.append(diagnostic)
            if diagnostic:
                raise CandidateError(f"Repair limit reached: {diagnostic}")
        except (Exception, KeyboardInterrupt):
            if work.artifact.exists() and work.diff() != previous_diff:
                store.record_artifact(
                    self.root, self.iteration, work.artifact, repair=previous_diff is not None
                )
                diff = work.diff()
                stored = _read_card(self.root, self.iteration).change
                if not stored or stored.diff != diff:
                    self.update(change=Edit(diff=diff))
            raise
        assert self.run is not None
        try:
            lesson = self.ask(
                "evaluator",
                work.project_dir,
                f"Explain the result in one short lesson. Request: {self.request.instruction}\n"
                f"Diff: {edit.diff}\nRun: {self.run.model_dump_json()}",
            )
        except (activity.Stopped, TimeoutError):
            raise
        except Exception as exc:
            lesson = f"Evaluation unavailable: {exc}"
        self.update(state="finished", phase="recording", ended_at=now(), lesson=lesson)

    def interrupt(self, exc: BaseException) -> None:
        state = "stopped" if isinstance(exc, (activity.Stopped, KeyboardInterrupt)) else "failed"
        message = str(exc) or type(exc).__name__
        if self.operation == "run":
            if self.run and self.run.state == "running":
                usage = self.usage[self.mark :]
                self.run = self.run.model_copy(
                    update={"state": state, "error": message, "usage": usage}
                )
                self.update()
            return
        if self.run and self.run.state == "running":
            self.run = self.run.model_copy(update={"state": state, "error": message})
        self.update(state=state, ended_at=now(), error=message)


def change(root: Path, request: ChangeRequest) -> Iteration:
    record = load_record(root)
    plugin = load_plugin(record.plugin.plugin)
    previous = next(b.current for b in record.branches if b.name == request.branch)
    iteration = store.accept_iteration(
        root, request, previous=previous, plugin=plugin.describe().identity, started_at=now()
    )
    job = Change(root, request, plugin, iteration, time.monotonic() + LIMITS["deadline_seconds"])
    try:
        job.update(request=request.instruction, phase="building")
        activity.publish(root, Running(operation="change", on=iteration, can_stop=True))
        with Workspace(root, previous, request, plugin) as work:
            job.perform(work)
    except (KeyboardInterrupt, Exception) as exc:
        job.interrupt(exc)
    return store.read_iteration(root, iteration)


def additional(root: Path, request: RunRequest) -> tuple[Iteration, Run | None]:
    """Add one run to a recorded iteration; the iteration keeps its outcome and timestamps.

    The run is None when a failure came before any run began, and that failure is raised.
    """
    record = load_record(root)
    plugin = load_plugin(record.plugin.plugin)
    card = _read_card(root, request.iteration)
    fields = {name: getattr(card, name) for name in Assignment.model_fields}
    fields["sample_count"] = request.count
    assigned = ChangeRequest(**fields, instruction=card.request or "")
    job = Change(
        root,
        assigned,
        plugin,
        card.id,
        time.monotonic() + LIMITS["deadline_seconds"],
        operation="run",
    )
    job.earlier = list(card.runs)
    job.usage = list(card.usage)
    job.repairs = list(card.repairs)
    job.first_sample = 1 + max((s.number for r in card.runs for s in r.samples), default=0)
    try:
        activity.publish(root, Running(operation="run", on=card.id, can_stop=True))
        with Workspace(root, card.id, assigned, plugin) as work:
            job.execute(work)
    except (KeyboardInterrupt, Exception) as exc:
        job.interrupt(exc)
        if job.run is None:
            raise
    result = store.read_iteration(root, card.id)
    return result, next((r for r in result.runs if job.run and r.id == job.run.id), None)
