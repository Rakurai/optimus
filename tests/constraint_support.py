"""Scenario driver for the evaluation-constraint tests.

The plugin is the one from ``tests/git_record_support.py`` with its evaluator replaced by one that
reads the candidate's own verdict from ``surfaces/state.yaml``, so every score, constraint status
and evidence reference in a test is written at the test, not derived by the code under test.

``state.yaml`` lines: ``score: <float>``, ``constraint.<name>: <status>`` (repeatable) and
``evidence: <ref>``. The evaluator prints a constraints object only when the file names one and an
``evidence_ref`` only when it carries an evidence line, so a state without either is the output of
an adapter built before constraints existed.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from tests.git_helpers import add_and_commit
from tests.git_record_support import Edit, Plugin, git, seed_plugin, write

EVALUATOR = '''\
import argparse, json
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
score = 0.0
metrics = {}
constraints = {}
evidence = None
state = Path(args.plugin_dir) / "surfaces" / "state.yaml"
for line in state.read_text().splitlines():
    key, _, value = line.partition(":")
    key, value = key.strip(), value.strip()
    if key == "score":
        score = float(value)
    elif key.startswith("metric."):
        metrics[key.removeprefix("metric.")] = float(value)
    elif key.startswith("constraint."):
        constraints[key.removeprefix("constraint.")] = value
    elif key == "evidence":
        evidence = value
result = {"aggregate_metrics": {"score": score, **metrics}}
if constraints:
    result["constraints"] = constraints
if evidence is not None:
    result["evidence_ref"] = evidence
print(json.dumps(result))
'''


def state_text(
    score: float,
    evidence: str | None = None,
    *,
    metrics: Mapping[str, float] | None = None,
    **constraints: str,
) -> str:
    """The verdict file; ``metrics`` adds secondary metrics beside the primary ``score``."""
    lines = [f"score: {score}"]
    lines += [f"metric.{name}: {value}" for name, value in (metrics or {}).items()]
    lines += [f"constraint.{name}: {status}" for name, status in constraints.items()]
    if evidence is not None:
        lines.append(f"evidence: {evidence}")
    return "\n".join(lines) + "\n"


def state(
    score: float,
    evidence: str | None = None,
    *,
    metrics: Mapping[str, float] | None = None,
    **constraints: str,
) -> Edit:
    """A proposer edit that sets the candidate's verdict."""
    return write(
        "surfaces/state.yaml", state_text(score, evidence, metrics=metrics, **constraints)
    )


def observing(seen: list[str], edit: Edit) -> Edit:
    """An edit that first records the ``state.yaml`` its worktree started from."""

    def observed(worktree: Path) -> None:
        seen.append((worktree / "surfaces" / "state.yaml").read_text())
        edit(worktree)

    return observed


def seed_constrained(
    root: Path,
    baseline: str,
    *,
    max_iterations: int = 2,
    target_score: float | None = None,
    no_improvement_after: int | None = None,
) -> Plugin:
    """A plugin whose baseline verdict is ``baseline`` (see :func:`state_text`)."""
    plugin = seed_plugin(root, max_iterations=max_iterations)
    stop = f"  max_iterations: {max_iterations}\n"
    if target_score is not None:
        stop += f"  target_score: {target_score}\n"
    if no_improvement_after is not None:
        stop += f"  no_improvement_after: {no_improvement_after}\n"
    (plugin.repo / "clo" / "policy.yaml").write_text(
        f"objective:\n  primary_metric: score\n  direction: maximize\nstop_conditions:\n{stop}"
    )
    (plugin.repo / "clo" / "evaluator.py").write_text(EVALUATOR)
    (plugin.repo / "surfaces" / "state.yaml").write_text(baseline)
    add_and_commit("constrained evaluator and baseline verdict", cwd=plugin.repo)
    return plugin


def message_of(plugin: Plugin, rev: str) -> str:
    return git("log", "-1", "--format=%B", rev, cwd=plugin.repo)


def commit_message(
    experiment_id: str,
    *,
    outcome: str = "measured",
    after: float | None,
    constraints: dict[str, str] | None = None,
    evidence: str | None = None,
) -> str:
    """A success or revise commit message as the record format specifies, written by hand."""
    trailers = [
        "CLO-Run: run-x",
        f"CLO-Experiment: {experiment_id}",
        f"CLO-Outcome: {outcome}",
        "CLO-Primary-Metric: score",
        "CLO-Primary-Before: 0.5",
        f"CLO-Primary-After: {'N/A' if after is None else after}",
    ]
    trailers += [f"CLO-Constraint: {name}={status}" for name, status in (constraints or {}).items()]
    if evidence is not None:
        trailers.append(f"CLO-Evidence: {evidence}")
    return f"clo-exp: {experiment_id}\n\nHypothesis:\nh\n\n" + "\n".join(trailers)


def baseline_message(after: float, constraints: dict[str, str] | None = None) -> str:
    trailers = [
        "CLO-Run: run-x",
        "CLO-Baseline: measured",
        "CLO-Primary-Metric: score",
        f"CLO-Primary-After: {after}",
    ]
    trailers += [f"CLO-Constraint: {name}={status}" for name, status in (constraints or {}).items()]
    return "clo: baseline run-x\n\n" + "\n".join(trailers)
