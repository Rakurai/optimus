"""Trivial evaluator that returns canned EvaluationResult JSON to stdout."""
import argparse
import json
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    args = parser.parse_args()

    result = {
        "aggregate_metrics": {"accuracy": 0.85, "latency_ms": 200.0},
        "passed": True,
        "evaluator_version": "1.0.0",
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
