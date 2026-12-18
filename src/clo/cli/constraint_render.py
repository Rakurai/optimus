"""Text rendering of an experiment's constraint statuses."""

from __future__ import annotations

from collections.abc import Mapping


def constraints_suffix(constraints: Mapping[str, str]) -> str:
    """`` [name=status, ...]`` for the history line, or nothing when there are no constraints."""
    if not constraints:
        return ""
    return " [" + ", ".join(f"{name}={status}" for name, status in constraints.items()) + "]"


def constraint_line(constraints: Mapping[str, str]) -> str | None:
    """The ``show`` line for constraint statuses, or ``None`` when there are none."""
    if not constraints:
        return None
    return "Constraints: " + ", ".join(f"{name}={status}" for name, status in constraints.items())
