"""A seeded plugin repository for the retained Git-layer tests."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from tests.git_helpers import add_and_commit, init_repo

SURFACE_DIR = "surfaces"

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
