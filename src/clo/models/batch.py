"""The batch record a run keeps under its run directory (caller contract section 7).

``StoredBatch`` is the entry a listing reports minus ``evidence_status``, which is read from the
evidence on every listing and never stored, plus what the record needs to find its evidence and to
continue the sample sequence.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from clo.models.caller import BatchCounts, Summary
from clo.models.plugin import Observation, OutputRecord, SampleRecord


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
    samples: list[SampleRecord]
    outputs: list[OutputRecord]
    observations: list[Observation]
    summaries: list[Summary]
