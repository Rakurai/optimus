"""Text rendering of an experiment's constraint statuses and evidence reference."""

from __future__ import annotations

from collections.abc import Mapping


def constraints_suffix(constraints: Mapping[str, str]) -> str:
    """`` [name=status, ...]`` for the history line, or nothing when there are no constraints."""
    if not constraints:
        return ""
    return " [" + ", ".join(f"{name}={status}" for name, status in constraints.items()) + "]"


def constraint_lines(constraints: Mapping[str, str], evidence_ref: str | None) -> list[str]:
    """The ``show`` lines for constraints and evidence; empty when the record has neither."""
    lines: list[str] = []
    if constraints:
        lines.append(
            "Constraints: " + ", ".join(f"{name}={status}" for name, status in constraints.items())
        )
    if evidence_ref is not None:
        lines.append(f"Evidence: {evidence_ref}")
    return lines
