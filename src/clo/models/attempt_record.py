"""The evidence Optimus keeps beside one search execution of a domain platform."""

from __future__ import annotations

from clo.models.directed import Attempt
from clo.models.domain import DomainContext, DomainDocument


class AttemptRecord(DomainDocument):
    """What was approved for one execution and how it ended.

    ``approved`` holds the base, the candidate's identity, the verified input digests, the effects,
    settings, seed policy and planned work the platform was given. ``attempt`` holds the receipts,
    realized seeds, output slots (a gap is a slot with no file) and the digested files Optimus
    found, whatever the outcome was.
    """

    approved: DomainContext
    attempt: Attempt
