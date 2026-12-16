"""The sampler workload: a temporary Git repository, a Check, a fake platform and a local evaluator.

Everything here is Optimus-side and deterministic. The repository mirrors the comfy-opt layout
the experiment imports: a protected workflow template and an editable `surfaces/sampler.yaml`
holding node id, input name and value.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

SURFACE = "surfaces/sampler.yaml"
BASELINE_STEPS = 20
BASELINE_CFG = "7.0"
STEP_CEILING = 30
BASELINE_SCORE = 0.74
REPAIR_CFG = "5.5"
BRANCH = "clo/experiments/r1"

SAMPLER_YAML = f"""\
"3":
  seed: 156680208700286
  steps: {BASELINE_STEPS}
  cfg: {BASELINE_CFG}
  sampler_name: euler
  scheduler: normal
  denoise: 1.0
"""

TEMPLATE = {
    "3": {
        "class_type": "KSampler",
        "inputs": {
            "model": ["4", 0],
            "positive": ["6", 0],
            "negative": ["7", 0],
            "latent_image": ["5", 0],
        },
    },
}

POLICY = f"""\
objective: aesthetic
surface_files: [{SURFACE}]
platform_step_ceiling: {STEP_CEILING}
"""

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


def git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENV},
        check=False,
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def create_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "surfaces").mkdir()
    (repo / "workflow").mkdir()
    (repo / "clo").mkdir()
    (repo / SURFACE).write_text(SAMPLER_YAML)
    (repo / "workflow" / "template.json").write_text(json.dumps(TEMPLATE, indent=2) + "\n")
    (repo / "clo" / "policy.yaml").write_text(POLICY)
    (repo / ".gitignore").write_text(".clo-worktrees/\n")
    git(repo, "add", "-A")
    git(
        repo,
        "commit",
        "-q",
        "-m",
        f"baseline\n\nCLO-Run: r1\nCLO-Outcome: baseline\nCLO-Primary-After: {BASELINE_SCORE}\n",
    )
    git(repo, "branch", BRANCH)


def add_worktree(repo: Path, name: str) -> Path:
    path = repo / ".clo-worktrees" / name
    git(repo, "worktree", "add", "-q", str(path), BRANCH)
    return path


def discard_worktrees(repo: Path) -> None:
    """What a restart does today: interrupted iterations leave no recoverable worktree."""
    listing = git(repo, "worktree", "list", "--porcelain")
    primary = repo.resolve()
    for line in listing.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
            if path.resolve() != primary:
                git(repo, "worktree", "remove", "--force", str(path))


def read_surface(worktree: Path) -> str:
    return (worktree / SURFACE).read_text()


def values(surface_text: str) -> tuple[int, str]:
    steps = re.search(r"^\s*steps: (\d+)$", surface_text, re.MULTILINE)
    cfg = re.search(r"^\s*cfg: (\S+)$", surface_text, re.MULTILINE)
    assert steps and cfg
    return int(steps.group(1)), cfg.group(1)


def changed_paths(worktree: Path) -> list[str]:
    out = git(worktree, "status", "--porcelain", "--untracked-files=all")
    return sorted(line[3:] for line in out.splitlines())


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    objection: str | None


def check(worktree: Path) -> CheckResult:
    """Optimus's Check: surface boundary, then the platform step ceiling."""
    outside = [p for p in changed_paths(worktree) if p != SURFACE]
    if outside:
        return CheckResult(False, f"edit touches files outside the surface: {outside}")
    steps, _cfg = values(read_surface(worktree))
    if steps > STEP_CEILING:
        return CheckResult(
            False, f"steps {steps} exceeds the platform step ceiling of {STEP_CEILING}"
        )
    return CheckResult(True, None)


@dataclass(frozen=True)
class RunEvidence:
    run_id: str
    steps: int
    cfg: str
    log: str


class FakePlatform:
    """Stands in for the platform: renders the template with the surface applied."""

    def __init__(self) -> None:
        self.runs = 0

    def run(self, worktree: Path) -> RunEvidence:
        self.runs += 1
        steps, cfg = values(read_surface(worktree))
        run_id = f"run{self.runs}"
        log = f"{run_id}: KSampler node 3 executed {steps} steps at cfg {cfg}; 1 image saved"
        return RunEvidence(run_id, steps, cfg, log)


@dataclass(frozen=True)
class Evaluation:
    score: float
    comparable: bool
    report: str
    direction: str | None


def evaluate(evidence: RunEvidence) -> Evaluation:
    """The local evaluator. It alone would see confidential inputs in the real system."""
    steps, cfg = evidence.steps, float(evidence.cfg)
    score = 0.74 + 0.004 * (steps - 20) - 0.06 * max(0.0, cfg - 6.0) * (steps - 20) / 10
    score = round(score, 2)
    if score >= BASELINE_SCORE + 0.02:
        return Evaluation(score, True, f"aesthetic {BASELINE_SCORE} -> {score}", None)
    return Evaluation(
        score,
        True,
        f"aesthetic {BASELINE_SCORE} -> {score}; oversaturation artefacts in 14% of pixels",
        f"oversaturation at cfg {evidence.cfg}; set cfg to {REPAIR_CFG}",
    )


def commit_experiment(worktree: Path, *, hypothesis: str, lesson: str, score: float) -> str:
    message = (
        "exp-001: raise sampler steps and lower cfg\n\n"
        f"Hypothesis: {hypothesis}\n\n"
        f"Result: aesthetic {BASELINE_SCORE} -> {score}\n\n"
        f"{lesson}\n\n"
        "CLO-Run: r1\nCLO-Experiment: exp-001\nCLO-Outcome: success\n"
        f"CLO-Primary-Before: {BASELINE_SCORE}\nCLO-Primary-After: {score}\n"
    )
    git(worktree, "add", "--", SURFACE)
    git(worktree, "commit", "-q", "-m", message)
    return git(worktree, "rev-parse", "--short", "HEAD").strip()


def git_state(worktree: Path) -> dict[str, object]:
    return {
        "head": git(worktree, "rev-parse", "--short", "HEAD").strip(),
        "commits_on_branch": git(worktree, "log", "--format=%h %s", BRANCH).splitlines(),
        "status": git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines(),
        "diff_vs_head": git(worktree, "diff", "--", SURFACE),
    }
