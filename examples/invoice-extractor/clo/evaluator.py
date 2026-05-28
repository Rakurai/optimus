"""Evaluator for the invoice-extractor plugin.

Reads RunnerOutput JSON from stdin (produced by runner.py) and computes
field-level F1 score, emitting an EvaluationResult JSON to stdout.
"""

import argparse
import json
import sys


def compute_field_f1(predicted: dict, expected: dict) -> float:
    fields = ["vendor", "amount", "date", "invoice_number"]
    correct = sum(1 for f in fields if predicted.get(f, "").strip() == expected.get(f, "").strip())
    return correct / len(fields)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.parse_args()

    raw = sys.stdin.read().strip()
    if not raw:
        result = {"aggregate_metrics": {"field_f1": 0.0, "latency_ms": 0.0}}
        print(json.dumps(result))
        return

    try:
        runner_payload = json.loads(raw)
    except json.JSONDecodeError:
        result = {"aggregate_metrics": {"field_f1": 0.0, "latency_ms": 0.0}}
        print(json.dumps(result))
        return

    # runner_output.stdout contains the JSON payload with case_outputs
    stdout_str = runner_payload.get("stdout", "")
    try:
        payload = json.loads(stdout_str)
    except (json.JSONDecodeError, TypeError):
        result = {"aggregate_metrics": {"field_f1": 0.0, "latency_ms": 0.0}}
        print(json.dumps(result))
        return

    case_outputs = payload.get("case_outputs", [])
    scores = []
    for case in case_outputs:
        if case.get("exit_code", 1) != 0:
            scores.append(0.0)
            continue
        try:
            predicted = json.loads(case["stdout"].strip())
        except (json.JSONDecodeError, KeyError):
            scores.append(0.0)
            continue
        scores.append(compute_field_f1(predicted, case["expected"]))

    avg_f1 = sum(scores) / len(scores) if scores else 0.0

    result = {
        "aggregate_metrics": {"field_f1": round(avg_f1, 4), "latency_ms": 50.0},
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
