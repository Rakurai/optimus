"""The batch record a run keeps under its run directory (caller contract section 7).

``StoredBatch`` is the entry a listing reports minus ``evidence_status``, which is read from the
evidence on every listing and never stored, plus what the record needs to find its evidence and to
continue the sample sequence.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, PrivateAttr

from clo.models.caller import BatchCounts, Summary
from clo.models.plugin import FailureFact, Observation, OutputRecord, SampleRecord


class RecordedTry(BaseModel):
    """What a try recorded at a revision: its samples and its answers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    samples: list[SampleRecord]
    observations: list[Observation]


class StoredBatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    batch_id: str
    run_id: str
    attempt_id: str
    execution_id: str
    at: str
    time: str
    counts: BatchCounts
    sampling_limitation: Literal["single_realization"] | None = None
    failures: list[FailureFact]
    samples: list[SampleRecord]
    outputs: list[OutputRecord]
    observations: list[Observation]
    summaries: list[Summary]

    _found_in: str | None = PrivateAttr(default=None)

    @property
    def found_in(self) -> str | None:
        """The name of the run directory the record was read from, or ``None`` when not read."""
        return self._found_in

    def located_in(self, directory: str) -> StoredBatch:
        """The same record, remembering the run directory it was found in."""
        self._found_in = directory
        return self
