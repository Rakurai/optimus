"""Shared scenario driver for the Git-recorded experiment tests.

The plugin is a seeded repository whose evaluator scores the surface files, so every expected
score in the tests is derived by hand from the evaluator formula below, not from the code under
test. :func:`run_optimization` runs ``clo.core.run_loop.optimize`` on the scripted conversation
(``tests/scripted_run.py``): the real loop and ``CLISubprocessAdapter`` against a loopback stub
gateway.

Score formula (``clo/evaluator.py``): ``1 - steps / 40`` (0.0 when ``steps >= 40``), plus 0.05
when ``surfaces/extra.yaml`` exists and 0.1 when ``surfaces/lora.yaml`` exists. The seeded plugin
is 20 steps with ``extra.yaml``: 0.55. Seven steps with ``extra.yaml``: 0.875.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from clo.core.run_loop import RunResult
from tests.git_helpers import add_and_commit, init_repo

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


@dataclass(frozen=True)
class _Write:
    """An edit that writes one file. A callable object, not a function, so a test class can keep
    it as an attribute (``STRAY = write(...)``) without it binding as a method."""

    rel: str
    text: str

    def __call__(self, wt: Path) -> None:
        (wt / self.rel).write_text(self.text)


def write(rel: str, text: str) -> Edit:
    return _Write(rel, text)


def delete(rel: str) -> Edit:
    def edit(wt: Path) -> None:
        (wt / rel).unlink()

    return edit


def interrupt(_wt: Path) -> None:
    """Stand in for the engineer pressing Ctrl-C while a conversation turn or the evaluation is running."""
    raise KeyboardInterrupt


def both(*edits: Edit) -> Edit:
    def edit(wt: Path) -> None:
        for each in edits:
            each(wt)

    return edit


Script = dict[str, list[Edit]]
"""Edits per experiment id. The scripted conversation applies the i-th edit on its i-th turn within that
experiment and repeats the last edit when the Check stage sends it back for more attempts."""


def run_optimization(
    plugin: Plugin,
    run_id: str,
    script: Script,
    *,
    after_evaluation: Edit | None = None,
) -> RunResult:
    """Run the real loop on the scripted conversation: the stub gateway plays ``script`` (see
    ``tests/scripted_run.py``). ``after_evaluation`` and the edits may raise (for example
    :func:`interrupt`) to stop the run at that point."""
    from tests.scripted_run import optimize_api, scripted_run

    with scripted_run(plugin, script, after_evaluation=after_evaluation):
        return optimize_api(plugin, run_id)


def branch_commits(plugin: Plugin, branch: str) -> list[str]:
    return git("rev-list", "--reverse", branch, cwd=plugin.repo).splitlines()


def tree_files(plugin: Plugin, rev: str) -> list[str]:
    return git("ls-tree", "-r", "--name-only", rev, cwd=plugin.repo).splitlines()


def file_at(plugin: Plugin, rev: str, rel: str) -> str:
    return git("show", f"{rev}:{rel}", cwd=plugin.repo)


def experiment_branch(run_id: str) -> str:
    """The branch a test names by ``run_id``."""
    return f"try/{run_id}"


def ensure_branch(plugin: Plugin, branch: str) -> str:
    """Create ``branch`` at ``main`` when it does not exist; return its name."""
    if not git("branch", "--list", branch, cwd=plugin.repo):
        git("branch", branch, "main", cwd=plugin.repo)
    return branch


def working_tree_bytes(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` outside ``.git``, by relative path."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def commit_message(plugin: Plugin, rev: str) -> str:
    return git("log", "-1", "--format=%B", rev, cwd=plugin.repo)


def worktree_paths(plugin: Plugin) -> list[Path]:
    """Every worktree Git knows for the plugin repository, the primary checkout included."""
    lines = git("worktree", "list", "--porcelain", cwd=plugin.repo).splitlines()
    return [Path(ln.removeprefix("worktree ")) for ln in lines if ln.startswith("worktree ")]
