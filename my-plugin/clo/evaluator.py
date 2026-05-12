"""Example evaluator."""

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    parser.parse_args()

    result = {"aggregate_metrics": {"accuracy": 0.5}, "passed": True}
    print(json.dumps(result))  # noqa: T201


if __name__ == "__main__":
    main()
