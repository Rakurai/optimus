"""Offline harness for the git-truth spike (issue #1).

Everything here runs real Git in temporary repositories and the real Optimus
modules (`clo.core.run_loop.optimize`, `clo.core.git_ops`, `clo apply`,
`clo show`). Nothing calls an LLM: the workflow's `run_iteration` is replaced by
a scripted function that edits the iteration worktree, runs the real
`CLISubprocessAdapter` against it, and returns one of the real terminal types.

Two kinds of driver feed the same analysis:

* `run_real_loop` drives the unmodified loop on `main` (variant "current"), or
  the loop with a throw-away repair prototype wrapped around it (variant "p1").
* `Sim` is an independent loop that implements the two candidate commit shapes
  ("patch+meta" and "single") with plumbing chosen to answer the spike's
  questions. It is a model of a design, not a proposal for code.

Run `uv run --python 3.12 python plans/git-truth/spike-results/spike_harness.py --help`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

from typer.testing import CliRunner

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.cli.app import app as clo_app
from clo.core import run_loop as run_loop_mod
from clo.core.experiment_history import derive_best_experiment
from clo.core.git_ops import (
    add_and_commit,
    commit_abandoned,
    commit_experiment,
    get_diff_stat,
    get_experiment_log,
    init_repo,
)
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, optimize
from clo.messages import (
    AbandonSignal,
    FailureEvalOutput,
    IterationCommitted,
    IterationInput,
    SuccessEvalOutput,
)
from clo.models.abandon_envelope import RepairBurnoutPayload
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.evaluation import ExecutionConfig
from clo.models.experiment import ExperimentRecord

SURF = "surfaces"
BASELINE_STEPS = 20

# --------------------------------------------------------------------------
# Plugin fixture: a seeded repository whose evaluator scores the surface
# --------------------------------------------------------------------------

RUNNER = '''\
import argparse, os, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
root = Path(args.plugin_dir)
steps = None
for line in (root / "surfaces" / "sampler.yaml").read_text().splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
Path(args.trace_dir).mkdir(parents=True, exist_ok=True)
(Path(args.trace_dir) / "trace.json").write_text('{"steps": %s}' % steps)
if args.output_dir:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    kb = int(os.environ.get("CLO_SPIKE_OUTPUT_KB", "1"))
    (out / "result.bin").write_bytes(os.urandom(kb * 1024))
if steps is None or steps <= 0:
    print("sampler steps must be positive", file=sys.stderr)
    sys.exit(1)
print("ok")
'''

EVALUATOR = '''\
import argparse, json
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
root = Path(args.plugin_dir)
steps = 0
for line in (root / "surfaces" / "sampler.yaml").read_text().splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
extra = (root / "surfaces" / "extra.yaml").exists()
lora = (root / "surfaces" / "lora.yaml").exists()
base = 0.0 if steps >= 40 else max(0.0, 1 - steps / 40)
score = round(base + (0.05 if extra else 0) + (0.1 if lora else 0), 4)
if steps >= 40:
    score = 0.0
print(json.dumps({"aggregate_metrics": {"score": score}}))
'''

MANIFEST = {
    "id": "spike-plugin",
    "name": "Spike Plugin",
    "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
    "evaluation": {"evaluator": "clo/evaluator.py"},
    "surface": [
        {"id": "surfaces", "kind": "yaml_config", "path": "surfaces", "directory": True},
    ],
}


def policy_yaml(max_iterations: int) -> str:
    return (
        "objective:\n  primary_metric: score\n  direction: maximize\n"
        f"stop_conditions:\n  max_iterations: {max_iterations}\n"
    )


def g(*args: str, cwd: Path, env: dict[str, str] | None = None, check: bool = True) -> str:
    full_env = {**os.environ, **(env or {})}
    r = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, env=full_env, check=False
    )
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {r.stderr.strip()}")
    return r.stdout.rstrip("\n")


def make_repo(root: Path, max_iterations: int, name: str = "plugin-repo") -> Path:
    """Seed repository: surfaces/sampler.yaml steps=20, surfaces/extra.yaml, no .gitignore."""
    repo = root / name
    repo.mkdir(parents=True)
    init_repo(repo)
    g("config", "commit.gpgsign", "false", cwd=repo)
    g("symbolic-ref", "HEAD", "refs/heads/main", cwd=repo)
    (repo / "surfaces").mkdir()
    (repo / "surfaces" / "sampler.yaml").write_text(f"steps: {BASELINE_STEPS}\n")
    (repo / "surfaces" / "extra.yaml").write_text("lora: none\n")
    (repo / "plugin").mkdir()
    (repo / "plugin" / "run.py").write_text("print('plugin')\n")
    (repo / "clo").mkdir()
    (repo / "clo" / "manifest.json").write_text(json.dumps(MANIFEST, indent=2))
    (repo / "clo" / "policy.yaml").write_text(policy_yaml(max_iterations))
    (repo / "clo" / "runner.py").write_text(RUNNER)
    (repo / "clo" / "evaluator.py").write_text(EVALUATOR)
    add_and_commit("seed plugin", cwd=repo)
    return repo


# --------------------------------------------------------------------------
# Scripted iterations (replace the LLM-driven workflow)
# --------------------------------------------------------------------------

Op = tuple[str, ...]


@dataclass
class Attempt:
    ops: list[Op]


@dataclass
class Iter:
    attempts: list[Attempt]
    expect: str = "commit"  # "commit" or "abandon"; sets the policy budget
    on_failure: str = "exhaust"  # "exhaust" -> repair burnout, "revise" -> revise terminal
    hypothesis: str = "scripted hypothesis"


def steps(n: int) -> Op:
    return ("steps", str(n))


def write(path: str, text: str) -> Op:
    return ("write", path, text)


def delete(path: str) -> Op:
    return ("delete", path)


def one(*ops: Op, **kw: Any) -> Iter:
    return Iter([Attempt(list(ops))], **kw)


CASES: dict[str, list[Iter]] = {
    "improvement": [one(steps(7)), one(steps(15))],
    "regression": [one(steps(30)), one(steps(15))],
    "exhausted_repair": [
        Iter([Attempt([steps(0)]), Attempt([steps(0)]), Attempt([steps(-1)])], expect="abandon"),
        one(steps(15)),
    ],
    "revise": [Iter([Attempt([steps(0)])], on_failure="revise"), one(steps(15))],
    "zero_score": [one(steps(40)), one(steps(15))],
    "added_file": [one(steps(7), write("surfaces/lora.yaml", "rank: 8\n")), one(steps(15))],
    "deletion": [one(delete("surfaces/extra.yaml"), steps(15)), one(steps(12))],
}

LINEAGE: list[Iter] = [
    one(steps(7)),  # improvement: 0.875
    one(steps(30)),  # regression:  0.300
    one(write("surfaces/lora.yaml", "rank: 8\n")),  # orthogonal edit, never touches steps
]


def n_committed(script: list[Iter]) -> int:
    return sum(1 for it in script if it.expect == "commit")


def apply_ops(wt: Path, ops: list[Op]) -> None:
    for op in ops:
        if op[0] == "steps":
            (wt / SURF / "sampler.yaml").write_text(f"steps: {op[1]}\n")
        elif op[0] == "write":
            (wt / op[1]).write_text(op[2])
        elif op[0] == "delete":
            (wt / op[1]).unlink()


# --------------------------------------------------------------------------
# Tree description and hashing helpers
# --------------------------------------------------------------------------


def desc_dir(root: Path) -> str:
    s = root / SURF
    steps_v = "?"
    f = s / "sampler.yaml"
    if f.exists():
        steps_v = f.read_text().split(":")[1].strip()
    return (
        f"steps={steps_v} extra={'Y' if (s / 'extra.yaml').exists() else '-'}"
        f" lora={'Y' if (s / 'lora.yaml').exists() else '-'}"
    )


def desc_rev(repo: Path, rev: str) -> str:
    def has(p: str) -> bool:
        return (
            subprocess.run(
                ["git", "cat-file", "-e", f"{rev}:{p}"], cwd=repo, capture_output=True, check=False
            ).returncode
            == 0
        )

    steps_v = "?"
    if has("surfaces/sampler.yaml"):
        steps_v = g("show", f"{rev}:surfaces/sampler.yaml", cwd=repo).split(":")[1].strip()
    return (
        f"steps={steps_v} extra={'Y' if has('surfaces/extra.yaml') else '-'}"
        f" lora={'Y' if has('surfaces/lora.yaml') else '-'}"
    )


def _temp_index_tree(wt: Path, pathspec: list[str]) -> str:
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "index")}
        g("read-tree", "--empty", cwd=wt, env=env)
        g("add", "-A", "--", *pathspec, cwd=wt, env=env)
        return g("write-tree", cwd=wt, env=env)


def surface_subtree(wt: Path) -> str:
    """Hash of the surface subtree as a path-scoped stage of the worktree would store it."""
    return g("rev-parse", f"{_temp_index_tree(wt, [SURF])}:{SURF}", cwd=wt)


def broad_extra_paths(wt: Path) -> list[str]:
    """Paths `git add -A` in this worktree would add that HEAD does not track."""
    tree = _temp_index_tree(wt, ["."])
    staged = set(g("ls-tree", "-r", "--name-only", tree, cwd=wt).splitlines())
    tracked = set(g("ls-tree", "-r", "--name-only", "HEAD", cwd=wt).splitlines())
    return sorted(staged - tracked)


def subtree_of(repo: Path, rev: str) -> str | None:
    r = subprocess.run(
        ["git", "rev-parse", f"{rev}:{SURF}"], cwd=repo, capture_output=True, text=True, check=False
    )
    return r.stdout.strip() if r.returncode == 0 else None


def short(x: str | None) -> str:
    return x[:7] if x else "-"


# --------------------------------------------------------------------------
# Scoring a revision (used for "does the commit explain its metric")
# --------------------------------------------------------------------------


def score_of(repo: Path, rev: str, scratch: Path) -> float | None:
    adapter = CLISubprocessAdapter()
    wt = scratch / f"score-{rev[:10]}-{len(list(scratch.iterdir()))}"
    g("worktree", "add", "--detach", str(wt), rev, cwd=repo)
    try:
        manifest = PluginContext.load_manifest_only(wt).manifest
        cfg = ExecutionConfig(
            policy_path=wt / "clo" / "policy.yaml",
            trace_dir=scratch / "traces",
            output_dir=scratch / "out",
            env={},
        )
        out = adapter.run(wt, manifest, cfg)
        res = adapter.evaluate(out, wt, manifest)
        return res.aggregate_metrics.get("score")
    finally:
        g("worktree", "remove", "--force", str(wt), cwd=repo, check=False)


# --------------------------------------------------------------------------
# Trace records
# --------------------------------------------------------------------------


@dataclass
class IterTrace:
    exp_id: str
    start_commit: str = ""
    start_desc: str = ""
    start_subtree: str = ""
    attempts: int = 0
    check_diff_names: list[str] = field(default_factory=list)
    untracked_in_surface: list[str] = field(default_factory=list)
    broad_extra: list[str] = field(default_factory=list)
    evaluated_subtree: str | None = None
    evaluated_desc: str | None = None
    evaluated_score: float | None = None
    last_attempt_desc: str | None = None
    last_attempt_subtree: str | None = None
    terminal: str = ""
    final_sha: str | None = None
    patch_shas: list[str] = field(default_factory=list)
    observer_commit_ref: str | None = None
    failed_ref: str | None = None
    proposer_calls: int = 0


@dataclass
class Fired:
    done: set[str] = field(default_factory=set)


def run_attempts(
    wt: Path,
    it: Iter,
    *,
    adapter: CLISubprocessAdapter,
    manifest: Any,
    output_dir: Path,
    baseline_ref: str,
    trace: IterTrace,
    after_attempt: Callable[[int], None] | None = None,
    interrupt: str | None = None,
    fired: Fired | None = None,
) -> tuple[str, Any]:
    """Edit, check-diff, run and evaluate like the proposer/runner/evaluation executors."""
    fired = fired or Fired()
    for i, att in enumerate(it.attempts):
        apply_ops(wt, att.ops)
        trace.attempts += 1
        trace.proposer_calls += 1
        if after_attempt is not None:
            after_attempt(i)
        if interrupt == "after_edit" and "after_edit" not in fired.done:
            fired.done.add("after_edit")
            raise KeyboardInterrupt
        trace.check_diff_names = get_diff_stat(cwd=wt, baseline=baseline_ref)
        trace.untracked_in_surface = g(
            "ls-files", "--others", "--exclude-standard", "--", SURF, cwd=wt
        ).splitlines()
        cfg = ExecutionConfig(
            policy_path=wt / "clo" / "policy.yaml",
            trace_dir=wt / "clo" / "traces",
            output_dir=output_dir,
            env={},
        )
        out = adapter.run(wt, manifest, cfg)
        trace.last_attempt_desc = desc_dir(wt)
        trace.last_attempt_subtree = surface_subtree(wt)
        if adapter.has_comparable_output(out):
            res = adapter.evaluate(out, wt, manifest)
            trace.evaluated_subtree = surface_subtree(wt)
            trace.evaluated_desc = desc_dir(wt)
            trace.evaluated_score = res.aggregate_metrics.get("score")
            trace.broad_extra = broad_extra_paths(wt)
            if interrupt == "after_eval" and "after_eval" not in fired.done:
                fired.done.add("after_eval")
                raise KeyboardInterrupt
            return "success", res
        if it.on_failure == "revise":
            return "revise", out
    return "exhaust", None


def terminal_for(kind: str, res: Any, it: Iter) -> Any:
    plan = ExperimentPlan(hypothesis=it.hypothesis)
    proposer = ProposerResult(rationale="scripted rationale")
    if kind == "success":
        return SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="scripted lesson", success_summary="s"),
            proposer_result=proposer,
            evaluation_result=res,
            plan=plan,
        )
    analysis = FailureAnalysis(
        diagnosis="scripted diagnosis",
        repair_target="revise" if kind == "revise" else "repair",
        revise_direction="try something else" if kind == "revise" else None,
        repair_direction=None if kind == "revise" else "try again",
    )
    if kind == "revise":
        return FailureEvalOutput(
            failure_analysis=analysis,
            proposer_result=proposer,
            runner_output=res,
            plan=plan,
        )
    return AbandonSignal(
        envelope=RepairBurnoutPayload(final_failure=analysis, repair_attempts=len(it.attempts)),
        plan=plan,
    )


# --------------------------------------------------------------------------
# Driver 1: the real loop (variant "current" or "p1")
# --------------------------------------------------------------------------


class Collector:
    def __init__(self) -> None:
        self.events: list[IterationCommitted] = []

    def on_iteration_committed(self, event: IterationCommitted) -> None:
        self.events.append(event)


@dataclass
class RealRun:
    repo: Path
    run_id: str
    branch: str
    traces: dict[str, IterTrace]
    events: list[IterationCommitted]
    interrupted: bool = False
    result: Any = None


P1_LOC_MARKER = "P1-PROTOTYPE"


@contextmanager
def p1_repair(holder: dict[str, str]) -> Iterator[None]:
    """Throw-away repair prototype (not a proposal). P1-PROTOTYPE begin.

    Capture the worktree's surface edits before teardown and replay them into the primary
    checkout just before the existing `commit_experiment` runs. Abandoned iterations do not
    replay, so failed edits stay unretained (`d-failed-edits` option "not retained").
    """
    real_ctx = run_loop_mod.worktree_context
    real_commit = run_loop_mod.commit_experiment

    @contextmanager
    def capturing(repo_path: Path, branch: str, name: str) -> Iterator[Path]:
        with real_ctx(repo_path, branch, name) as wt:
            try:
                yield wt
            finally:
                g("add", "-A", "--", SURF, cwd=wt)
                holder["patch"] = g("diff", "--cached", "--binary", "HEAD", cwd=wt) + "\n"

    def replaying(**kw: Any) -> str:
        patch_text = holder.pop("patch", "")
        if patch_text.strip():
            subprocess.run(
                ["git", "apply", "--index", "-"],
                cwd=kw["cwd"],
                input=patch_text,
                text=True,
                check=True,
            )
        return real_commit(**kw)

    with (
        patch.object(run_loop_mod, "worktree_context", capturing),
        patch.object(run_loop_mod, "commit_experiment", replaying),
    ):
        yield
    # P1-PROTOTYPE end


def p1_loc() -> int:
    lines = Path(__file__).read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if "P1-PROTOTYPE begin" in ln)
    end = next(i for i, ln in enumerate(lines) if "# P1-PROTOTYPE end" in ln)
    body = [ln for ln in lines[start:end] if ln.strip() and not ln.strip().startswith(('"""', "#"))]
    return len(body)


def run_real_loop(
    repo: Path,
    script: list[Iter],
    *,
    variant: str,
    run_id: str = "run-spike",
    interrupt: str | None = None,
    fired: Fired | None = None,
    traces: dict[str, IterTrace] | None = None,
    stray_user_file: bool = False,
) -> RealRun:
    traces = traces if traces is not None else {}
    fired = fired or Fired()
    collector = Collector()
    adapter = CLISubprocessAdapter()
    branch = f"clo/experiments/{run_id}"
    if stray_user_file:
        (repo / "NOTES.txt").write_text("user scratch, unrelated to the run\n")

    async def fake_run_iteration(inp: IterationInput) -> Any:
        idx = int(inp.experiment_id.split("-")[1]) - 1
        it = script[idx]
        wt = inp.worktree_path
        tr = traces.setdefault(inp.experiment_id, IterTrace(inp.experiment_id))
        tr.start_commit = g("rev-parse", "HEAD", cwd=wt)
        tr.start_desc = desc_dir(wt)
        tr.start_subtree = surface_subtree(wt)
        assert inp.output_dir is not None
        kind, res = run_attempts(
            wt,
            it,
            adapter=adapter,
            manifest=inp.manifest,
            output_dir=inp.output_dir,
            baseline_ref=inp.baseline_ref,
            trace=tr,
            interrupt=interrupt,
            fired=fired,
        )
        tr.terminal = kind
        return terminal_for(kind, res, it)

    holder: dict[str, str] = {}
    ctx_mgr: contextlib.AbstractContextManager[None] = (
        p1_repair(holder) if variant == "p1" else contextlib.nullcontext()
    )
    run = RealRun(repo, run_id, branch, traces, collector.events)
    ctx = PluginContext.load(repo)
    with patch.object(run_loop_mod, "run_iteration", fake_run_iteration), ctx_mgr:
        try:
            run.result = optimize(
                RunConfig(plugin_ctx=ctx, adapter=adapter, run_id=run_id),
                iteration_observers=[collector],
            )
        except KeyboardInterrupt:
            run.interrupted = True
    for ev in collector.events:
        traces[ev.record.experiment_id].observer_commit_ref = ev.commit_ref
    return run


# --------------------------------------------------------------------------
# Driver 2: simulator of the candidate commit shapes
# --------------------------------------------------------------------------


def _message_for_experiment(**kw: Any) -> str:
    with tempfile.TemporaryDirectory() as td:
        scratch = Path(td)
        init_repo(scratch)
        g("config", "commit.gpgsign", "false", cwd=scratch)
        (scratch / "f").write_text("x")
        add_and_commit("scratch", cwd=scratch)
        commit_experiment(cwd=scratch, **kw)
        return g("log", "-1", "--format=%B", cwd=scratch)


def _message_for_abandon(**kw: Any) -> str:
    with tempfile.TemporaryDirectory() as td:
        scratch = Path(td)
        init_repo(scratch)
        g("config", "commit.gpgsign", "false", cwd=scratch)
        (scratch / "f").write_text("x")
        add_and_commit("scratch", cwd=scratch)
        commit_abandoned(cwd=scratch, **kw)
        return g("log", "-1", "--format=%B", cwd=scratch)


@dataclass
class SimConfig:
    shape: str  # "patch+meta" or "single"
    next_tree: str = "evaluated"  # "evaluated", "best-linear" or "best-sibling"
    failed: str = "drop"  # "drop" or "keep-ref"
    resume: bool = False  # d-restart: resume from the pending patch ref
    output: str = "untracked"  # "untracked" or "side-ref"


class Sim:
    def __init__(self, repo: Path, cfg: SimConfig, run_id: str = "run-spike") -> None:
        self.repo, self.cfg, self.run_id = repo, cfg, run_id
        self.branch = f"clo/experiments/{run_id}"
        self.adapter = CLISubprocessAdapter()
        self.manifest = PluginContext.load_manifest_only(repo).manifest
        self.traces: dict[str, IterTrace] = {}
        self.fired = Fired()
        self.events: list[tuple[str, str]] = []  # (exp_id, commit_ref)
        self.best: tuple[str, float] | None = None  # (sha, score)
        self.baseline_score: float | None = None

    def tip(self) -> str:
        return g("rev-parse", self.branch, cwd=self.repo)

    def start(self) -> None:
        main = g("rev-parse", "main", cwd=self.repo)
        marker = g(
            "commit-tree",
            f"{main}^{{tree}}",
            "-p",
            main,
            "-m",
            f"clo: start run {self.run_id}",
            cwd=self.repo,
        )
        g("update-ref", f"refs/heads/{self.branch}", marker, cwd=self.repo)
        cfg = ExecutionConfig(
            policy_path=self.repo / "clo" / "policy.yaml",
            trace_dir=self.repo / "clo" / "traces",
            output_dir=self.repo / "clo" / "output" / self.run_id / "baseline",
            env={},
        )
        out = self.adapter.run(self.repo, self.manifest, cfg)
        self.baseline_score = self.adapter.evaluate(out, self.repo, self.manifest).aggregate_metrics[
            "score"
        ]

    def _msg(self, exp_id: str, record: ExperimentRecord, extra: dict[str, str]) -> str:
        msg = _message_for_experiment(
            run_id=self.run_id,
            experiment_id=exp_id,
            outcome=record.outcome,
            hypothesis=record.hypothesis,
            change_description=record.change_description,
            primary_metric="score",
            primary_before=record.primary_before,
            primary_after=record.primary_after,
            metrics_before=record.metrics_before,
            metrics_after=record.metrics_after,
            lesson=record.lesson,
            output_subpath=f"{self.run_id}/{exp_id}",
        )
        trailers = "".join(f"{k}: {v}\n" for k, v in extra.items())
        head, sep, rest = msg.partition("\n\nCLO-Run:")
        return f"{head}\n\n{trailers.rstrip()}{sep}{rest}" if extra else msg

    def _start_commit(self) -> tuple[str, str]:
        """Return (tree-source commit, git parent) for the next iteration."""
        tip = self.tip()
        if self.cfg.next_tree == "evaluated" or self.best is None:
            return tip, tip
        if self.cfg.next_tree == "best-linear":
            return self.best[0], tip
        return self.best[0], self.best[0]  # best-sibling

    def iterate(self, exp_id: str, it: Iter, interrupt: str | None = None) -> None:
        cfg = self.cfg
        tree_src, git_parent = self._start_commit()
        tr = self.traces.setdefault(exp_id, IterTrace(exp_id))
        tr.start_commit = tree_src
        tr.start_desc = desc_rev(self.repo, tree_src)
        tr.start_subtree = subtree_of(self.repo, tree_src) or ""
        wt = self.repo / ".clo-worktrees" / f"wt-{self.run_id}-{exp_id}"
        wt.parent.mkdir(exist_ok=True)
        g("worktree", "add", "--detach", str(wt), tree_src, cwd=self.repo)
        if git_parent != tree_src:
            g("reset", "--soft", git_parent, cwd=wt)
        pending = f"refs/clo/pending/{self.run_id}/{exp_id}"
        durable_patch = cfg.shape == "patch+meta" or cfg.resume

        def patch_commit(i: int) -> None:
            if not durable_patch:
                return
            g("add", "-A", "--", SURF, cwd=wt)
            hyp = it.hypothesis
            g(
                "commit",
                "--allow-empty",
                "-m",
                f"clo-patch: {exp_id} attempt {i + 1}\n\nCLO-Patch: {self.run_id}/{exp_id}\n"
                f"CLO-Measured-Parent: {tree_src}\nHypothesis-Of-Patch: {hyp}",
                cwd=wt,
            )
            tr.patch_shas.append(g("rev-parse", "HEAD", cwd=wt))
            g("update-ref", pending, "HEAD", cwd=wt)

        out_dir = self.repo / "clo" / "output" / self.run_id / exp_id
        try:
            kind, res = run_attempts(
                wt,
                it,
                adapter=self.adapter,
                manifest=self.manifest,
                output_dir=out_dir,
                baseline_ref=tree_src,
                trace=tr,
                after_attempt=patch_commit,
                interrupt=interrupt,
                fired=self.fired,
            )
        except KeyboardInterrupt:
            tr.terminal = "interrupted"
            raise
        tr.terminal = kind
        before = self._score_before(tree_src)
        if kind == "success":
            self._finish_success(exp_id, it, wt, tr, res, before, git_parent, tree_src)
        else:
            self._finish_failed(exp_id, it, wt, tr, kind, res, git_parent)
        g("worktree", "remove", "--force", str(wt), cwd=self.repo)
        g("update-ref", "-d", pending, cwd=self.repo, check=False)
        if cfg.output == "side-ref":
            self._store_output_ref(exp_id)

    def _score_before(self, tree_src: str) -> float | None:
        with tempfile.TemporaryDirectory() as td:
            scratch = Path(td)
            return score_of(self.repo, tree_src, scratch)

    def _finish_success(
        self,
        exp_id: str,
        it: Iter,
        wt: Path,
        tr: IterTrace,
        res: Any,
        before: float | None,
        git_parent: str,
        tree_src: str,
    ) -> None:
        after = res.aggregate_metrics["score"]
        rec = ExperimentRecord(
            run_id=self.run_id,
            experiment_id=exp_id,
            outcome="success",
            hypothesis=it.hypothesis,
            change_description="scripted rationale",
            lesson="scripted lesson",
            primary_metric="score",
            primary_before=before,
            primary_after=after,
            metrics_before={"score": before or 0.0},
            metrics_after=res.aggregate_metrics,
        )
        msg = self._msg(exp_id, rec, {"CLO-Measured-Parent": tree_src})
        if self.cfg.shape == "single":
            if self.cfg.resume:
                g("reset", "--soft", git_parent, cwd=wt)
            g("add", "-A", "--", SURF, cwd=wt)
            g("commit", "--allow-empty", "-m", msg, cwd=wt)
        else:
            g("commit", "--allow-empty", "-m", msg, cwd=wt)
        sha = g("rev-parse", "HEAD", cwd=wt)
        g("update-ref", f"refs/heads/{self.branch}", sha, cwd=self.repo)
        tr.final_sha = sha
        tr.observer_commit_ref = sha
        self.events.append((exp_id, sha))
        if self.best is None or after > self.best[1]:
            self.best = (sha, after)

    def _finish_failed(
        self, exp_id: str, it: Iter, wt: Path, tr: IterTrace, kind: str, res: Any, git_parent: str
    ) -> None:
        tip = self.tip()
        failed_ref: str | None = None
        if self.cfg.failed == "keep-ref":
            g("add", "-A", "--", SURF, cwd=wt)
            if self.cfg.shape == "single" and not self.cfg.resume:
                g("reset", "--soft", git_parent, cwd=wt)
                g("add", "-A", "--", SURF, cwd=wt)
            g(
                "commit",
                "--allow-empty",
                "-m",
                f"clo-failed: {exp_id}\n\nCLO-Failed: {self.run_id}/{exp_id}",
                cwd=wt,
            )
            failed_ref = f"refs/heads/clo/failed/{self.run_id}-{exp_id}"
            g("update-ref", failed_ref, "HEAD", cwd=wt)
            tr.failed_ref = failed_ref
        terminal = terminal_for(kind, res, it)
        if isinstance(terminal, AbandonSignal):
            msg = _message_for_abandon(
                run_id=self.run_id,
                experiment_id=exp_id,
                envelope=terminal.envelope,
                output_subpath=f"{self.run_id}/{exp_id}",
            )
        else:
            rec = ExperimentRecord(
                run_id=self.run_id,
                experiment_id=exp_id,
                outcome="revise",
                hypothesis=it.hypothesis,
                change_description="scripted rationale",
                primary_metric="score",
                primary_before=None,
                primary_after=None,
            )
            msg = self._msg(exp_id, rec, {})
        if failed_ref:
            msg += f"\nCLO-Failed-Ref: {failed_ref}"
        sha = g("commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", msg, cwd=self.repo)
        g("update-ref", f"refs/heads/{self.branch}", sha, cwd=self.repo)
        tr.final_sha = sha
        tr.observer_commit_ref = sha
        self.events.append((exp_id, sha))

    def _store_output_ref(self, exp_id: str) -> None:
        rel = f"clo/output/{self.run_id}/{exp_id}"
        if not (self.repo / rel).exists():
            return
        with tempfile.TemporaryDirectory() as td:
            env = {"GIT_INDEX_FILE": str(Path(td) / "index")}
            g("read-tree", "--empty", cwd=self.repo, env=env)
            g("add", "-f", "--", rel, cwd=self.repo, env=env)
            tree = g("write-tree", cwd=self.repo, env=env)
        sha = g("commit-tree", tree, "-m", f"clo-output: {exp_id}", cwd=self.repo)
        g("update-ref", f"refs/clo/output/{self.run_id}/{exp_id}", sha, cwd=self.repo)

    def recover(self, script: list[Iter]) -> dict[str, Any]:
        """Restart after an interruption: remove orphan worktrees, then discard or resume."""
        info: dict[str, Any] = {}
        wtdir = self.repo / ".clo-worktrees"
        if wtdir.exists():
            for d in wtdir.iterdir():
                g("worktree", "remove", "--force", str(d), cwd=self.repo, check=False)
        g("worktree", "prune", cwd=self.repo)
        pend = g("for-each-ref", "--format=%(refname) %(objectname)", "refs/clo/pending", cwd=self.repo)
        info["pending_refs"] = pend.splitlines()
        if not pend:
            return info
        ref, sha = pend.splitlines()[-1].split()
        exp_id = ref.rsplit("/", 1)[1]
        if not self.cfg.resume:
            g("update-ref", "-d", ref, cwd=self.repo)
            info["action"] = "discarded pending ref"
            return info
        info["action"] = "resumed from patch commit"
        it = script[int(exp_id.split("-")[1]) - 1]
        tr = self.traces.setdefault(exp_id, IterTrace(exp_id))
        tr.proposer_calls += 0  # resume reuses the patch; the proposer is not called again
        msg = g("log", "-1", "--format=%B", sha, cwd=self.repo)
        tree_src = re.search(r"CLO-Measured-Parent: (\w+)", msg)
        assert tree_src is not None
        tree_src_sha = tree_src.group(1)
        wt = self.repo / ".clo-worktrees" / f"wt-{self.run_id}-{exp_id}-resume"
        g("worktree", "add", "--detach", str(wt), sha, cwd=self.repo)
        out_dir = self.repo / "clo" / "output" / self.run_id / exp_id
        cfg = ExecutionConfig(
            policy_path=wt / "clo" / "policy.yaml",
            trace_dir=wt / "clo" / "traces",
            output_dir=out_dir,
            env={},
        )
        out = self.adapter.run(wt, self.manifest, cfg)
        res = self.adapter.evaluate(out, wt, self.manifest)
        tr.evaluated_subtree = surface_subtree(wt)
        tr.evaluated_desc = desc_dir(wt)
        tr.evaluated_score = res.aggregate_metrics["score"]
        tr.start_commit = tree_src_sha
        tr.start_desc = desc_rev(self.repo, tree_src_sha)
        tr.start_subtree = subtree_of(self.repo, tree_src_sha) or ""
        tr.terminal = "success"
        before = self._score_before(tree_src_sha)
        git_parent = g("rev-parse", f"{sha}^", cwd=self.repo)
        self._finish_success(exp_id, it, wt, tr, res, before, git_parent, tree_src_sha)
        g("worktree", "remove", "--force", str(wt), cwd=self.repo)
        g("update-ref", "-d", ref, cwd=self.repo)
        return info


def run_sim(
    repo: Path,
    script: list[Iter],
    cfg: SimConfig,
    *,
    run_id: str = "run-spike",
    interrupt_at: tuple[str, str] | None = None,
) -> Sim:
    sim = Sim(repo, cfg, run_id)
    sim.start()
    for idx, it in enumerate(script):
        exp_id = f"exp-{idx + 1:03d}"
        interrupt = interrupt_at[1] if interrupt_at and interrupt_at[0] == exp_id else None
        try:
            sim.iterate(exp_id, it, interrupt)
        except KeyboardInterrupt:
            return sim
    return sim


# --------------------------------------------------------------------------
# Analysis: the same rows for every driver
# --------------------------------------------------------------------------


def _names(text: str) -> list[str]:
    out = []
    for ln in text.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 2:
            out.append(f"{parts[0]}:{parts[-1]}")
    return out


def clo_cli(args: list[str], cwd: Path) -> tuple[int, str]:
    r = CliRunner().invoke(clo_app, args)
    return r.exit_code, r.output


def fresh_clone(repo: Path, branch: str, work: Path) -> Path:
    clone = work / "clone"
    g("clone", "-q", f"file://{repo}", str(clone), cwd=work)
    g("config", "commit.gpgsign", "false", cwd=clone)
    has_remote = g("branch", "-r", "--list", f"origin/{branch}", cwd=clone)
    if has_remote:
        g("branch", branch, f"origin/{branch}", cwd=clone)
    return clone


@dataclass
class Row:
    exp_id: str
    outcome: str
    measured_parent: str
    evaluated_tree: str
    exp_sha: str
    exp_tree: str
    history_diff: list[str]
    diff_vs_measured: list[str]
    next_start: str
    observer_ok: str
    reeval_after: str
    reeval_before: str


def analyze(
    repo: Path,
    branch: str,
    traces: dict[str, IterTrace],
    work: Path,
    *,
    expected_best_subtree: str | None = None,
) -> tuple[list[Row], dict[str, Any]]:
    records = get_experiment_log(branch, cwd=repo)
    ctx = PluginContext.load(repo)
    assert ctx.policy is not None
    best = derive_best_experiment(records, ctx.policy)
    clone = fresh_clone(repo, branch, work)
    scratch = work / "scratch"
    scratch.mkdir()
    rows: list[Row] = []
    ids = [r.experiment_id for r in records]
    for i, rec in enumerate(records):
        tr = traces.get(rec.experiment_id)
        sha = rec.commit_sha
        ev_sub = tr.evaluated_subtree if tr else None
        exp_sub = subtree_of(repo, sha)
        nxt = traces.get(ids[i + 1]) if i + 1 < len(ids) else None
        show = g("show", "--format=", "--name-status", sha, cwd=repo)
        diff_meas = (
            g("diff", "--name-status", tr.start_commit, sha, "--", SURF, cwd=repo)
            if tr and tr.start_commit
            else ""
        )
        obs_ref = tr.observer_commit_ref if tr else None
        obs_sub = subtree_of(repo, obs_ref) if obs_ref else None
        after_sc = score_of(clone, sha, scratch) if rec.outcome != "abandoned" else None
        before_sc = (
            score_of(clone, tr.start_commit, scratch) if tr and tr.start_commit else None
        )
        rows.append(
            Row(
                exp_id=rec.experiment_id,
                outcome=rec.outcome,
                measured_parent=(f"{short(tr.start_commit)} [{tr.start_desc}]" if tr else "?"),
                evaluated_tree=(
                    f"{short(ev_sub)} [{tr.evaluated_desc}] score={tr.evaluated_score}"
                    if tr and ev_sub
                    else "none"
                ),
                exp_sha=short(sha),
                exp_tree=f"{short(exp_sub)} [{desc_rev(repo, sha)}]",
                history_diff=_names(show),
                diff_vs_measured=_names(diff_meas),
                next_start=(f"{short(nxt.start_commit)} [{nxt.start_desc}]" if nxt else "-"),
                observer_ok=(
                    "n/a"
                    if not ev_sub
                    else ("yes" if obs_sub == ev_sub else f"NO [{desc_rev(repo, obs_ref or sha)}]")
                ),
                reeval_after=(
                    "n/a"
                    if rec.outcome == "abandoned" or rec.primary_after is None
                    else (
                        f"ok ({after_sc})"
                        if after_sc == rec.primary_after
                        else f"MISMATCH recorded={rec.primary_after} recomputed={after_sc}"
                    )
                ),
                reeval_before=(
                    "n/a"
                    if rec.primary_before is None
                    else (
                        f"ok ({before_sc})"
                        if before_sc == rec.primary_before
                        else f"MISMATCH recorded={rec.primary_before} recomputed={before_sc}"
                    )
                ),
            )
        )
    summary: dict[str, Any] = {"best": best.experiment_id if best else None}
    rc, out = clo_cli(["apply", "--plugin-dir", str(clone), "--output", "json"], clone)
    summary["apply_exit"] = rc
    summary["apply_out"] = out.strip().splitlines()[-1] if out.strip() else ""
    if best is not None and rc == 0:
        summary["apply_tree"] = desc_dir(clone)
        tr_best = traces.get(best.experiment_id)
        exp_desc = tr_best.evaluated_desc if tr_best else None
        summary["best_evaluated"] = exp_desc
        summary["apply_matches_evaluated"] = summary["apply_tree"] == exp_desc
    rc2, out2 = clo_cli(["show", "exp-001", "--plugin-dir", str(repo), "--output", "json"], repo)
    summary["show_exp001_diff_paths"] = (
        sorted(set(re.findall(r"^diff --git a/(\S+)", json.loads(out2).get("diff", ""), re.M)))
        if rc2 == 0
        else None
    )
    return rows, summary


def render_rows(title: str, rows: list[Row], summary: dict[str, Any]) -> str:
    lines = [f"#### {title}", ""]
    for r in rows:
        lines += [
            f"- **{r.exp_id}** ({r.outcome})",
            f"  - measured parent: `{r.measured_parent}`",
            f"  - evaluated tree: `{r.evaluated_tree}`",
            f"  - experiment sha `{r.exp_sha}`, its surface tree `{r.exp_tree}`",
            f"  - history diff (`clo show` / `git show`): {r.history_diff or 'EMPTY'}",
            f"  - diff measured parent -> experiment: {r.diff_vs_measured or 'EMPTY'}",
            f"  - next iteration started from: `{r.next_start}`",
            f"  - observer `commit_ref` tree equals evaluated tree: {r.observer_ok}",
            f"  - re-evaluating the experiment commit: {r.reeval_after}",
            f"  - re-evaluating the measured parent: {r.reeval_before}",
        ]
    lines.append(
        f"- `clo apply` in a fresh clone (best = {summary.get('best')}): exit"
        f" {summary.get('apply_exit')}, restored `{summary.get('apply_tree')}`;"
        f" evaluated tree of best `{summary.get('best_evaluated')}`;"
        f" matches: {summary.get('apply_matches_evaluated')}"
    )
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Report sections
# --------------------------------------------------------------------------


def section_cases(out: list[str]) -> None:
    out.append("## Cases under each driver\n")
    drivers: list[tuple[str, Callable[[Path, list[Iter], Path], tuple[Any, dict[str, IterTrace], str]]]] = []

    def real(variant: str) -> Callable[[Path, list[Iter], Path], tuple[Any, dict[str, IterTrace], str]]:
        def f(repo: Path, script: list[Iter], _w: Path) -> tuple[Any, dict[str, IterTrace], str]:
            r = run_real_loop(repo, script, variant=variant)
            return r, r.traces, r.branch

        return f

    def sim(cfg: SimConfig) -> Callable[[Path, list[Iter], Path], tuple[Any, dict[str, IterTrace], str]]:
        def f(repo: Path, script: list[Iter], _w: Path) -> tuple[Any, dict[str, IterTrace], str]:
            s = run_sim(repo, script, cfg)
            return s, s.traces, s.branch

        return f

    drivers = [
        ("S0 current behavior (unmodified loop on main)", real("current")),
        ("P1 current loop + replay prototype", real("p1")),
        ("S1 patch commit + metadata commit (inherit evaluated)", sim(SimConfig("patch+meta"))),
        ("S2 single commit of evaluated tree (inherit evaluated)", sim(SimConfig("single"))),
    ]
    for case, script in CASES.items():
        out.append(f"### Case: {case}\n")
        for title, drv in drivers:
            with tempfile.TemporaryDirectory() as td:
                work = Path(td)
                repo = make_repo(work, n_committed(script))
                _res, traces, branch = drv(repo, script, work)
                rows, summary = analyze(repo, branch, traces, work)
                out.append(render_rows(title, rows, summary))


def section_lineage(out: list[str]) -> None:
    out.append("## d-next-tree: lineage improvement -> regression -> orthogonal edit\n")
    out.append(
        "Baseline `steps=20 extra=Y` scores 0.55. exp-001 sets steps 7 (0.875). exp-002 sets"
        " steps 30 (0.300 from the inherited tree). exp-003 only adds `lora.yaml`.\n"
    )
    variants: list[tuple[str, Callable[[Path], tuple[dict[str, IterTrace], str]]]] = []

    def real(variant: str) -> Callable[[Path], tuple[dict[str, IterTrace], str]]:
        def f(repo: Path) -> tuple[dict[str, IterTrace], str]:
            r = run_real_loop(repo, LINEAGE, variant=variant)
            return r.traces, r.branch

        return f

    def sim(cfg: SimConfig) -> Callable[[Path], tuple[dict[str, IterTrace], str]]:
        def f(repo: Path) -> tuple[dict[str, IterTrace], str]:
            s = run_sim(repo, LINEAGE, cfg)
            return s.traces, s.branch

        return f

    variants = [
        ("S0 current", real("current")),
        ("P1 replay prototype (inherits evaluated)", real("p1")),
        ("S1 patch+meta, next tree = evaluated", sim(SimConfig("patch+meta", "evaluated"))),
        ("S1 patch+meta, next tree = best, linear history", sim(SimConfig("patch+meta", "best-linear"))),
        ("S1 patch+meta, next tree = best, sibling parent", sim(SimConfig("patch+meta", "best-sibling"))),
        ("S2 single, next tree = evaluated", sim(SimConfig("single", "evaluated"))),
        ("S2 single, next tree = best, linear history", sim(SimConfig("single", "best-linear"))),
        ("S2 single, next tree = best, sibling parent", sim(SimConfig("single", "best-sibling"))),
    ]
    for title, drv in variants:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            repo = make_repo(work, len(LINEAGE))
            traces, branch = drv(repo)
            rows, summary = analyze(repo, branch, traces, work)
            logged = [r.experiment_id for r in get_experiment_log(branch, cwd=repo)]
            out.append(render_rows(title, rows, summary))
            out.append(f"- experiments visible through `get_experiment_log(branch)`: {logged}\n")
            allc = g("rev-list", "--count", "--all", cwd=repo)
            onb = g("rev-list", "--count", branch, cwd=repo)
            out.append(f"- commits on branch: {onb}; commits reachable from any ref: {allc}\n")


def section_paths(out: list[str]) -> None:
    out.append("## Paths touched (current loop)\n")
    script = CASES["added_file"]
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        repo = make_repo(work, 2)
        run = run_real_loop(repo, script, variant="current", stray_user_file=True)
        tr = run.traces["exp-001"]
        out.append("Added-file case, unmodified loop, an unrelated untracked `NOTES.txt` in the primary checkout.\n")
        out.append(f"- `get_diff_stat` (what the Check stage sees) after the edit: {tr.check_diff_names}")
        out.append(f"- untracked paths inside the surface at that moment: {tr.untracked_in_surface}")
        out.append(f"- paths a broad `git add -A` in the worktree would add: {tr.broad_extra}")
        for rec in get_experiment_log(run.branch, cwd=repo):
            names = g("show", "--format=", "--name-only", rec.commit_sha, cwd=repo).splitlines()
            out.append(f"- files in commit {rec.experiment_id} ({short(rec.commit_sha)}): {names}")
        start = g("log", "--format=%h %s", "--reverse", run.branch, cwd=repo).splitlines()
        out.append(f"- branch log: {start}\n")
    out.append("Check-stage diff for the added-file case under each simulated shape:\n")
    for cfg in (SimConfig("patch+meta"), SimConfig("single"), SimConfig("single", resume=True)):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            repo = make_repo(work, 2)
            sim = run_sim(repo, CASES["added_file"], cfg)
            t1 = sim.traces["exp-001"]
            out.append(
                f"- {cfg.shape}{' + pending patch commit' if cfg.resume else ''}:"
                f" `get_diff_stat` = {t1.check_diff_names}; untracked in surface = {t1.untracked_in_surface}"
            )
    out.append("")
    out.append("Current loop, deletion case: `clo apply` in a clone of the repository.\n")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        repo = make_repo(work, 2)
        run = run_real_loop(repo, CASES["deletion"], variant="p1")
        rows, summary = analyze(repo, run.branch, run.traces, work)
        out.append(
            f"- P1 prototype (trees are recorded): applied tree `{summary.get('apply_tree')}`,"
            f" evaluated tree of best `{summary.get('best_evaluated')}`\n"
        )


def section_restart(out: list[str]) -> None:
    out.append("## d-restart\n")
    out.append("### Unmodified loop, interrupted after evaluation (before commit), then re-run\n")
    for point in ("after_edit", "after_eval"):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            repo = make_repo(work, 1)
            fired = Fired()
            traces: dict[str, IterTrace] = {}
            run = run_real_loop(
                repo, CASES["improvement"][:1], variant="current",
                interrupt=point, fired=fired, traces=traces,
            )
            wts = sorted(p.name for p in (repo / ".clo-worktrees").glob("*")) if (repo / ".clo-worktrees").exists() else []
            out.append(f"Interrupt point `{point}`: KeyboardInterrupt escaped `optimize`: {run.interrupted}")
            out.append(f"- checked-out branch after interrupt: `{g('branch', '--show-current', cwd=repo)}`")
            out.append(f"- orphan worktrees left: {wts}")
            out.append(f"- untracked paths in primary: {g('status', '--porcelain', '-uall', cwd=repo).splitlines()}")
            out.append(f"- branch log: {g('log', '--format=%s', run.branch, cwd=repo).splitlines()}")
            run2 = run_real_loop(
                repo, CASES["improvement"][:1], variant="current", fired=fired, traces=traces
            )
            out.append(
                f"- after re-running `optimize` with the same run id: checked-out branch"
                f" `{g('branch', '--show-current', cwd=repo)}`, status {run2.result.status},"
                f" experiments {[r.experiment_id for r in run2.result.experiments]}"
            )
            out.append(
                f"- files in exp-001 commit after restart: "
                f"{g('show', '--format=', '--name-only', run2.result.experiments[0].commit_sha, cwd=repo).splitlines()}\n"
            )
    out.append("### Simulated shapes, interrupted after the patch commit, then recovered\n")
    for shape in ("patch+meta", "single"):
        for resume in (False, True):
            with tempfile.TemporaryDirectory() as td:
                work = Path(td)
                script = CASES["improvement"][:1]
                repo = make_repo(work, 1)
                cfg = SimConfig(shape, resume=resume)
                sim = run_sim(repo, script, cfg, interrupt_at=("exp-001", "after_eval"))
                pend = g("for-each-ref", "refs/clo/pending", "--format=%(refname)", cwd=repo).splitlines()
                before_log = g("log", "--format=%s", sim.branch, cwd=repo).splitlines()
                info = sim.recover(script)
                if not resume:
                    sim.iterate("exp-001", script[0])
                rows, summary = analyze(repo, sim.branch, sim.traces, work)
                label = f"{shape}, {'resume from patch commit' if resume else 'discard and redo'}"
                out.append(f"#### {label}")
                out.append(f"- after interrupt: pending refs {pend}; branch log {before_log}")
                out.append(f"- recovery: {info.get('action')}; proposer calls for exp-001: {sim.traces['exp-001'].proposer_calls}")
                out.append(render_rows(label + " (final state)", rows, summary))


def section_failed(out: list[str]) -> None:
    out.append("## d-failed-edits\n")
    script = CASES["exhausted_repair"]
    for shape in ("patch+meta", "single"):
        for failed in ("drop", "keep-ref"):
            with tempfile.TemporaryDirectory() as td:
                work = Path(td)
                repo = make_repo(work, n_committed(script))
                cfg = SimConfig(shape, failed=failed)
                sim = run_sim(repo, script, cfg)
                rows, summary = analyze(repo, sim.branch, sim.traces, work)
                tr = sim.traces["exp-001"]
                out.append(f"### {shape}, failed edits: {failed}\n")
                out.append(f"- exhausted attempts left tree `{tr.last_attempt_desc}`; patch commits {[short(s) for s in tr.patch_shas]}; failed ref {tr.failed_ref}")
                g("gc", "-q", "--prune=now", cwd=repo)
                for s in tr.patch_shas:
                    ok = subprocess.run(["git", "cat-file", "-e", s], cwd=repo, check=False).returncode == 0
                    out.append(f"- after `git gc --prune=now`, patch commit {short(s)} still in the object store: {ok}")
                clone = work / "clone"
                refs = g("for-each-ref", "--format=%(refname)", cwd=clone).splitlines()
                out.append(f"- refs in a fresh clone: {refs}")
                out.append(f"- branches under `clo/` in the origin repo: {g('branch', '--list', 'clo/*', cwd=repo).split()}")
                out.append(render_rows("rows", rows, summary))
    out.append("### Ref naming\n")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        repo = make_repo(work, 1)
        g("update-ref", "refs/heads/clo/experiments/run-x", "HEAD", cwd=repo)
        r = subprocess.run(
            ["git", "update-ref", "refs/heads/clo/experiments/run-x/failed/exp-001", "HEAD"],
            cwd=repo, capture_output=True, text=True, check=False,
        )
        out.append(f"- creating `clo/experiments/run-x/failed/exp-001` while `clo/experiments/run-x` exists: exit {r.returncode}, {r.stderr.strip()!r}")
        g("update-ref", "refs/heads/clo/experiments/run-x-failed", "HEAD", cwd=repo)
        from clo.core.plugin_context import find_latest_experiment_branch

        out.append(f"- `find_latest_experiment_branch` with a sibling `clo/experiments/run-x-failed` present: `{find_latest_experiment_branch(repo)}`")
        g("update-ref", "refs/heads/clo/failed/run-x-exp-001", "HEAD", cwd=repo)
        out.append("- a `clo/failed/...` branch is outside the `clo/experiments/*` glob, so `find_experiment_branches` ignores it")
        g("update-ref", "refs/clo/failed/run-x-exp-001", "HEAD", cwd=repo)
        c2 = work / "clone2"
        g("clone", "-q", f"file://{repo}", str(c2), cwd=work)
        got = g("for-each-ref", "--format=%(refname)", cwd=c2).splitlines()
        out.append(f"- refs after `git clone` of a repo holding `refs/clo/failed/run-x-exp-001` and `refs/heads/clo/failed/run-x-exp-001`: {[r for r in got if 'failed' in r]} (the `refs/clo/*` ref is not cloned)\n")


def dir_kb(p: Path) -> int:
    return int(subprocess.run(["du", "-sk", str(p)], capture_output=True, text=True, check=True).stdout.split()[0])


def section_output(out: list[str]) -> None:
    out.append("## Where bulky run output could live (1 MB per iteration, 5 iterations)\n")
    script = [one(steps(20 - i)) for i in range(1, 6)]
    os.environ["CLO_SPIKE_OUTPUT_KB"] = "1024"
    try:
        for title, kind in (
            ("current loop (output under clo/output, committed by `git add -A`)", "real"),
            ("simulated, output stays untracked", "untracked"),
            ("simulated, output stored on refs/clo/output/<run>/<exp>", "side-ref"),
        ):
            with tempfile.TemporaryDirectory() as td:
                work = Path(td)
                repo = make_repo(work, 5)
                if kind == "real":
                    run = run_real_loop(repo, script, variant="current")
                    branch = run.branch
                else:
                    sim = run_sim(repo, script, SimConfig("single", output=kind))
                    branch = sim.branch
                clone = fresh_clone(repo, branch, work)
                in_tree = g("ls-tree", "-r", "--name-only", branch, cwd=repo)
                n_out = sum(1 for ln in in_tree.splitlines() if ln.startswith("clo/output/"))
                out.append(f"- {title}: output files in the branch tip tree: {n_out}; origin .git {dir_kb(repo / '.git')} KB; fresh clone .git {dir_kb(clone / '.git')} KB")
                if kind == "real":
                    before = {p.name for p in clone.glob("*")}
                    rc, _ = clo_cli(["apply", "--plugin-dir", str(clone)], clone)
                    out.append(f"  `clo apply` exit {rc}; output files restored into the working tree: {len(list((clone / 'clo' / 'output').rglob('result.bin'))) if (clone / 'clo' / 'output').exists() else 0} (top level before: {sorted(before)})")
    finally:
        os.environ.pop("CLO_SPIKE_OUTPUT_KB", None)
    out.append("")


def section_clone_apply(out: list[str]) -> None:
    out.append("## Fresh checkout and `clo apply`\n")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        repo = make_repo(work, 1)
        s = run_sim(repo, CASES["improvement"][:1], SimConfig("single"))
        clone = work / "clone"
        g("clone", "-q", f"file://{repo}", str(clone), cwd=work)
        rc, o = clo_cli(["apply", "--plugin-dir", str(clone)], clone)
        out.append(f"- `git clone` then `clo apply` before any local branch exists: exit {rc}, output `{o.strip()}`")
        out.append(f"- local branches in the clone: {g('branch', cwd=clone).split()}; remote branches: {g('branch', '-r', cwd=clone).split()}\n")
        out.append(f"- (`{s.branch}` exists in the origin; the clone only has it as a remote-tracking ref)\n")


def section_best(out: list[str]) -> None:
    out.append("## Best experiment, baseline and zero score\n")
    from clo.skills.history_explorer import search_experiments

    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        repo = make_repo(work, 1)
        run = run_real_loop(repo, [one(steps(30))], variant="p1")
        rows, summary = analyze(repo, run.branch, run.traces, work)
        out.append(
            "One comparable regression (0.300 against a 0.550 baseline), repair prototype, then"
            f" `clo apply`: best = {summary.get('best')}, restored `{summary.get('apply_tree')}`."
            " The baseline is not an experiment record, so `derive_best_experiment` selects the"
            " regression and `clo apply` installs it.\n"
        )
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        script = [one(steps(40)), one(steps(30))]
        repo = make_repo(work, 2)
        run = run_real_loop(repo, script, variant="current")
        recs = get_experiment_log(run.branch, cwd=repo)
        out.append("Zero score then a regression, unmodified loop (baseline 0.55):")
        for r in recs:
            out.append(f"- {r.experiment_id}: primary_before={r.primary_before} primary_after={r.primary_after}")
        out.append(
            "- `search_experiments` renders: "
            + repr(search_experiments(run.branch, str(repo)))
        )
        out.append(
            "- exp-002 `primary_before` is 0.55 although the best at that point scored 0.0: the"
            " loop computes `(best.metrics_after.get(m) if best else None) or baseline`, so a"
            " best of exactly 0.0 is falsy and falls back to the baseline.\n"
        )


def section_loc(out: list[str]) -> None:
    out.append("## Size of the repair prototype\n")
    out.append(f"- `p1_repair` in this harness: {p1_loc()} non-comment, non-blank lines (capture + replay, no tests, no docs).\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "section",
        nargs="*",
        choices=["cases", "lineage", "paths", "restart", "failed", "output", "clone", "best", "loc", []],
        help="sections to run (default: all)",
    )
    args = ap.parse_args()
    wanted = set(args.section) or {"cases", "lineage", "paths", "restart", "failed", "output", "clone", "best", "loc"}
    out: list[str] = ["# Spike trace output (generated by spike_harness.py)\n"]
    fns: dict[str, Callable[[list[str]], None]] = {
        "cases": section_cases,
        "lineage": section_lineage,
        "paths": section_paths,
        "restart": section_restart,
        "failed": section_failed,
        "output": section_output,
        "clone": section_clone_apply,
        "best": section_best,
        "loc": section_loc,
    }
    for name, fn in fns.items():
        if name in wanted:
            fn(out)
    sys.stdout.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
