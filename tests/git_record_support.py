"""Shared scenario driver for the Git-recorded experiment tests.

The plugin is a seeded repository whose evaluator scores the surface files, so every expected
score in the tests is derived by hand from the evaluator formula below, not from the code under
test. Optimization runs go through ``clo.core.run_loop.optimize`` with the real workflow, the real
``CLISubprocessAdapter`` and a mocked ``clo.role_runner.get_openai_client`` (the shared seam).

Score formula (``clo/evaluator.py``): ``1 - steps / 40`` (0.0 when ``steps >= 40``), plus 0.05
when ``surfaces/extra.yaml`` exists and 0.1 when ``surfaces/lora.yaml`` exists. Baseline is
20 steps with ``extra.yaml``: 0.55. Seven steps with ``extra.yaml``: 0.875.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock, patch

from pydantic import BaseModel

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.core.git_ops import add_and_commit, init_repo
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, RunResult, optimize
from clo.models.agents import ExperimentPlan, FailureAnalysis, ProposerResult, SuccessAnalysis
from clo.models.evaluation import ExecutionConfig

SURFACE_DIR = "surfaces"
BASELINE_SCORE = 0.55
SEVEN_STEPS_SCORE = 0.875
SEVEN_STEPS_WITH_LORA_SCORE = 0.975
FIFTEEN_STEPS_SCORE = 0.625

RUNNER = '''\
import argparse, os, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
root = Path(args.plugin_dir)
sampler = (root / "surfaces" / "sampler.yaml").read_text()
steps = None
for line in sampler.splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
Path(args.trace_dir).mkdir(parents=True, exist_ok=True)
(Path(args.trace_dir) / "trace.json").write_text('{"steps": %s}' % steps)
if args.output_dir:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.bin").write_bytes(os.urandom(64 * 1024))
if "autolora" in sampler:
    (root / "surfaces" / "lora.yaml").write_text("rank: 8\\n")
if steps is None or steps <= 0:
    print("sampler steps must be positive", file=sys.stderr)
    sys.exit(1)
print("ok")
'''

EVALUATOR_TEMPLATE = '''\
import argparse, json
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
with open({counter!r}, "a") as fh:
    fh.write(args.plugin_dir + "\\n")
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
print(json.dumps({{"aggregate_metrics": {{"score": score}}}}))
'''

MANIFEST = {
    "id": "record-plugin",
    "name": "Record Plugin",
    "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
    "evaluation": {"evaluator": "clo/evaluator.py"},
    "surface": [{"id": "surfaces", "kind": "yaml_config", "path": SURFACE_DIR, "directory": True}],
}


def git(*args: str, cwd: Path) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {done.stderr.strip()}")
    return done.stdout.rstrip("\n")


def policy_yaml(max_iterations: int, max_abandoned: int | None = None) -> str:
    abandoned = f"  max_abandoned_iterations: {max_abandoned}\n" if max_abandoned else ""
    return (
        "objective:\n  primary_metric: score\n  direction: maximize\n"
        f"stop_conditions:\n  max_iterations: {max_iterations}\n{abandoned}"
    )


@dataclass
class Plugin:
    repo: Path
    evaluator_calls: Path

    def baseline_evaluations(self) -> int:
        """Evaluator runs outside an experiment worktree: the baseline measurement, wherever the
        run puts it."""
        return sum(1 for d in self.evaluated_dirs() if "-exp-" not in d.name)

    def evaluations_in_primary_checkout(self) -> int:
        """Evaluator runs against the engineer's own checkout."""
        return sum(1 for d in self.evaluated_dirs() if d.resolve() == self.repo.resolve())

    def evaluated_dirs(self) -> list[Path]:
        """Every ``--plugin-dir`` the evaluator was run against, in order."""
        if not self.evaluator_calls.exists():
            return []
        return [Path(line) for line in self.evaluator_calls.read_text().splitlines()]


def seed_plugin(
    tmp_path: Path, max_iterations: int = 2, max_abandoned: int | None = None
) -> Plugin:
    repo = tmp_path / "plugin-repo"
    repo.mkdir(parents=True)
    init_repo(repo)
    git("config", "commit.gpgsign", "false", cwd=repo)
    git("symbolic-ref", "HEAD", "refs/heads/main", cwd=repo)
    (repo / SURFACE_DIR).mkdir()
    (repo / SURFACE_DIR / "sampler.yaml").write_text("steps: 20\n")
    (repo / SURFACE_DIR / "extra.yaml").write_text("lora: none\n")
    (repo / "plugin").mkdir()
    (repo / "plugin" / "run.py").write_text("print('plugin')\n")
    (repo / "clo").mkdir()
    (repo / "clo" / "manifest.json").write_text(json.dumps(MANIFEST, indent=2))
    (repo / "clo" / "policy.yaml").write_text(policy_yaml(max_iterations, max_abandoned))
    (repo / "clo" / "runner.py").write_text(RUNNER)
    counter = tmp_path / "evaluator-calls.log"
    (repo / "clo" / "evaluator.py").write_text(EVALUATOR_TEMPLATE.format(counter=str(counter)))
    add_and_commit("seed plugin", cwd=repo)
    return Plugin(repo=repo, evaluator_calls=counter)


Edit = Callable[[Path], None]


def steps(n: int) -> Edit:
    def edit(wt: Path) -> None:
        sampler = wt / SURFACE_DIR / "sampler.yaml"
        tail = [ln for ln in sampler.read_text().splitlines() if not ln.startswith("steps:")]
        sampler.write_text("\n".join([f"steps: {n}", *tail]) + "\n")

    return edit


def write(rel: str, text: str) -> Edit:
    def edit(wt: Path) -> None:
        (wt / rel).write_text(text)

    return edit


def delete(rel: str) -> Edit:
    def edit(wt: Path) -> None:
        (wt / rel).unlink()

    return edit


def interrupt(_wt: Path) -> None:
    """Stand in for the engineer pressing Ctrl-C while a Role or the evaluation is running."""
    raise KeyboardInterrupt


def both(*edits: Edit) -> Edit:
    def edit(wt: Path) -> None:
        for each in edits:
            each(wt)

    return edit


Script = dict[str, list[Edit]]
"""Edits per experiment id. The proposer applies the i-th edit on its i-th call within that
experiment and repeats the last edit when the Check stage sends it back for more attempts."""


def _client(
    response_value: BaseModel,
    on_call: Callable[[], None] | None = None,
    raw_text: str | None = None,
) -> MagicMock:
    """A mocked chat client. With ``raw_text`` the Role answers unparseable text, which burns its
    schema retry budget and abandons the iteration with that text as the raw output."""

    async def run(*_a: object, **_k: object) -> MagicMock:
        if on_call is not None:
            on_call()
        response = MagicMock()
        if raw_text is None:
            response.value = response_value
        else:
            response.value = None
            response.text = raw_text
        return response

    agent = MagicMock()
    agent.run = run
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


@contextmanager
def scripted_roles(
    plugin: Plugin,
    script: Script,
    *,
    after_evaluation: Edit | None = None,
    malformed: dict[str, str] | None = None,
    failure_analysis: FailureAnalysis | None = None,
) -> Iterator[None]:
    """Answer every Role from a script at the shared ``get_openai_client`` seam.

    Use it around any entry point that runs the real loop: :func:`run_optimization` or the
    ``clo optimize`` command.

    ``malformed`` maps a Role name (for example ``"success-evaluator"``) to unparseable text that
    Role answers instead of its canned value. ``after_evaluation`` and the proposer edits may
    raise (for example :func:`interrupt`) to stop the run at that point.
    """
    repo = plugin.repo
    calls: dict[str, int] = {}

    def active_worktree() -> Path:
        (worktree,) = [p for p in (repo / ".clo-worktrees").iterdir() if p.is_dir()]
        return worktree

    def proposer_edit() -> None:
        worktree = active_worktree()
        exp_id = worktree.name.rsplit("-exp-", 1)[1]
        key = f"exp-{exp_id}"
        edits = script[key]
        index = calls.get(key, 0)
        calls[key] = index + 1
        edits[min(index, len(edits) - 1)](worktree)

    def success_hook() -> None:
        if after_evaluation is not None:
            after_evaluation(active_worktree())

    raw = malformed or {}
    clients = {
        "experiment-planner": _client(
            ExperimentPlan(hypothesis="scripted hypothesis", target_surfaces=["surfaces"]),
            raw_text=raw.get("experiment-planner"),
        ),
        "patch-proposer": _client(
            ProposerResult(rationale="scripted rationale"),
            proposer_edit,
            raw_text=raw.get("patch-proposer"),
        ),
        "success-evaluator": _client(
            SuccessAnalysis(lesson="scripted lesson", success_summary="s"),
            success_hook,
            raw_text=raw.get("success-evaluator"),
        ),
        "failure-evaluator": _client(
            failure_analysis
            or FailureAnalysis(
                diagnosis="scripted diagnosis",
                repair_target="revise",
                revise_direction="try something else",
            ),
            raw_text=raw.get("failure-evaluator"),
        ),
    }

    def get_client(_deployment: str, _endpoint: object = None) -> MagicMock:
        client = MagicMock()

        def as_agent(**kwargs: str) -> MagicMock:
            agent: MagicMock = clients[kwargs["name"]].as_agent(**kwargs)
            return agent

        client.as_agent = as_agent
        return client

    with patch("clo.role_runner.get_openai_client", side_effect=get_client):
        yield


def run_optimization(
    plugin: Plugin,
    run_id: str,
    script: Script,
    *,
    after_evaluation: Edit | None = None,
    malformed: dict[str, str] | None = None,
    failure_analysis: FailureAnalysis | None = None,
) -> RunResult:
    """Run the real loop with scripted proposer edits and canned Role answers (see
    :func:`scripted_roles` for the arguments)."""
    ctx = PluginContext.load(plugin.repo)
    config = RunConfig(plugin_ctx=ctx, adapter=CLISubprocessAdapter(), run_id=run_id)
    with scripted_roles(
        plugin,
        script,
        after_evaluation=after_evaluation,
        malformed=malformed,
        failure_analysis=failure_analysis,
    ):
        return optimize(config)


def rescore_from_fresh_clone(plugin: Plugin, sha: str, scratch: Path) -> float | None:
    """Clone the repository, check out ``sha`` and score it with the plugin's own scripts."""
    scratch.mkdir(parents=True, exist_ok=True)
    clone = scratch / "fresh-clone"
    git("clone", "--quiet", str(plugin.repo), str(clone), cwd=scratch)
    git("checkout", "--quiet", sha, cwd=clone)
    adapter = CLISubprocessAdapter()
    manifest = PluginContext.load(clone).manifest
    config = ExecutionConfig(
        policy_path=clone / "clo" / "policy.yaml",
        trace_dir=scratch / "rescore-traces",
        output_dir=scratch / "rescore-output",
        env={},
    )
    result = adapter.evaluate(adapter.run(clone, manifest, config), clone, manifest)
    return result.aggregate_metrics.get("score")


def branch_commits(plugin: Plugin, branch: str) -> list[str]:
    return git("rev-list", "--reverse", branch, cwd=plugin.repo).splitlines()


def tree_files(plugin: Plugin, rev: str) -> list[str]:
    return git("ls-tree", "-r", "--name-only", rev, cwd=plugin.repo).splitlines()


def file_at(plugin: Plugin, rev: str, rel: str) -> str:
    return git("show", f"{rev}:{rel}", cwd=plugin.repo)


def experiment_branch(run_id: str) -> str:
    return f"clo/experiments/{run_id}"



def fresh_clone(plugin: Plugin, scratch: Path) -> Path:
    """A real ``file://`` clone: its only experiment refs are remote-tracking ones."""
    scratch.mkdir(parents=True, exist_ok=True)
    clone = scratch / "fresh-clone"
    git("clone", "--quiet", f"file://{plugin.repo}", str(clone), cwd=scratch)
    return clone


def working_tree_bytes(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` outside ``.git``, by relative path."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def legacy_branch(plugin: Plugin, run_id: str, primary_after: str) -> str:
    """A branch shaped like one written before baseline recording: no ``CLO-Baseline`` commit."""
    branch = experiment_branch(run_id)
    git("checkout", "--quiet", "-b", branch, cwd=plugin.repo)
    trailers = [
        f"CLO-Run: {run_id}",
        "CLO-Experiment: exp-001",
        "CLO-Outcome: success",
        "CLO-Primary-Metric: score",
        "CLO-Primary-Before: 0.55",
        f"CLO-Primary-After: {primary_after}",
    ]
    message = "clo-exp: legacy\n\nHypothesis:\nold\n\n" + "\n".join(trailers)
    git("commit", "--quiet", "--allow-empty", "-m", message, cwd=plugin.repo)
    git("checkout", "--quiet", "main", cwd=plugin.repo)
    return branch


def commit_message(plugin: Plugin, rev: str) -> str:
    return git("log", "-1", "--format=%B", rev, cwd=plugin.repo)


def worktree_paths(plugin: Plugin) -> list[Path]:
    """Every worktree Git knows for the plugin repository, the primary checkout included."""
    lines = git("worktree", "list", "--porcelain", cwd=plugin.repo).splitlines()
    return [Path(ln.removeprefix("worktree ")) for ln in lines if ln.startswith("worktree ")]


_FRAMEWORK_DIRS = ("clo/output", "clo/traces", ".clo-worktrees")


@dataclass
class CallerState:
    """What the engineer sees in their own checkout, apart from framework-owned run output.

    ``clo/output``, ``clo/traces`` and ``.clo-worktrees`` are left out: the baseline measurement
    legitimately writes into the first two, and the tests assert on all three separately. Run
    branches (``clo/experiments/*``) are left out of the refs: the run creates its own.
    """

    branch: str
    head: str
    refs: str
    status: str
    files: dict[str, bytes]


def caller_state(plugin: Plugin) -> CallerState:
    files = {
        rel: data
        for rel, data in working_tree_bytes(plugin.repo).items()
        if not rel.startswith(tuple(f"{d}/" for d in _FRAMEWORK_DIRS))
    }
    status = "\n".join(
        ln
        for ln in git("status", "--porcelain", "--untracked-files=all", cwd=plugin.repo).splitlines()
        if not any(ln[3:].startswith(d) for d in _FRAMEWORK_DIRS)
    )
    return CallerState(
        branch=git("symbolic-ref", "--short", "HEAD", cwd=plugin.repo),
        head=git("rev-parse", "HEAD", cwd=plugin.repo),
        refs="\n".join(
            ln
            for ln in git(
                "for-each-ref", "--format=%(refname) %(objectname)", cwd=plugin.repo
            ).splitlines()
            if not ln.startswith("refs/heads/clo/experiments/")
        ),
        status=status,
        files=files,
    )


def work_on_own_branch(plugin: Plugin, branch: str) -> None:
    """Put the engineer on their own branch with an uncommitted edit and an untracked note.

    The edit is outside the declared surface: an uncommitted surface edit now stops a run.
    """
    git("checkout", "--quiet", "-b", branch, cwd=plugin.repo)
    (plugin.repo / "plugin" / "run.py").write_text("print('engineer edit')\n")
    (plugin.repo / "NOTES.txt").write_text("engineer's scratch notes\n")


def leave_killed_attempt(plugin: Plugin, run_id: str, experiment_id: str) -> None:
    """Leave what a killed process leaves for an attempt: a registered worktree and run output.

    The worktree is created on the run branch's tip, named as the run loop names it, and holds an
    uncommitted edit; the output directory holds a partial result.
    """
    branch = experiment_branch(run_id)
    worktree = plugin.repo / ".clo-worktrees" / f"wt-{run_id}-{experiment_id}"
    worktree.parent.mkdir(exist_ok=True)
    git("worktree", "add", "--detach", str(worktree), branch, cwd=plugin.repo)
    steps(3)(worktree)
    output = plugin.repo / "clo" / "output" / run_id / experiment_id
    output.mkdir(parents=True)
    (output / "result.bin").write_bytes(b"partial")
