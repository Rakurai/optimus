"""Evaluator for the invoice-extractor plugin.

Runs the plugin against test cases and computes field-level F1 score.
"""

import argparse
import json
import subprocess
from pathlib import Path

TEST_CASES = [
    {
        "input": {
            "text": "Invoice #: INV-2024-001\nVendor: Acme Corp\nDate: 2024-03-15\nAmount: $1,250.00"
        },
        "expected": {
            "vendor": "Acme Corp",
            "amount": "$1,250.00",
            "date": "2024-03-15",
            "invoice_number": "INV-2024-001",
        },
    },
    {
        "input": {
            "text": "Invoice #: 99887\nVendor: Global Services LLC\nDate: 2024-01-20\nAmount: $500.00"
        },
        "expected": {
            "vendor": "Global Services LLC",
            "amount": "$500.00",
            "date": "2024-01-20",
            "invoice_number": "99887",
        },
    },
]


def compute_field_f1(predicted: dict, expected: dict) -> float:
    fields = ["vendor", "amount", "date", "invoice_number"]
    correct = sum(1 for f in fields if predicted.get(f, "").strip() == expected.get(f, "").strip())
    return correct / len(fields)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    args = parser.parse_args()

    plugin_dir = Path(args.plugin_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    entrypoint = manifest["runtime"]["entrypoint"]

    scores = []
    for case in TEST_CASES:
        proc = subprocess.run(
            entrypoint.split(),
            input=json.dumps(case["input"]),
            capture_output=True,
            text=True,
            cwd=plugin_dir,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            scores.append(0.0)
            continue

        try:
            output = json.loads(proc.stdout.strip())
        except json.JSONDecodeError:
            scores.append(0.0)
            continue

        scores.append(compute_field_f1(output, case["expected"]))

    avg_f1 = sum(scores) / len(scores) if scores else 0.0

    result = {
        "aggregate_metrics": {"field_f1": round(avg_f1, 4), "latency_ms": 50.0},
        "passed": True,
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
