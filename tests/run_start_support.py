"""Driver for the run-start and run-reading tests (slice 2 of the SDK-native loop).

Everything runs through the ``clo`` commands against the seeded plugin from
``tests/git_record_support.py``; the loop-dependent part (the scripted proposer edits and canned
Role answers) stays behind that module's ``scripted_roles`` helper, which later slices retire.

Scores are derived by hand from the evaluator formula documented there.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import add_and_commit
from tests.git_record_support import (
    Edit,
    Plugin,
    Script,
    git,
    run_optimization,
    scripted_roles,
)

runner = CliRunner(mix_stderr=False)

# Surface at the experiment commit of ``source_run``: 7 steps, no ``extra.yaml``, no ``lora.yaml``.
# Score 1 - 7/40 = 0.825.
SOURCE_SURFACE_SCORE = 0.825


def optimize_cli(
    plugin: Plugin,
    script: Script,
    *args: str,
    after_evaluation: Edit | None = None,
) -> Result:
    """``clo optimize`` with the scripted Roles, from the plugin directory."""
    with scripted_roles(plugin, script, after_evaluation=after_evaluation):
        return runner.invoke(app, ["optimize", "--plugin-dir", str(plugin.repo), *args])


def read_cli(plugin: Plugin, command: str, *args: str, cwd: Path | None = None) -> Result:
    root = cwd if cwd is not None else plugin.repo
    return runner.invoke(app, [command, "--plugin-dir", str(root), *args])


def stderr_error(result: Result) -> dict[str, object]:
    """The one ``CLIError`` object a ``--output json`` command wrote to stderr."""
    errors = [
        json.loads(line)
        for line in result.stderr.splitlines()
        if line.startswith("{") and '"code"' in line
    ]
    assert len(errors) == 1, result.stderr
    return errors[0]


def run_branches(plugin: Plugin) -> list[str]:
    """Every local run branch in the plugin repository."""
    out = git("branch", "--list", "clo/experiments/*", "--format=%(refname:short)", cwd=plugin.repo)
    return out.splitlines()


def commit_all(plugin: Plugin, message: str) -> str:
    return add_and_commit(message, cwd=plugin.repo)


def head_sha(plugin: Plugin) -> str:
    return git("rev-parse", "HEAD", cwd=plugin.repo)


def source_run(plugin: Plugin, run_id: str = "run-a") -> str:
    """Complete a one-iteration run whose experiment surface differs from the plugin's HEAD.

    Experiment ``exp-001`` has ``steps: 7`` and no ``surfaces/extra.yaml``. Returns its commit sha.
    """
    from tests.git_record_support import both, delete, steps

    script: Script = {"exp-001": [both(steps(7), delete("surfaces/extra.yaml"))]}
    run_optimization(plugin, run_id, script)
    return git("rev-parse", f"clo/experiments/{run_id}", cwd=plugin.repo)
