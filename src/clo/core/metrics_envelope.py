"""Codec for the experiment-commit metrics block.

Experiment commits persist the full ``metrics_after`` vector (``metrics_before`` is written
empty) as a fenced JSON block in the commit body. The human-readable ``Result:`` section is for people
reading ``git log``; this block is the machine-readable source of the complete metric vector.
:func:`read` returns ``None`` when a message carries no parseable block.
"""

from __future__ import annotations

import json
import re

__all__ = ["read", "write"]


_FENCE_TAG = "clo-metrics"
_FENCE_RE = re.compile(rf"```{_FENCE_TAG}\s*\n(.*?)\n```", re.DOTALL)


def write(
    metrics_before: dict[str, float] | None,
    metrics_after: dict[str, float] | None,
) -> str:
    """Render the fenced ``clo-metrics`` JSON block for a commit body."""
    payload = {
        "metrics_before": metrics_before or {},
        "metrics_after": metrics_after or {},
    }
    body = json.dumps(payload, indent=2)
    return f"```{_FENCE_TAG}\n{body}\n```"


def read(commit_message: str) -> tuple[dict[str, float], dict[str, float]] | None:
    """Extract the full metric vectors from a commit message.

    Returns ``(metrics_before, metrics_after)`` or ``None`` when the message
    carries no parseable ``clo-metrics`` block.
    """
    match = _FENCE_RE.search(commit_message)
    if match is None:
        return None
    try:
        payload = json.loads(match.group(1))
        before = {str(k): float(v) for k, v in payload.get("metrics_before", {}).items()}
        after = {str(k): float(v) for k, v in payload.get("metrics_after", {}).items()}
    except (ValueError, TypeError, AttributeError):
        return None
    return before, after
