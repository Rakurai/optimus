"""The combined view of batches (PRD C4, N3).

Pure: the functions read the declarations and the batch entries they are given and nothing else, so
``clo run`` and ``clo show`` compute the same view from the same entries. A batch whose evidence is
not ``ok`` is left out and named, never counted as zero.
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
    excluded = [
        ExcludedBatch(batch_id=entry.batch_id, reason="evidence", outcome=entry.evidence_status)
        for entry in entries
        if entry.evidence_status != "ok"
    ]
    sources = [entry for entry in entries if entry.evidence_status == "ok"]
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
