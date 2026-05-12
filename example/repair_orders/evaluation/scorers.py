"""Scoring functions for repair order evaluation.

Pure Python, stdlib-only. Used directly by the local runner and serialized
to Foundry for the cloud runner.

Each scorer takes two pre-flattened dicts (str->str) and returns a result dict.
"""

import json


def accuracy(predicted: str, ground_truth: str) -> dict:
    """Field-level accuracy: correct / (predicted union ground_truth).

    Args:
        predicted: JSON string of flattened predicted dict.
        ground_truth: JSON string of flattened ground truth dict.

    Returns:
        {"score": float, "true_positive_fields": int, "total_fields": int, "errors": list}
    """
    try:
        pf = json.loads(predicted)
        gf = json.loads(ground_truth)
    except (json.JSONDecodeError, TypeError):
        return {"score": 0.0, "true_positive_fields": 0, "total_fields": 0, "errors": []}

    all_keys = set(pf) | set(gf)
    if not all_keys:
        return {"score": 0.0, "true_positive_fields": 0, "total_fields": 0, "errors": []}

    correct = 0
    errors = []
    for k in all_keys:
        pv = pf.get(k)
        gv = gf.get(k)
        if pv is not None and gv is not None and pv.lower() == gv.lower():
            correct += 1
        else:
            errors.append({"field": k, "predicted": pv, "expected": gv})

    return {
        "score": correct / len(all_keys),
        "true_positive_fields": correct,
        "total_fields": len(all_keys),
        "errors": errors,
    }


def precision(predicted: str, ground_truth: str) -> dict:
    """Field-level precision: correct / total predicted fields.

    Args:
        predicted: JSON string of flattened predicted dict.
        ground_truth: JSON string of flattened ground truth dict.

    Returns:
        {"score": float, "true_positives": int, "false_positives": int, "false_negatives": int, "errors": list}
    """
    try:
        pf = json.loads(predicted)
        gf = json.loads(ground_truth)
    except (json.JSONDecodeError, TypeError):
        return {"score": 0.0, "true_positives": 0, "false_positives": 0, "false_negatives": 0, "errors": []}

    if not pf:
        return {"score": 0.0, "true_positives": 0, "false_positives": 0, "false_negatives": len(gf), "errors": []}

    correct = 0
    errors = []
    for k, v in pf.items():
        gv = gf.get(k)
        if gv is not None and v.lower() == gv.lower():
            correct += 1
        else:
            errors.append({"field": k, "predicted": v, "expected": gv})

    false_positives = len(pf) - correct
    false_negatives = len(gf) - correct
    return {
        "score": correct / len(pf),
        "true_positives": correct,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "errors": errors,
    }


def recall(predicted: str, ground_truth: str) -> dict:
    """Field-level recall: correct / total ground truth fields.

    Args:
        predicted: JSON string of flattened predicted dict.
        ground_truth: JSON string of flattened ground truth dict.

    Returns:
        {"score": float, "true_positives": int, "false_positives": int, "false_negatives": int, "errors": list}
    """
    try:
        pf = json.loads(predicted)
        gf = json.loads(ground_truth)
    except (json.JSONDecodeError, TypeError):
        return {"score": 0.0, "true_positives": 0, "false_positives": 0, "false_negatives": 0, "errors": []}

    if not gf:
        return {"score": 0.0, "true_positives": 0, "false_positives": len(pf), "false_negatives": 0, "errors": []}

    correct = 0
    errors = []
    for k, v in gf.items():
        pv = pf.get(k)
        if pv is not None and pv.lower() == v.lower():
            correct += 1
        else:
            errors.append({"field": k, "predicted": pv, "expected": v})

    false_negatives = len(gf) - correct
    false_positives = len(pf) - correct
    return {
        "score": correct / len(gf),
        "true_positives": correct,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "errors": errors,
    }


# Registry: maps metric name to scorer function
SCORERS = {
    "precision": precision,
    "recall": recall,
}
