"""The ``clo/runner.py`` and ``clo/evaluator.py`` scripts that ``scaffold`` and ``init`` generate.

They follow the two-script contract of :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter`:
the runner executes the manifest's entrypoint and prints a ``RunnerOutput`` JSON object; the
evaluator reads that object from stdin and prints an ``EvaluationResult`` JSON object.
"""

from __future__ import annotations

import os
from pathlib import Path

_RUNNER = '''"""Runner: runs the plugin on a sample and prints a RunnerOutput JSON object to stdout.

A plugin that fails or times out fails this runner too, so the failure is never scored.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

SAMPLE_INPUT = {"text": "sample input"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text())
    try:
        proc = subprocess.run(
            manifest["runtime"]["entrypoint"].split(),
            input=json.dumps(SAMPLE_INPUT),
            capture_output=True,
            text=True,
            cwd=args.plugin_dir,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired:
        sys.exit("the plugin timed out after 30s")

    print(
        json.dumps(
            {
                "exit_code": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "sample": SAMPLE_INPUT,
            }
        )
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        sys.exit(f"the plugin exited with status {proc.returncode}")


if __name__ == "__main__":
    main()
'''

_EVALUATOR = '''"""Evaluator: scores the runner's output on stdin and prints an EvaluationResult JSON object.

Accuracy is 1.0 when the plugin printed back the sample the runner gave it, and 0.0 when it
printed anything else. A runner result that cannot be read fails the evaluator instead of scoring.
"""
import argparse
import json
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.parse_args()

    try:
        runner_output = json.load(sys.stdin)
    except ValueError:
        sys.exit("the runner printed no JSON result")
    if (
        not isinstance(runner_output, dict)
        or runner_output.get("exit_code") != 0
        or not isinstance(runner_output.get("stdout"), str)
        or "sample" not in runner_output
    ):
        sys.exit("the runner result is not a successful run with stdout and sample")

    # TODO: replace this echo check with a score for what your plugin should produce.
    try:
        printed = json.loads(runner_output["stdout"])
    except ValueError:
        printed = None
    accuracy = 1.0 if printed == runner_output["sample"] else 0.0
    print(json.dumps({"aggregate_metrics": {"accuracy": accuracy}}))


if __name__ == "__main__":
    main()
'''


PLUGIN_SCRIPTS = {"runner.py": _RUNNER, "evaluator.py": _EVALUATOR}


def write_plugin_scripts(clo_dir: Path) -> None:
    """Write ``runner.py`` and ``evaluator.py`` into ``clo_dir``, keeping any that exist."""
    for name, content in PLUGIN_SCRIPTS.items():
        path = clo_dir / name
        if not os.path.lexists(path):
            path.write_text(content)
