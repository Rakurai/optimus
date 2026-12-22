"""The combined view of batches (PRD C4, N3).

Pure: the functions read the declarations and the batch entries they are given and nothing else, so
``clo run`` and ``clo show`` compute the same view from the same entries. A batch whose evidence is
not ``ok`` is left out and named, never counted as zero. So is a batch measured under a different
context from the newest source (the last entry whose evidence is ``ok``).
"""

from __future__ import annotations

from collections.abc import Sequence

from clo.core.summaries import summarize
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


def combine_batches(
    at: str, declarations: Sequence[SummaryDeclaration], entries: Sequence[BatchEntry]
) -> Combined:
    """The view over ``entries`` in the order given, one source per entry whose evidence is ``ok``."""
    ok = [entry for entry in entries if entry.evidence_status == "ok"]
    reference = _contexts(ok[-1]) if ok else {}
    sources: list[BatchEntry] = []
    excluded: list[ExcludedBatch] = []
    for entry in entries:
        if entry.evidence_status != "ok":
            excluded.append(
                ExcludedBatch(
                    batch_id=entry.batch_id, reason="evidence", outcome=entry.evidence_status
                )
            )
        elif _agrees(_contexts(entry), reference):
            sources.append(entry)
        else:
            excluded.append(ExcludedBatch(batch_id=entry.batch_id, reason="context"))
    pooled: list[Observation] = [o for entry in sources for o in entry.observations]
    overall = summarize(declarations, pooled)
    per_source = [(entry.batch_id, summarize(declarations, entry.observations)) for entry in sources]
    return Combined(
        at=at,
        sources=[entry.batch_id for entry in sources],
        summaries=[
            _combined_summary(summary, [(source, parts[index]) for source, parts in per_source])
            for index, summary in enumerate(overall)
        ],
        excluded=excluded,
    )


def _contexts(entry: BatchEntry) -> dict[str, set[str | None]]:
    """The measurement contexts on the outputs of ``entry``'s observations, by question."""
    found: dict[str, set[str | None]] = {}
    for observation in entry.observations:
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
