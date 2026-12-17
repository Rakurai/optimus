"""A file-sensitive offline workload whose runner and evaluator log each real invocation and can
be told to change files.

``install`` replaces the seeded plugin's runner and evaluator (``tests/git_record_support.py``)
with instrumented ones that score the same way (``1 - steps / 40``, plus 0.05 for
``surfaces/extra.yaml`` and 0.1 for ``surfaces/lora.yaml``; baseline 0.55, 7 steps 0.875). Every
invocation appends one JSON line to a log outside the repository, so a test counts real
executions and sees what each one read: the sampler text, the ``--policy`` file and the
``--output-dir`` it was given. The runner writes ``result.bin`` into its output directory with
bytes naming the invocation (``exp-2`` is the second candidate execution of the run), so two
executions leave the same filename with different contents.

A plan changes files after the invocation has read its inputs and computed its answer, so the
score stays plausible: ``{"runner": {"exp:2": [edit(...)]}}`` makes the second candidate
execution's runner rewrite a file. Keys are ``<kind>:<n>`` with kind ``exp`` (a candidate
worktree) or ``baseline``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from clo.core.git_ops import add_and_commit
from tests.git_record_support import Plugin

Op = dict[str, str]
Plan = dict[str, dict[str, list[Op]]]

_SHARED = '''\
import json, os, sys
from pathlib import Path

LOG = Path(@LOG@)
PLAN = json.loads(@PLAN@)


def _begin(role, root, extra):
    kind = "exp" if "-exp-" in root.name else "baseline"
    seen = [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []
    n = 1 + sum(1 for r in seen if r["role"] == role and r["kind"] == kind)
    sampler = (root / "surfaces" / "sampler.yaml").read_text()
    record = {"role": role, "kind": kind, "n": n, "root": str(root), "sampler": sampler, **extra}
    with LOG.open("a") as fh:
        fh.write(json.dumps(record) + "\\n")
    return kind, n, sampler


def _apply(role, kind, n, root, policy_path):
    for op in PLAN.get(role, {}).get(f"{kind}:{n}", []):
        if op["op"] == "delete":
            (root / op["rel"]).unlink()
        elif op["op"] == "policy":
            Path(policy_path).write_text(op["text"])
        else:
            (root / op["rel"]).write_text(op["text"])


def _steps(sampler):
    steps = None
    for line in sampler.splitlines():
        if line.startswith("steps:"):
            steps = int(line.split(":")[1])
    return steps
'''

_RUNNER = (
    _SHARED
    + '''
import argparse

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
root = Path(args.plugin_dir)
policy = Path(args.policy).read_text() if args.policy else None
kind, n, sampler = _begin(
    "runner", root, {"output_dir": args.output_dir, "policy": policy}
)
steps = _steps(sampler)
Path(args.trace_dir).mkdir(parents=True, exist_ok=True)
(Path(args.trace_dir) / "trace.json").write_text(json.dumps({"steps": steps}))
if args.output_dir:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.bin").write_bytes(f"{kind}-{n}".encode())
_apply("runner", kind, n, root, args.policy)
if steps is None or steps <= 0:
    print("sampler steps must be positive", file=sys.stderr)
    sys.exit(1)
print("ok")
'''
)

_EVALUATOR = (
    _SHARED
    + '''
import argparse

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
root = Path(args.plugin_dir)
kind, n, sampler = _begin("evaluator", root, {})
steps = _steps(sampler) or 0
extra = (root / "surfaces" / "extra.yaml").exists()
lora = (root / "surfaces" / "lora.yaml").exists()
base = 0.0 if steps >= 40 else max(0.0, 1 - steps / 40)
score = 0.0 if steps >= 40 else round(base + (0.05 if extra else 0) + (0.1 if lora else 0), 4)
_apply("evaluator", kind, n, root, None)
print(json.dumps({"aggregate_metrics": {"score": score}}))
'''
)


def edit(rel: str, text: str) -> Op:
    """Rewrite an existing file."""
    return {"op": "edit", "rel": rel, "text": text}


def add(rel: str, text: str) -> Op:
    """Create a file that was not there."""
    return {"op": "add", "rel": rel, "text": text}


def delete(rel: str) -> Op:
    """Remove a file."""
    return {"op": "delete", "rel": rel}


def overwrite_policy(text: str) -> Op:
    """Rewrite the file the runner was handed with ``--policy`` (runner only)."""
    return {"op": "policy", "text": text}


@dataclass
class Workload:
    """The installed workload and the log of what it ran."""

    plugin: Plugin
    log: Path
    plan: Plan = field(default_factory=dict)

    def invocations(self, role: str, kind: str) -> list[dict[str, str]]:
        """Every logged invocation of ``role`` (``runner`` or ``evaluator``) in ``kind``
        (``exp`` or ``baseline``), in order."""
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [r for r in rows if r["role"] == role and r["kind"] == kind]

    def executions(self) -> list[dict[str, str]]:
        """The candidate executions: runner invocations in an experiment worktree."""
        return self.invocations("runner", "exp")

    def output_dirs(self) -> list[Path]:
        """The ``--output-dir`` each candidate execution was given, resolved, in order."""
        return [Path(r["output_dir"]).resolve() for r in self.executions()]


def install(plugin: Plugin, log: Path, plan: Plan | None = None) -> Workload:
    """Commit the instrumented runner and evaluator into the plugin."""
    chosen = plan or {}
    for name, source in (("runner", _RUNNER), ("evaluator", _EVALUATOR)):
        text = source.replace("@LOG@", repr(str(log))).replace("@PLAN@", repr(json.dumps(chosen)))
        (plugin.repo / "clo" / f"{name}.py").write_text(text)
    add_and_commit("instrument the workload", cwd=plugin.repo)
    return Workload(plugin, log, chosen)
