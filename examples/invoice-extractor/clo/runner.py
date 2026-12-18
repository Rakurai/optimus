"""Runner for the invoice-extractor plugin.

Executes the plugin against test cases and emits a RunnerOutput JSON to stdout.
Heavy artifacts (case outputs) are persisted under output_dir when provided.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

TEST_CASES = [
    {
        "case_id": "INV-2024-001",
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
        "case_id": "INV-99887",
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    plugin_dir = Path(args.plugin_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    entrypoint = manifest["runtime"]["entrypoint"]

    output_dir = Path(args.output_dir) if args.output_dir else None
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)

    case_outputs: list[dict] = []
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
        case_output = {
            "case_id": case["case_id"],
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "expected": case["expected"],
        }
        case_outputs.append(case_output)

    payload = {"case_outputs": case_outputs}

    if output_dir is not None:
        (output_dir / "runner_output.json").write_text(json.dumps(payload, indent=2))

    failed = [c["case_id"] for c in case_outputs if c["exit_code"] != 0]
    runner_output = {
        "exit_code": 1 if failed else 0,
        "stdout": json.dumps(payload),
        "stderr": "",
    }
    print(json.dumps(runner_output))
    if failed:
        sys.exit(f"the plugin failed on: {', '.join(failed)}")


if __name__ == "__main__":
    main()
