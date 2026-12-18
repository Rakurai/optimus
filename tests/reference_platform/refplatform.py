"""A deterministic offline reference platform for directed-execution proofs.

It renders nothing: one execution is one *job* appended to an external ledger (the file named
by ``REFERENCE_LEDGER``) and one small text file whose bytes are a pure function of the reviewed
pipeline, the input bytes and the seed. The ledger is the independent submission count: it
belongs to the platform, not to Optimus, so a test can read how many jobs were really submitted
whatever Optimus recorded.

``REFERENCE_FAULT`` selects one deterministic fault for the process that loads the adapter:

=====================  ====================================================================
``die_after_submit``   the job is in the ledger, then the process ends before it can answer
                       (a lost acknowledgement)
``fail_with_partial``  the job is accepted, writes a result-looking file and then fails
``widen_scope``        the edit also touches the protected bindings file while this
                       platform's own validation still reports the candidate valid
``resource_blocked``   the platform reports its render pool unavailable in the plan
=====================  ====================================================================

The released contract (``scaffold_check``, ``run``, ``has_comparable_output``, ``evaluate``)
serves ``clo evaluate``. The four ``apply_request``, ``validate_candidate``, ``plan_execution``
and ``execute`` methods are the directed hook surface the design asks of a platform. They take
and return plain JSON-able values; Optimus validates them where they enter. Names and shapes are
provisional until the consumer comparison settles the boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from clo.adapters.base_adapter import BasePlatformAdapter, claim_output_leaf
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

PIPELINE = "workflow/pipeline.json"
BINDINGS = "workflow/bindings.json"


def dump(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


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


def _history_text(project: Path) -> str:
    done = subprocess.run(
        ["git", "-C", str(project), "log", "--all", "-p", "--format=%H%n%B"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout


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


class ReferenceAdapter(BasePlatformAdapter):
    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return []

    def _submit(self, token: str, project: Path, pipeline_text: str, inputs: bytes) -> str:
        job = f"job-{_jobs() + 1:04d}"
        durable = token in _history_text(project)
        _append({"kind": "submit", "token": token, "job": job, "durable_at_submit": durable})
        if _fault() == "die_after_submit":
            os._exit(75)
        seed = _seed(json.loads(pipeline_text))
        digest = hashlib.sha256(pipeline_text.encode() + inputs + repr(seed).encode()).hexdigest()
        self._pending = f"render {digest}\n"
        return job

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        project = config.project_dir or plugin_dir
        pipeline_text = (plugin_dir / PIPELINE).read_text()
        inputs = (project / "inputs" / "source.txt").read_bytes()
        job = self._submit(f"standalone-{_jobs() + 1}", project, pipeline_text, inputs)
        leaf = project / "clo" / "output" / "standalone" / job
        leaf.mkdir(parents=True)
        (leaf / "out.txt").write_text(self._pending)
        ref = (leaf / "out.txt").relative_to(project).as_posix()
        return RunnerOutput(stdout="", stderr="", artifacts={"render": ref})

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return "render" in output.artifacts

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        return EvaluationResult(
            aggregate_metrics={}, judgment="unjudged", evidence_ref=output.artifacts["render"]
        )

    def apply_request(self, request: dict[str, object], candidate_dir: Path, manifest: Manifest) -> None:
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

    def validate_candidate(self, candidate_dir: Path, manifest: Manifest) -> list[dict[str, str]]:
        _append({"kind": "validate", "result": "valid"})
        return []

    def plan_execution(
        self, candidate_dir: Path, project_dir: Path, manifest: Manifest
    ) -> dict[str, object]:
        pipeline = json.loads((candidate_dir / PIPELINE).read_text())
        bindings = json.loads((candidate_dir / BINDINGS).read_text())
        blockers: list[dict[str, str]] = []
        if _fault() == "resource_blocked":
            blockers.append({"code": "resource_unavailable", "message": "render pool offline"})
        return {
            "inputs": {slot: path for slot, path in sorted(bindings.items()) if slot != "touched"},
            "settings": _flat_settings(pipeline),
            "seed": _seed(pipeline),
            "expected_work": {"submissions": 1, "replicas": 1, "outputs": 1},
            "blockers": blockers,
        }

    def execute(
        self, candidate_dir: Path, project_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> dict[str, object]:
        assert config.attempt_id is not None
        leaf = claim_output_leaf(config)
        assert leaf is not None
        pipeline_text = (candidate_dir / PIPELINE).read_text()
        inputs = (project_dir / "inputs" / "source.txt").read_bytes()
        job = self._submit(config.attempt_id, project_dir, pipeline_text, inputs)
        pipeline = json.loads(pipeline_text)
        files = [leaf / "out.txt", leaf / "settings.json", leaf / "trace.txt"]
        (leaf / "settings.json").write_text(dump(_flat_settings(pipeline)))
        (leaf / "trace.txt").write_text(f"{job} replica 0\n")
        if _fault() == "fail_with_partial":
            (leaf / "out.txt").write_text("partial " + self._pending[:12])
            outcome = "failed"
        else:
            (leaf / "out.txt").write_text(self._pending)
            outcome = "succeeded"
        return {
            "outcome": outcome,
            "settings": _flat_settings(pipeline),
            "seed": _seed(pipeline),
            "submissions": [{"replica": 0, "reference": job, "state": "accepted"}],
            "files": [f.relative_to(project_dir).as_posix() for f in files],
        }
