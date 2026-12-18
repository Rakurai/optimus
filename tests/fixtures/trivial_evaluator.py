"""Evaluator that reads RunnerOutput JSON from stdin and emits EvaluationResult JSON."""

import argparse
import json
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.parse_args()

    # Consume stdin (runner output) but ignore it for this trivial evaluator
    sys.stdin.read()

    result = {
        "aggregate_metrics": {"accuracy": 0.85, "latency_ms": 200.0},
        "evaluator_version": "2.0.0",
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
