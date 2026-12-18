"""A plugin whose runner and evaluator report what they were given, for the platform tests.

The plugin is the seeded repository of ``tests/git_record_support.py`` (score ``1 - steps / 40``)
with a recording runner and evaluator. Every execution appends one JSON line to a log: the
directory it ran in, the output directory it was handed and whether that directory already held
anything, the policy file it was handed and which of a fixed sample of variable names it could see. The
sample is the declared test secret (logged with its synthetic value), the credential names of
``FORBIDDEN_IN_CHILDREN`` and ``PATH`` (logged as present or absent, never by value); nothing else
in the environment is read, so a failing run never prints a developer's environment. The tests read
the log, so a claim about what a child received is observed in the child.

The evaluator also reacts to the sampler's step count so one plugin can play the measurement
outcomes a platform can produce. The scripted edit of the step count selects the outcome:

====== ==========================================================================
steps  evaluator output
====== ==========================================================================
0      none: the runner fails (a non-comparable run)
11     a result whose metrics omit the configured primary
12     text that is not an evaluation result (broken infrastructure, not a bad metric)
13     a result whose primary is NaN
14     a crash: nonzero exit
15     no metrics, an evidence reference and ``judgment: "unjudged"`` (signalled unjudged media)
16     a result whose primary is not a number
17     no metrics and an evidence reference with no signal (an empty map that says nothing)
other  the primary of ``tests/git_record_support.py`` (``0.0`` from 40 steps on)
====== ==========================================================================
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from tests.git_helpers import add_and_commit
from tests.git_record_support import Plugin, seed_plugin

DECLARED_SECRET = "PLUGIN_DECLARED_KEY"
DECLARED_VALUE = "declared-value-not-a-secret"
AMBIENT_TOKEN = "AMBIENT_SERVICE_TOKEN"
FORBIDDEN_IN_CHILDREN = frozenset(
    {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "AWS_PROFILE", AMBIENT_TOKEN}
)
"""The optimizer's credential and endpoint, and credentials a shell happens to carry. A plugin
child that did not declare them must not see them."""

MISSING_PRIMARY, NOT_A_RESULT, NOT_FINITE, CRASH, UNJUDGED, MALFORMED, UNSIGNALLED = (
    11, 12, 13, 14, 15, 16, 17
)

SAMPLED_NAMES = tuple(sorted({DECLARED_SECRET, *FORBIDDEN_IN_CHILDREN, "PATH"}))

SAMPLE = '''\
def sampled_env():
    """Only the sampled names: the declared test value, and presence for everything else."""
    return {
        n: (os.environ[n] if n == __DECLARED__ else "present")
        for n in __NAMES__
        if n in os.environ
    }
'''

RUNNER = '''\
import argparse, json, os, sys
from pathlib import Path

__SAMPLE__
p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
root = Path(args.plugin_dir)
steps = None
for line in (root / "surfaces" / "sampler.yaml").read_text().splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
out = Path(args.output_dir) if args.output_dir else root / "clo" / "output" / "standalone"
policy = Path(args.policy) if args.policy else None
entry = {
    "role": "runner",
    "plugin_dir": args.plugin_dir,
    "output_dir": args.output_dir,
    "leaf_at_start": sorted(c.name for c in out.iterdir()) if out.is_dir() else None,
    "policy": policy.read_text() if policy is not None and policy.exists() else None,
    "env": sampled_env(),
    "steps": steps,
}
with open(__LOG__, "a") as fh:
    fh.write(json.dumps(entry) + "\\n")
out.mkdir(parents=True, exist_ok=True)
(out / "media.txt").write_text("steps=%s" % steps)
if steps is None or steps <= 0:
    print("sampler steps must be positive", file=sys.stderr)
    sys.exit(1)
print(json.dumps({"media": str(out / "media.txt")}))
'''

EVALUATOR = '''\
import argparse, json, os, sys

__SAMPLE__
p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
runner_output = sys.stdin.read()
with open(__COUNTER__, "a") as fh:
    fh.write(args.plugin_dir + "\\n")
with open(__LOG__, "a") as fh:
    fh.write(json.dumps({"role": "evaluator", "plugin_dir": args.plugin_dir,
                         "env": sampled_env()}) + "\\n")
steps = 0
for line in open(os.path.join(args.plugin_dir, "surfaces", "sampler.yaml")):
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
if steps == 11:
    print(json.dumps({"aggregate_metrics": {"other_metric": 1.0}}))
elif steps == 12:
    print("this is not an evaluation result")
elif steps == 13:
    print('{"aggregate_metrics": {"score": NaN}}')
elif steps == 14:
    sys.exit(1)
elif steps == 15:
    media = json.loads(runner_output)["media"]
    print(json.dumps({"judgment": "unjudged", "aggregate_metrics": {}, "evidence_ref": media}))
elif steps == 16:
    print(json.dumps({"aggregate_metrics": {"score": "high"}}))
elif steps == 17:
    media = json.loads(runner_output)["media"]
    print(json.dumps({"aggregate_metrics": {}, "evidence_ref": media}))
else:
    surfaces = os.path.join(args.plugin_dir, "surfaces")
    extra = os.path.exists(os.path.join(surfaces, "extra.yaml"))
    lora = os.path.exists(os.path.join(surfaces, "lora.yaml"))
    score = 0.0 if steps >= 40 else round(
        max(0.0, 1 - steps / 40) + (0.05 if extra else 0) + (0.1 if lora else 0), 4
    )
    print(json.dumps({"aggregate_metrics": {"score": score}}))
'''


@dataclass(frozen=True)
class Execution:
    """One child process of the plugin, as it reported itself."""

    role: str
    plugin_dir: Path
    env: dict[str, str]
    output_dir: Path | None
    leaf_at_start: list[str] | None
    policy: str | None
    steps: int | None


class Executions:
    """Everything the plugin's runner and evaluator logged, in the order they ran."""

    def __init__(self, log: Path) -> None:
        self._log = log

    def all(self) -> list[Execution]:
        if not self._log.exists():
            return []
        found: list[Execution] = []
        for line in self._log.read_text().splitlines():
            data = json.loads(line)
            output = data.get("output_dir")
            found.append(
                Execution(
                    role=data["role"],
                    plugin_dir=Path(data["plugin_dir"]),
                    env=data["env"],
                    output_dir=Path(output) if output else None,
                    leaf_at_start=data.get("leaf_at_start"),
                    policy=data.get("policy"),
                    steps=data.get("steps"),
                )
            )
        return found

    def runners(self, within: str | None = None) -> list[Execution]:
        """Runner executions, those in a worktree whose name ends ``within`` when it is given."""
        return [
            e
            for e in self.all()
            if e.role == "runner" and (within is None or e.plugin_dir.name.endswith(within))
        ]


def seed_recording_plugin(
    tmp_path: Path,
    *,
    max_iterations: int = 1,
    max_abandoned: int | None = None,
    baseline_steps: int | None = None,
    secrets: tuple[str, ...] = (DECLARED_SECRET,),
) -> tuple[Plugin, Executions]:
    """The seeded plugin with the recording runner and evaluator and ``secrets`` declared.

    ``baseline_steps`` replaces the baseline sampler's step count (the seed is 20).
    """
    plugin = seed_plugin(tmp_path, max_iterations, max_abandoned)
    log = tmp_path / "executions.jsonl"
    clo = plugin.repo / "clo"
    sample = SAMPLE.replace("__DECLARED__", repr(DECLARED_SECRET)).replace(
        "__NAMES__", repr(SAMPLED_NAMES)
    )
    (clo / "runner.py").write_text(
        RUNNER.replace("__SAMPLE__", sample).replace("__LOG__", repr(str(log)))
    )
    (clo / "evaluator.py").write_text(
        EVALUATOR.replace("__SAMPLE__", sample)
        .replace("__LOG__", repr(str(log)))
        .replace("__COUNTER__", repr(str(plugin.evaluator_calls)))
    )
    manifest_path = clo / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["secrets"] = {"required": list(secrets), "optional": []}
    manifest_path.write_text(json.dumps(manifest, indent=2))
    if baseline_steps is not None:
        sampler = plugin.repo / "surfaces" / "sampler.yaml"
        sampler.write_text(f"steps: {baseline_steps}\n")
    add_and_commit("recording runner and evaluator", cwd=plugin.repo)
    return plugin, Executions(log)
