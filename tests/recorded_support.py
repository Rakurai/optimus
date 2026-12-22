"""Helpers for the tests of the try's recorded samples and answers (issue 324, R5 and R6).

Batches come from real ``clo run`` calls, so they hold only values that validate against the real
models. A recorded try is built the way ``change`` will hand it over: its samples and observations.
"""

from __future__ import annotations

from pathlib import Path

from clo.core.batches import entry_of
from clo.models.batch import StoredBatch
from clo.models.caller import BatchEntry
from clo.models.plugin import (
    AnswerValue,
    EvidenceReference,
    Observation,
    OutputRecord,
    SampleRecord,
    Subject,
)
from tests.plugin_support import batch_files, make_observation


def stored_batches(project: Path) -> list[StoredBatch]:
    """Every batch record of the project as stored, oldest first."""
    found = [
        StoredBatch.model_validate_json(path.read_text()).located_in(path.parent.name)
        for path in batch_files(project)
    ]
    return sorted(found, key=lambda batch: (batch.time, batch.batch_id))


def entries(project: Path) -> list[BatchEntry]:
    """The listing entry of every stored batch, oldest first."""
    return [entry_of(project, batch) for batch in stored_batches(project)]


def recorded_samples(first: int, last: int) -> list[SampleRecord]:
    """The try's own samples ``first`` to ``last``."""
    return [SampleRecord(sample_id=f"try-sample-{i}", index=i) for i in range(first, last + 1)]


def recorded_answer(
    question_id: str,
    answer: AnswerValue,
    *,
    context: str | None = "ctx-a",
    digest: str | None = "sha256:" + "ab" * 32,
    output_id: str = "try-output-1",
) -> Observation:
    """An available ``vlm`` answer the try recorded for one of its outputs."""
    output = OutputRecord(
        output_id=output_id,
        sample_id="try-sample-1",
        media_type="text/plain",
        evidence=EvidenceReference(
            path="outputs/try-sample-1/output.txt", media_type="text/plain", digest="sha256:" + "00" * 32
        ),
        content_digest=digest,
        measurement_context=context,
    )
    return make_observation(
        question_id,
        answer,
        subject=Subject(execution_id="try-exec", sample_id="try-sample-1", output_id=output_id),
        source="vlm",
        output=output,
    )
