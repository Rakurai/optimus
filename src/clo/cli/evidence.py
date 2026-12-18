"""Whether a recorded evidence reference names something that exists in this checkout."""

from __future__ import annotations

from pathlib import Path


def evidence_available(ref: str | None, root: Path) -> bool:
    """True when ``ref`` is a relative path inside ``root`` that exists. Contents are not read.

    No reference, an absolute or external reference, and one that leaves ``root`` are unavailable.
    Availability never changes a recorded score.
    """
    if not ref or Path(ref).is_absolute():
        return False
    base = root.resolve()
    target = (base / ref).resolve()
    return target.is_relative_to(base) and target.exists()
