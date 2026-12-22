"""Batches: the record each successful run keeps under ``clo/output/<run_id>/batch.json``.

A batch is written once by renaming a finished temporary file, so a reader never sees a partial
record and an existing record is never replaced. Batches at a revision are found by reading every
record and keeping those pinned there. ``evidence_status`` is read from the evidence on every call
because the files can change after the write.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue, ValidationError

from clo.models.batch import RecordedTry, StoredBatch
from clo.models.caller import BatchEntry, EvidenceStatus
from clo.models.plugin import EarlierAnswer, OutputRecord

BATCH_FILE = "batch.json"
SUPPORTED_ALGORITHM = "sha256"


def batch_time() -> str:
    """Now as RFC 3339 in UTC with microsecond fractional seconds."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def write_batch(project: Path, batch: StoredBatch) -> None:
    """Record ``batch`` in its run directory, failing if a record is already there."""
    directory = project / "clo" / "output" / batch.run_id
    target = directory / BATCH_FILE
    temporary = directory / f".{BATCH_FILE}.{os.getpid()}.tmp"
    temporary.write_text(batch.model_dump_json(exclude_none=True, indent=2) + "\n")
    try:
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def batches_at(project: Path, revision: str) -> list[StoredBatch]:
    """The batches pinned at ``revision``, oldest first; a record that does not parse is skipped."""
    found = [
        batch
        for _, batch in _scan_records(project)
        if batch is not None and batch.at == revision
    ]
    return sorted(found, key=lambda batch: (batch.time, batch.batch_id))


def unreadable_batches(project: Path) -> list[str]:
    """One warning per record that cannot be read or parsed, in run-directory name order."""
    return [
        f"infrastructure: could not read clo/output/{name}/{BATCH_FILE}"
        for name, batch in _scan_records(project)
        if batch is None
    ]


def _scan_records(project: Path) -> list[tuple[str, StoredBatch | None]]:
    """Every ``batch.json`` as its run directory name and parsed batch, or none if unreadable."""
    records: list[tuple[str, StoredBatch | None]] = []
    for path in sorted((project / "clo" / "output").glob(f"*/{BATCH_FILE}")):
        name = path.parent.name
        try:
            batch: StoredBatch | None = StoredBatch.model_validate_json(
                path.read_bytes()
            ).located_in(name)
        except (OSError, ValidationError):
            batch = None
        records.append((name, batch))
    return records


def next_sample_index(batches: list[StoredBatch], recorded: RecordedTry | None = None) -> int:
    """One more than the highest sample index the recorded try and the ``batches`` recorded.

    The recorded try is what ``change`` wrote at the revision; with neither it is 1.
    """
    indexes = [sample.index for batch in batches for sample in batch.samples]
    if recorded is not None:
        indexes.extend(sample.index for sample in recorded.samples)
    return 1 + max(indexes, default=0)


def earlier_answers_of(
    batches: list[StoredBatch], recorded: RecordedTry | None = None
) -> list[EarlierAnswer]:
    """One entry per available answer on an output with a digest and a measurement context.

    The recorded try's answers come first, then each batch's in the order given, observations in
    stored order. Entries are never merged, so identical bytes keep one entry per earlier output.
    """
    sequence = [recorded.observations] if recorded is not None else []
    sequence.extend(batch.observations for batch in batches)
    answers: list[EarlierAnswer] = []
    for observations in sequence:
        for observation in observations:
            output = observation.output
            if (
                observation.availability != "available"
                or observation.value is None
                or output is None
                or output.content_digest is None
                or output.measurement_context is None
            ):
                continue
            subject = observation.subject
            answers.append(
                EarlierAnswer(
                    content_digest=output.content_digest,
                    question_id=observation.question_id,
                    measurement_context=output.measurement_context,
                    answer=observation.value,
                    source_identity=f"{subject.execution_id}/{subject.sample_id}/{subject.output_id}",
                )
            )
    return answers


def evidence_status(project: Path, batch: StoredBatch) -> EvidenceStatus:
    """``ok``, or the first non-``ok`` outcome among the batch's outputs in listed order."""
    directory = batch.found_in if batch.found_in is not None else batch.run_id
    if not _single_component(directory) or not _single_component(batch.attempt_id):
        return "unreadable"
    if batch.run_id != directory:
        return "unreadable"
    attempt = project / "clo" / "output" / directory / "evidence" / batch.attempt_id
    for output in batch.outputs:
        outcome = _outcome(attempt, output)
        if outcome != "ok":
            return outcome
    return "ok"


def _single_component(name: str) -> bool:
    return name not in ("", ".", "..") and "/" not in name and "\\" not in name and "\0" not in name


def entry_of(project: Path, batch: StoredBatch) -> BatchEntry:
    """The listing entry of a stored batch, with its evidence status read now."""
    return BatchEntry(
        batch_id=batch.batch_id,
        execution_id=batch.execution_id,
        at=batch.at,
        time=batch.time,
        counts=batch.counts,
        sampling_limitation=batch.sampling_limitation,
        failures=batch.failures,
        outputs=batch.outputs,
        observations=batch.observations,
        summaries=batch.summaries,
        evidence_status=evidence_status(project, batch),
    )


def _outcome(attempt: Path, output: OutputRecord) -> EvidenceStatus:
    root = attempt.resolve()
    path = (root / output.evidence.path).resolve()
    if Path(output.evidence.path).is_absolute() or not path.is_relative_to(root):
        return "unreadable"
    if not path.exists():
        return "missing"
    algorithm, _, expected = output.evidence.digest.partition(":")
    if algorithm != SUPPORTED_ALGORITHM:
        return "unsupported"
    try:
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "unreadable"
    return "ok" if actual == expected else "mismatched"


def validate_combine(
    combine: JsonValue, batch_ids: set[str], add: Callable[[str, str, str], None]
) -> None:
    """Add a field error for a ``combine`` that is not a list of distinct batch ids at the revision."""
    if not isinstance(combine, list) or not all(isinstance(item, str) for item in combine):
        add("combine", "FIELD_TYPE", "Give combine as a list of batch id strings.")
        return
    seen: set[str] = set()
    for index, batch_id in enumerate(combine):
        where = f"combine[{index}]"
        if batch_id in seen:
            add(where, "FIELD_COMBINATION", "Name each batch once.")
        elif batch_id not in batch_ids:
            add(where, "ID_UNKNOWN", "Name a batch recorded at this revision.")
        seen.add(str(batch_id))
