"""Assemble executor sample reports into the run record, and reduce answers to summaries."""

from __future__ import annotations

import mimetypes
import operator
import posixpath
import statistics
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from clo.models.caller import (
    Answer,
    Fraction,
    Predicate,
    Reduction,
    Run,
    Sample,
    Summary,
    UnavailableAnswer,
)
from clo.models.plugin import (
    ExecutionRequest,
    ExecutionResult,
    FailureFact,
    Observation,
    OutputRecord,
    Responsibility,
    SampleRecord,
    Settings,
    Subject,
    _Shape,
)

_COMPARATORS: dict[str, Callable[[Any, Any], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}


class _Call(_Shape):
    """The arguments of one ``mcp__optimus__report_sample`` call."""

    index: int | None = None
    files: list[str] = Field(default_factory=list)
    settings: Settings = Field(default_factory=dict)
    error: str | None = None
    responsibility: Responsibility | None = None
    limitation: Literal["single_realization"] | None = None


class _Entry(_Shape):
    index: int
    files: list[str]
    settings: Settings
    error: str | None
    responsibility: Responsibility | None


def _sample_id(index: int) -> str:
    return f"s{index}"


class Report:
    """Executor reports for one execution, in the order the tool calls arrived."""

    def __init__(self, request: ExecutionRequest) -> None:
        self._request = request
        self._entries: dict[int, _Entry] = {}
        self._limitation: Literal["single_realization"] | None = None

    def add(self, args: dict[str, Any]) -> None:
        """Record one reported sample, or a limitation reported alone."""
        call = _Call.model_validate(args)
        if call.limitation is not None:
            self._limitation = call.limitation
        if call.index is None:
            if call.files or call.settings or call.error or call.responsibility:
                raise ValueError("A sample report needs the assigned index")
            return
        if call.index in self._entries:
            raise ValueError(f"Sample {call.index} was already reported")
        if (call.error is None) != (call.responsibility is None):
            raise ValueError("A failed sample needs both error and responsibility")
        self._entries[call.index] = _Entry(
            index=call.index,
            files=[self._relative(name) for name in call.files],
            settings=call.settings,
            error=call.error,
            responsibility=call.responsibility,
        )

    def _relative(self, name: str) -> str:
        path = Path(name)
        if path.is_absolute():
            path = path.relative_to(self._request.output_dir)
        clean = posixpath.normpath(path.as_posix())
        if clean == ".." or clean.startswith("../"):
            raise ValueError(f"Reported file {name} is outside the output directory")
        return clean

    def _ordered(self) -> list[_Entry]:
        return [self._entries[index] for index in sorted(self._entries)]

    def result(self) -> ExecutionResult:
        execution_id = self._request.execution_id
        samples: list[SampleRecord] = []
        outputs: list[OutputRecord] = []
        failures: list[FailureFact] = []
        for entry in self._ordered():
            sample_id = _sample_id(entry.index)
            samples.append(
                SampleRecord(sample_id=sample_id, index=entry.index, settings=entry.settings)
            )
            for position, path in enumerate(entry.files, start=1):
                media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
                outputs.append(
                    OutputRecord(
                        output_id=f"{sample_id}-o{position}",
                        sample_id=sample_id,
                        media_type=media_type,
                        path=path,
                    )
                )
            if entry.error is not None and entry.responsibility is not None:
                if entry.files:
                    kind = "partial_output"
                elif entry.responsibility == "candidate":
                    kind = "execution_error"
                else:
                    kind = "service_unavailable"
                failures.append(
                    FailureFact(
                        responsibility=entry.responsibility,
                        kind=kind,
                        message=entry.error,
                        subject=Subject(execution_id=execution_id, sample_id=sample_id),
                    )
                )
        return ExecutionResult(
            realized=sum(entry.error is None for entry in self._entries.values()),
            samples=samples,
            outputs=outputs,
            sampling_limitation=self._limitation,
            failures=failures,
        )

    def run(self, root: Path) -> Run:
        """The run as the caller first sees it. The caller later sets state, phase, usage and
        answers."""
        output_dir = self._request.output_dir
        if output_dir.is_absolute():
            output_dir = output_dir.relative_to(root)
        entries = self._ordered()
        return Run(
            id=self._request.execution_id,
            state="running",
            phase="executing",
            output_dir=output_dir.as_posix(),
            requested=self._request.count,
            realized=sum(entry.error is None for entry in entries),
            file_count=sum(len(entry.files) for entry in entries),
            samples=[
                Sample(
                    number=entry.index,
                    files=entry.files,
                    settings=entry.settings,
                    error=entry.error,
                )
                for entry in entries
            ],
            answers=[],
            summaries=[],
            usage=[],
            error=None,
            limitation=self._limitation,
        )


def answers(
    observations: Sequence[Observation], result: ExecutionResult
) -> list[Answer | UnavailableAnswer]:
    """Map plugin observations to caller answers, keeping false, zero, empty text and gaps."""
    numbers = {sample.sample_id: sample.index for sample in result.samples}
    paths = {output.output_id: output.path for output in result.outputs}
    mapped: list[Answer | UnavailableAnswer] = []
    for observation in observations:
        subject = observation.subject
        file: str | None = None
        sample: int | None = None
        if subject.output_id is not None:
            file = paths[subject.output_id]
        elif subject.sample_id is not None:
            sample = numbers[subject.sample_id]
        if observation.availability == "available" and observation.value is not None:
            mapped.append(
                Answer(
                    question=observation.question_id,
                    file=file,
                    sample=sample,
                    value=observation.value,
                )
            )
        else:
            mapped.append(
                UnavailableAnswer(
                    question=observation.question_id,
                    file=file,
                    sample=sample,
                    unavailable=observation.reason or "No value reported",
                )
            )
    return mapped


def summarize(
    summaries: Sequence[Summary | Fraction], values: Sequence[Answer | UnavailableAnswer]
) -> list[Reduction]:
    """Reduce the answers to each declared summary under PRD M2."""
    reductions: list[Reduction] = []
    for summary in summaries:
        matching = [value for value in values if value.question == summary.question_id]
        found = [value.value for value in matching if isinstance(value, Answer)]
        reductions.append(
            Reduction(
                summary_id=summary.summary_id,
                value=_reduce(summary, found),
                total=len(matching),
                available=len(found),
                missing=len(matching) - len(found),
            )
        )
    return reductions


def _reduce(summary: Summary | Fraction, found: list[bool | int | float | str]) -> int | float | None:
    if summary.operation == "count":
        return len(found)
    if not found:
        return None
    if isinstance(summary, Fraction):
        return _fraction(summary.predicate, found)
    numbers = [value for value in found if isinstance(value, int | float) and not isinstance(value, bool)]
    if len(numbers) != len(found):
        raise ValueError(
            f"Summary {summary.summary_id} needs numeric answers to {summary.question_id}"
        )
    if summary.operation == "median":
        return statistics.median(numbers)
    return max(numbers) - min(numbers)


def _fraction(predicate: Predicate, found: list[bool | int | float | str]) -> float:
    compare = _COMPARATORS[predicate.comparator]
    return sum(compare(value, predicate.threshold) for value in found) / len(found)
