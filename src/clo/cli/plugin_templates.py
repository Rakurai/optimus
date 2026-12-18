"""The ``clo/runner.py`` and ``clo/evaluator.py`` scripts that ``scaffold`` and ``init`` generate.

They follow the two-script contract of :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter`:
the runner executes the manifest's entrypoint and prints a ``RunnerOutput`` JSON object; the
evaluator reads that object from stdin and prints an ``EvaluationResult`` JSON object.
"""

from __future__ import annotations

import os
from pathlib import Path

_RUNNER = '''"""Runner: executes the plugin and prints a RunnerOutput JSON object to stdout."""
import argparse
import json
import subprocess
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
    proc = subprocess.run(
        manifest["runtime"]["entrypoint"].split(),
        input=json.dumps(SAMPLE_INPUT),
        capture_output=True,
        text=True,
        cwd=args.plugin_dir,
        timeout=30,
        check=False,
    )
    print(json.dumps({"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}))


if __name__ == "__main__":
    main()
'''

_EVALUATOR = '''"""Evaluator: reads the runner's output on stdin and prints an EvaluationResult JSON object."""
import argparse
import json
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.parse_args()

    runner_output = json.load(sys.stdin)
    # TODO: score runner_output["stdout"] against what the plugin should have produced.
    print(json.dumps({"aggregate_metrics": {"accuracy": 0.0}}))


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
