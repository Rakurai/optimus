"""The combined view of batches (PRD C4, N3).

Pure: the functions read the declarations, the batch entries and the recorded try they are given
and nothing else, so ``clo run`` and ``clo show`` compute the same view from the same entries. A
batch whose evidence is not ``ok`` is left out and named, never counted as zero. So is a batch
measured under a different context from the reference, which is one of two things:

- When the recorded try holds at least one observation, those answers are the reference and the
  first source, named ``recorded``. Every named batch is judged against them. The recorded source
  is never left out.
- Otherwise the newest source is the reference: the last entry, in the order given, whose evidence
  is ``ok``.
"""

from __future__ import annotations

from collections.abc import Sequence

from clo.core.summaries import summarize
from clo.models.batch import RecordedTry
from clo.models.caller import (
    BatchEntry,
    Combined,
    CombinedSummary,
    ExcludedBatch,
    SourceCoverage,
    Summary,
)
from clo.models.plugin import Observation
from clo.models.rubric import SummaryDeclaration

RECORDED_SOURCE = "recorded"


def combine_batches(
    at: str,
    declarations: Sequence[SummaryDeclaration],
    entries: Sequence[BatchEntry],
    recorded: RecordedTry | None = None,
) -> Combined:
    """The view over ``entries`` in the order given, one source per entry whose evidence is ``ok``.

    The recorded try, when it holds an observation, is the first source and the reference.
    """
    recorded_answers = recorded.observations if recorded is not None else []
    ok = [entry for entry in entries if entry.evidence_status == "ok"]
    if recorded_answers:
        reference = _contexts(recorded_answers)
    else:
        reference = _contexts(ok[-1].observations) if ok else {}
    sources: list[BatchEntry] = []
    excluded: list[ExcludedBatch] = []
    for entry in entries:
        if entry.evidence_status != "ok":
            excluded.append(
                ExcludedBatch(
                    batch_id=entry.batch_id, reason="evidence", outcome=entry.evidence_status
                )
            )
        elif _agrees(_contexts(entry.observations), reference):
            sources.append(entry)
        else:
            excluded.append(ExcludedBatch(batch_id=entry.batch_id, reason="context"))
    named: list[tuple[str, list[Observation]]] = [
        (entry.batch_id, entry.observations) for entry in sources
    ]
    if recorded_answers:
        named.insert(0, (RECORDED_SOURCE, recorded_answers))
    pooled: list[Observation] = [o for _, observations in named for o in observations]
    overall = summarize(declarations, pooled)
    per_source = [(name, summarize(declarations, observations)) for name, observations in named]
    return Combined(
        at=at,
        sources=[name for name, _ in named],
        summaries=[
            _combined_summary(summary, [(source, parts[index]) for source, parts in per_source])
            for index, summary in enumerate(overall)
        ],
        excluded=excluded,
    )


def _contexts(observations: Sequence[Observation]) -> dict[str, set[str | None]]:
    """The measurement contexts on the outputs of ``observations``, by question."""
    found: dict[str, set[str | None]] = {}
    for observation in observations:
        if observation.output is not None:
            found.setdefault(observation.question_id, set()).add(
                observation.output.measurement_context
            )
    return found


def _agrees(one: dict[str, set[str | None]], other: dict[str, set[str | None]]) -> bool:
    return all(one[question] == other[question] for question in one.keys() & other.keys())


def _combined_summary(
    summary: Summary, coverage: Sequence[tuple[str, Summary]]
) -> CombinedSummary:
    return CombinedSummary(
        **summary.model_dump(),
        by_source=[
            SourceCoverage(
                source=source, total=part.total, available=part.available, missing=part.missing
            )
            for source, part in coverage
        ],
    )
