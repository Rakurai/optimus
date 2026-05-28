"""Trivial runner that returns a canned RunnerOutput JSON to stdout."""

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    parser.add_argument("--output-dir", default=None)
    parser.parse_args()

    payload = {"result": "ok"}
    runner_output = {
        "exit_code": 0,
        "stdout": json.dumps(payload),
        "stderr": "",
    }
    print(json.dumps(runner_output))


if __name__ == "__main__":
    main()
