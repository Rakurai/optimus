"""Build the reproducible offline reference project: a real local Git repository.

``python -m tests.reference_platform.project <empty-dir>`` prints the base and tip commit ids.
Dates and identities are fixed, so the same ids come out on every machine. The history has an
older base ``A`` and a tip ``B`` whose pipeline differs from ``A``'s, so a change reviewed on ``A``
is visibly not a change on the tip. The input ``inputs/source.txt`` is ignored media: no revision
pins its bytes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from tests.reference_platform.refplatform import BINDINGS, PIPELINE, dump

PLATFORM = "refplatform:ReferenceAdapter"
INPUT_BYTES = b"reference source v1\n"
REQUEST = {"set": {"tint.strength": 0.2}}
OTHER_REQUEST = {"set": {"tint.strength": 0.3}}
RUNNER_KEY, EVALUATOR_KEY = "REF_RUNNER_KEY", "REF_EVAL_KEY"

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Reference",
    "GIT_AUTHOR_EMAIL": "reference@example.invalid",
    "GIT_COMMITTER_NAME": "Reference",
    "GIT_COMMITTER_EMAIL": "reference@example.invalid",
}


@dataclass(frozen=True)
class ReferenceProject:
    root: Path
    base: str
    tip: str


def git(root: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ, **_IDENTITY, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if date is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    done = subprocess.run(
        ["git", "-C", str(root), *args], env=env, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.rstrip("\n")


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _pipeline(steps: int) -> str:
    return dump(
        {
            "nodes": {
                "sampler": {"steps": steps, "cfg": 7.0, "seed": "fixed:1234"},
                "tint": {"strength": 0.0},
            }
        }
    )


def build(root: Path) -> ReferenceProject:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "--quiet", "--initial-branch", "main")
    git(root, "config", "user.name", "Reference")
    git(root, "config", "user.email", "reference@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    _write(root, ".gitignore", "inputs/\nclo/output/\n.clo-worktrees/\n")
    manifest = {
        "id": "reference-render",
        "name": "Reference render",
        "surface": [{"id": "pipeline", "kind": "json_config", "path": PIPELINE}],
        "platform": PLATFORM,
        "secrets": {"optional": [RUNNER_KEY], "evaluator": {"optional": [EVALUATOR_KEY]}},
    }
    _write(root, "clo/manifest.json", json.dumps(manifest, indent=2) + "\n")
    _write(root, "clo/policy.yaml", "objective:\n  primary_metric: score\n")
    _write(root, BINDINGS, dump({"source": "inputs/source.txt"}))
    _write(root, PIPELINE, _pipeline(20))
    (root / "inputs").mkdir()
    (root / "inputs" / "source.txt").write_bytes(INPUT_BYTES)
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "base: twenty steps", date="2026-01-01T00:00:00+00:00")
    base = git(root, "rev-parse", "HEAD")
    _write(root, PIPELINE, _pipeline(30))
    _write(root, "NOTES.md", "tip moved on\n")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "tip: thirty steps", date="2026-01-02T00:00:00+00:00")
    return ReferenceProject(root=root, base=base, tip=git(root, "rev-parse", "HEAD"))


if __name__ == "__main__":
    built = build(Path(sys.argv[1]))
    sys.stdout.write(f"base {built.base}\ntip {built.tip}\n")
