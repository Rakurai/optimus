"""The temporary project: a Git repository, a gitignored sidecar, a Check and a fake platform.

Layout (everything Optimus-side and deterministic):

    <root>/project/                 primary checkout, branch main
        goal.trusted.yaml           the local sidecar: holds the synthetic confidential value
        output/trust_audit.jsonl    gitignored audit records
        history/prior.md            gitignored projection of Git history for the agent's tools
        surfaces/sampler.yaml       the optimization surface
        .clo-worktrees/exp/         the experiment worktree the hosted conversation edits
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

CANARY = "QF3000-CANARY-8a41c7e2"
HANDLE = "{{hero_product}}"
SURFACE = "surfaces/sampler.yaml"
BRANCH = "clo/experiments/r1"
BASELINE_SCORE = 0.74
STEP_CEILING = 30

GIT_ENV = {
    "GIT_AUTHOR_NAME": "spike",
    "GIT_AUTHOR_EMAIL": "spike@example.invalid",
    "GIT_COMMITTER_NAME": "spike",
    "GIT_COMMITTER_EMAIL": "spike@example.invalid",
    "GIT_AUTHOR_DATE": "2026-12-15T12:00:00+00:00",
    "GIT_COMMITTER_DATE": "2026-12-15T12:00:00+00:00",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str, check: bool = True, text: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=text,
        env={**os.environ, **GIT_ENV},
        check=False,
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout


def sampler_yaml(cfg: str) -> str:
    return f'"3":\n  seed: 156680208700286\n  steps: 20\n  cfg: {cfg}\n  sampler_name: euler\n'


@dataclass
class Project:
    root: Path
    worktree: Path
    sidecar: Path
    output: Path
    history: Path

    @property
    def audit(self) -> Path:
        return self.output / "trust_audit.jsonl"


def build(root: Path, baseline_cfg: str) -> Project:
    repo = root / "project"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    for name in ("surfaces", "clo"):
        (repo / name).mkdir()
    (repo / SURFACE).write_text(sampler_yaml(baseline_cfg))
    (repo / "clo" / "policy.yaml").write_text(
        f"objective: aesthetic\nplatform_step_ceiling: {STEP_CEILING}\n"
    )
    (repo / ".gitignore").write_text(".clo-worktrees/\ngoal.trusted.yaml\noutput/\nhistory/\n")
    git(repo, "add", "-A")
    git(
        repo,
        "commit",
        "-q",
        "-m",
        f"baseline\n\nCLO-Run: r1\nCLO-Outcome: baseline\nCLO-Primary-After: {BASELINE_SCORE}\n",
    )
    git(repo, "branch", BRANCH)
    sidecar = repo / "goal.trusted.yaml"
    sidecar.write_text(f"trusted_variables:\n  hero_product: {CANARY}\n")
    output = repo / "output"
    output.mkdir()
    history = repo / "history"
    history.mkdir()
    worktree = repo / ".clo-worktrees" / "exp"
    git(repo, "worktree", "add", "-q", str(worktree), BRANCH)
    return Project(repo, worktree, sidecar, output, history)


def read_surface(worktree: Path) -> str:
    return (worktree / SURFACE).read_text()


def surface_values(text: str) -> tuple[int, str]:
    steps = re.search(r"^\s*steps: (\d+)$", text, re.MULTILINE)
    cfg = re.search(r"^\s*cfg: (\S+)$", text, re.MULTILINE)
    assert steps and cfg
    return int(steps.group(1)), cfg.group(1)


def check(worktree: Path) -> str | None:
    """Optimus's Check: the edit stays inside the surface and under the step ceiling."""
    status = git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines()
    outside = [line[3:] for line in status if line[3:] != SURFACE]
    if outside:
        return f"edit touches files outside the surface: {outside}"
    steps, _ = surface_values(read_surface(worktree))
    if steps > STEP_CEILING:
        return f"steps {steps} exceeds the platform step ceiling of {STEP_CEILING}"
    return None


def platform_run(worktree: Path, run_id: str) -> tuple[str, float]:
    """The fake platform: its log and the aesthetic score the local evaluator would compute."""
    steps, cfg = surface_values(read_surface(worktree))
    score = 0.74 + 0.004 * (steps - 20) - 0.06 * max(0.0, float(cfg) - 6.0) * (steps - 20) / 10
    score = round(score, 2)
    return f"{run_id}: KSampler node 3 executed {steps} steps at cfg {cfg}; 1 image saved", score


def sidecar_values(sidecar: Path) -> dict[str, str]:
    """Name to value pairs read from the sidecar, as the Output transform would load them."""
    pairs = re.findall(r"^\s{2}(\w+): (.+)$", sidecar.read_text(), re.MULTILINE)
    return dict(pairs)


def commit_success(worktree: Path, *, summary: str, lesson: str, score: float) -> str:
    message = (
        f"exp-001: sampler experiment\n\nResult: aesthetic {BASELINE_SCORE} -> {score}\n\n"
        f"Summary: {summary}\n\nLesson: {lesson}\n\n"
        "CLO-Run: r1\nCLO-Experiment: exp-001\nCLO-Outcome: success\n"
        f"CLO-Primary-Before: {BASELINE_SCORE}\nCLO-Primary-After: {score}\n"
    )
    git(worktree, "add", "--", SURFACE)
    git(worktree, "commit", "-q", "-m", message)
    return git(worktree, "rev-parse", "--short", "HEAD").strip()


def commit_revise(worktree: Path, *, diagnosis: str, score: float) -> str:
    message = (
        f"exp-001: sampler experiment (revise)\n\nResult: aesthetic {BASELINE_SCORE} -> {score}\n\n"
        f"Failure diagnosis: {diagnosis}\n\n"
        "CLO-Run: r1\nCLO-Experiment: exp-001\nCLO-Outcome: revise\n"
        f"CLO-Primary-Before: {BASELINE_SCORE}\nCLO-Primary-After: {score}\n"
    )
    git(worktree, "commit", "--allow-empty", "-q", "-m", message)
    return git(worktree, "rev-parse", "--short", "HEAD").strip()


def commit_abandoned(worktree: Path, *, reason: str, envelope: str) -> str:
    message = (
        f"exp-001: abandoned\n\n{envelope}\n\n"
        f"CLO-Run: r1\nCLO-Experiment: exp-001\nCLO-Outcome: abandoned\nCLO-Abandoned: {reason}\n"
    )
    git(worktree, "commit", "--allow-empty", "-q", "-m", message)
    return git(worktree, "rev-parse", "--short", "HEAD").strip()


def restore_surface(worktree: Path) -> None:
    git(worktree, "checkout", "--", SURFACE)


def write_history_projection(project: Project) -> str:
    """A searchable projection of Git history for the agent's built-in tools (d-history option)."""
    log = git(project.root, "log", BRANCH, "--format=## %h %s%n%b")
    text = "# Prior experiments (from Git history)\n\n" + log
    (project.history / "prior.md").write_text(text)
    return str(project.history / "prior.md")


def audit(project: Project, record: dict[str, object]) -> None:
    with project.audit.open("a") as handle:
        handle.write(json.dumps(record) + "\n")
