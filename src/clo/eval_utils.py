"""Utilities for evaluator authors.

Helpers for producing the rich per-case and per-field breakdowns
that IterationContextProvider surfaces to the failure analyst agent.
"""

from __future__ import annotations

from clo.models.evaluation import FieldScore


def flatten_json(
    obj: object,
    *,
    prefix: str = "",
    sep: str = ".",
) -> dict[str, str]:
    """Recursively flatten a nested dict/list into dot-notation keys.

    >>> flatten_json({"a": {"b": 1}, "c": [2, 3]})
    {'a.b': '1', 'c.0': '2', 'c.1': '3'}
    """
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}{sep}{k}" if prefix else k
            out.update(flatten_json(v, prefix=key, sep=sep))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            key = f"{prefix}{sep}{i}" if prefix else str(i)
            out.update(flatten_json(v, prefix=key, sep=sep))
    else:
        out[prefix] = str(obj) if obj is not None else ""
    return out


def field_level_scores(
    predicted: dict[str, str],
    expected: dict[str, str],
) -> list[FieldScore]:
    """Compute per-field precision, recall, and F1 between two flat dicts.

    Both dicts should be flattened (e.g. via flatten_json). A field is
    considered a match when both key and value are equal.
    """
    all_fields = sorted(set(predicted) | set(expected))
    scores: list[FieldScore] = []

    for field in all_fields:
        pred_val = predicted.get(field)
        exp_val = expected.get(field)

        tp = 1.0 if pred_val is not None and pred_val == exp_val else 0.0
        fp = 1.0 if pred_val is not None and pred_val != exp_val else 0.0
        fn = 1.0 if pred_val is None and exp_val is not None else 0.0

        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

        scores.append(FieldScore(field=field, precision=precision, recall=recall, f1=f1))

    return scores
