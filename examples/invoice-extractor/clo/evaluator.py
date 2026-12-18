"""Evaluator for the invoice-extractor plugin.

Reads RunnerOutput JSON from stdin (produced by runner.py) and computes
field-level F1 score, emitting an EvaluationResult JSON to stdout.

A case whose output is wrong scores 0.0. A runner result that cannot be read, or a case whose
plugin run failed, fails the evaluator instead of scoring.
"""

import argparse
import json
import sys

FIELDS = ["vendor", "amount", "date", "invoice_number"]


def compute_field_f1(predicted: object, expected: dict) -> float:
    if not isinstance(predicted, dict):
        return 0.0
    correct = sum(
        1
        for f in FIELDS
        if isinstance(predicted.get(f), str) and predicted[f].strip() == expected[f].strip()
    )
    return correct / len(FIELDS)


def read_cases(raw: str) -> list[dict]:
    """The runner's case outputs, or exit with the reason they cannot be scored."""
    try:
        runner_output = json.loads(raw)
        if runner_output["exit_code"] != 0:
            sys.exit(f"the runner failed with status {runner_output['exit_code']}")
        cases = json.loads(runner_output["stdout"])["case_outputs"]
    except (ValueError, KeyError, TypeError):
        sys.exit("the runner printed no readable case outputs")
    if not isinstance(cases, list) or not cases:
        sys.exit("the runner reported no cases")
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("stdout"), str):
            sys.exit("the runner reported a case without its output")
        if case.get("exit_code") != 0:
            sys.exit(f"the plugin failed on case {case.get('case_id')}")
        if not isinstance(case.get("expected"), dict) or not all(
            isinstance(case["expected"].get(f), str) for f in FIELDS
        ):
            sys.exit(f"case {case.get('case_id')} has no expected fields")
    return cases


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.parse_args()

    scores = []
    for case in read_cases(sys.stdin.read()):
        try:
            predicted = json.loads(case["stdout"])
        except ValueError:
            predicted = None
        scores.append(compute_field_f1(predicted, case["expected"]))

    avg_f1 = sum(scores) / len(scores)
    print(json.dumps({"aggregate_metrics": {"field_f1": round(avg_f1, 4)}}))


if __name__ == "__main__":
    main()
