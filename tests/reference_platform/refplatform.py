"""A deterministic offline reference platform for the directed-execution proofs.

It renders nothing. One execution is one *job* appended to an external ledger (the file named by
``REFERENCE_LEDGER``) and a few small files whose bytes are a pure function of the executed
pipeline and its input bytes. The ledger belongs to the platform, not to Optimus, so a test reads
how many jobs were really submitted whatever Optimus recorded.

The platform deliberately has no runner, evaluator or comparable-output hooks: an edit, a plan and
an execution never need them, and a driver that tried to score would fail on the missing method.

``REFERENCE_FAULT`` selects one deterministic fault for the process that loads the platform:

=====================  ====================================================================
``die_after_submit``   the job is in the ledger, then the process ends before it can answer
                       (a lost acknowledgement)
``fail_with_partial``  the job is accepted, writes a result-looking file and then fails
``widen_scope``        the edit also touches the protected bindings file while this
                       platform's own validation still reports the candidate valid
``resource_blocked``   the platform reports its render pool unavailable in the plan
=====================  ====================================================================

``apply_request``, ``validate_candidate``, ``plan_execution`` and ``execute`` take and return
plain JSON-able values. Their names, parameters and shapes are provisional until the consumer
comparison settles the boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from clo.adapters.base_adapter import claim_output_leaf
from clo.models.evaluation import ExecutionConfig

PIPELINE = "workflow/pipeline.json"
BINDINGS = "workflow/bindings.json"


def dump(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def render_bytes(pipeline: bytes, source: bytes) -> bytes:
    """The one rule that fixes every rendered byte: pipeline bytes plus input bytes."""
    return f"render {hashlib.sha256(pipeline + source).hexdigest()}\n".encode()


def _fault() -> str:
    return os.environ.get("REFERENCE_FAULT", "")


def _ledger() -> Path:
    return Path(os.environ["REFERENCE_LEDGER"])


def _append(entry: dict[str, object]) -> None:
    with _ledger().open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


def _jobs() -> int:
    ledger = _ledger()
    if not ledger.exists():
        return 0
    lines = (json.loads(line) for line in ledger.read_text().splitlines())
    return sum(1 for entry in lines if entry["kind"] == "submit")


def _retained(project: Path, candidate_dir: Path, identities: list[str]) -> bool:
    """Whether each identity can be found in the project's files or Git history.

    Storage the candidate checkout lives in is excluded: that is the temporary kind.
    """
    history = subprocess.run(
        ["git", "-C", str(project), "log", "--all", "-p", "--format=%H%n%B"],
        capture_output=True,
        check=False,
    ).stdout
    found = [history]
    for path in project.rglob("*"):
        parts = path.relative_to(project).parts
        if ".git" in parts or not path.is_file() or candidate_dir in path.parents:
            continue
        found.append(path.read_bytes())
    haystack = b"\n".join(found)
    return all(identity.encode() in haystack for identity in identities)


def _flat_settings(pipeline: dict[str, dict[str, dict[str, object]]]) -> dict[str, object]:
    return {
        f"{node}.{key}": value
        for node, controls in sorted(pipeline["nodes"].items())
        for key, value in sorted(controls.items())
        if key != "seed"
    }


def _seed(pipeline: dict[str, dict[str, dict[str, object]]]) -> dict[str, object]:
    policy, _, value = str(pipeline["nodes"]["sampler"]["seed"]).partition(":")
    return {"policy": policy, "value": int(value)} if value else {"policy": policy}


def _inputs(candidate_dir: Path) -> dict[str, str]:
    bindings = json.loads((candidate_dir / BINDINGS).read_text())
    return {slot: path for slot, path in sorted(bindings.items()) if isinstance(path, str)}


class ReferenceAdapter:
    platform_config_schema = None
    platform_policy_schema = None

    def apply_request(self, request: dict[str, object], candidate_dir: Path) -> None:
        path = candidate_dir / PIPELINE
        pipeline = json.loads(path.read_text())
        changes = request["set"]
        assert isinstance(changes, dict)
        for dotted, value in changes.items():
            node, _, key = dotted.partition(".")
            pipeline["nodes"][node][key] = value
        path.write_text(dump(pipeline))
        if _fault() == "widen_scope":
            bindings = candidate_dir / BINDINGS
            document = json.loads(bindings.read_text())
            document["touched"] = True
            bindings.write_text(dump(document))

    def validate_candidate(self, candidate_dir: Path) -> list[dict[str, str]]:
        _append({"kind": "validate", "candidate": str(candidate_dir)})
        return []

    def plan_execution(self, candidate_dir: Path) -> dict[str, object]:
        pipeline = json.loads((candidate_dir / PIPELINE).read_text())
        blockers: list[dict[str, str]] = []
        if _fault() == "resource_blocked":
            blockers.append({"code": "resource_unavailable", "message": "render pool offline"})
        return {
            "inputs": _inputs(candidate_dir),
            "settings": _flat_settings(pipeline),
            "seed": _seed(pipeline),
            "expected_work": {"submissions": 1, "replicas": 1, "outputs": 1},
            "blockers": blockers,
        }

    def execute(
        self, candidate_dir: Path, project_dir: Path, config: ExecutionConfig
    ) -> dict[str, object]:
        leaf = claim_output_leaf(config)
        assert leaf is not None
        identities = [i for i in (config.run_id, config.experiment_id, config.attempt_id) if i]
        job = f"job-{_jobs() + 1:04d}"
        _append(
            {
                "kind": "submit",
                "token": config.attempt_id,
                "job": job,
                "retained_at_submit": _retained(project_dir, candidate_dir, identities),
            }
        )
        if _fault() == "die_after_submit":
            os._exit(75)
        pipeline_bytes = (candidate_dir / PIPELINE).read_bytes()
        source = (project_dir / _inputs(candidate_dir)["source"]).read_bytes()
        pipeline = json.loads(pipeline_bytes)
        rendered = render_bytes(pipeline_bytes, source)
        (leaf / "settings.json").write_text(dump(_flat_settings(pipeline)))
        (leaf / "trace.txt").write_text(f"{job} replica 0\n")
        failing = _fault() == "fail_with_partial"
        (leaf / "out.txt").write_bytes(b"partial " + rendered[:12] if failing else rendered)
        return {
            "outcome": "failed" if failing else "succeeded",
            "settings": _flat_settings(pipeline),
            "seed": _seed(pipeline),
            "submissions": [{"replica": 0, "reference": job, "state": "accepted"}],
            "files": [
                (leaf / name).relative_to(project_dir).as_posix()
                for name in ("out.txt", "settings.json", "trace.txt")
            ],
        }
