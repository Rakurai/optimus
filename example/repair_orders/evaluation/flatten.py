"""Flatten nested JSON objects into dot-notation key-value dicts and apply field filtering."""

import json


def flatten_json(obj: object, parent_key: str = "", sep: str = ".") -> dict[str, str]:
    """Recursively flatten a nested dict/list into dot-notation key-value pairs.

    Arrays are indexed: sections.0.header.customer_name
    Values are stringified for comparison.
    """
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            new_key = f"{parent_key}{sep}{k}" if parent_key else k
            out.update(flatten_json(v, new_key, sep))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            new_key = f"{parent_key}{sep}{i}" if parent_key else str(i)
            out.update(flatten_json(v, new_key, sep))
    else:
        out[parent_key] = "null" if obj is None else str(obj).strip()
    return out


def filter_fields(flat: dict[str, str], fields: list[str] | None) -> dict[str, str]:
    """Filter a flattened dict to only keys matching the given prefixes."""
    if fields is None:
        return flat
    return {k: v for k, v in flat.items() if any(k.startswith(f) for f in fields)}


def prepare_row(
    predicted: dict,
    ground_truth: dict,
    fields: list[str] | None = None,
) -> dict:
    """Flatten and filter predicted/ground_truth into an eval row.

    Returns a dict with 'predicted' and 'ground_truth' as JSON strings
    of the flattened, filtered key-value dicts.
    """
    pred_flat = filter_fields(flatten_json(predicted), fields)
    gt_flat = filter_fields(flatten_json(ground_truth), fields)
    return {
        "predicted": json.dumps(pred_flat),
        "ground_truth": json.dumps(gt_flat),
    }
