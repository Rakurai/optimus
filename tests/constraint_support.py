"""A hand-written experiment commit message for the constraint history tests."""

from __future__ import annotations


def commit_message(
    experiment_id: str,
    *,
    outcome: str = "measured",
    after: float | None,
    constraints: dict[str, str] | None = None,
    evidence: str | None = None,
) -> str:
    """A success or revise commit message as the record format specifies, written by hand."""
    trailers = [
        "CLO-Run: run-x",
        f"CLO-Experiment: {experiment_id}",
        f"CLO-Outcome: {outcome}",
        "CLO-Primary-Metric: score",
        f"CLO-Primary-After: {'N/A' if after is None else after}",
    ]
    trailers += [f"CLO-Constraint: {name}={status}" for name, status in (constraints or {}).items()]
    if evidence is not None:
        trailers.append(f"CLO-Evidence: {evidence}")
    return f"clo-exp: {experiment_id}\n\nHypothesis:\nh\n\n" + "\n".join(trailers)
