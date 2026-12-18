"""A deterministic offline reference platform for the directed-execution proofs.

It renders nothing. One execution is one *job* appended to an external ledger (the file named by
``REFERENCE_LEDGER``) and a few small files whose bytes are a pure function of the executed
pipeline and its input bytes. The ledger belongs to the platform, not to Optimus, so a test reads
how many jobs were really submitted whatever Optimus recorded.

A candidate is prepared with ``prepare`` and executed with ``run``, the platform's one execution
entry point. Every driver reaches the same two methods; ``apply_request`` exists only for a literal
edit.

``REFERENCE_FAULT`` selects one deterministic fault for the process that loads the platform.
``name@N`` limits an execution fault to the N-th job the ledger has seen, so a search can pass its
baseline and fault on its first experiment:

=====================  ====================================================================
``die_after_submit``   the job is in the ledger, then the process ends before it can answer
                       (a lost acknowledgement)
``raise_after_submit`` the job is in the ledger, then the call raises; the same lost reply
                       without ending the process
``fail_with_partial``  the job is accepted, writes a result-looking file and then fails
``gap_in_last_output`` the platform reports success but one output slot has no file
``widen_scope``        the edit also touches the protected bindings file while this
                       platform's own validation still reports the candidate valid
``resource_blocked``   the platform reports its render pool unavailable in the plan
``pinned_control``     the project pins ``tint.strength``, so the editor declines to change it
=====================  ====================================================================

The pipeline's ``sampler.replicas`` (default 1) is the requested work: one output slot per
replica. ``sampler.seed`` is ``fixed:<n>`` (an explicit value, zero included) or ``random`` (a
draw the platform makes per replica and reports as realized). The seed policy keys that location
to ``<n>`` or ``"draw"``.

A search reaches ``run`` through the same domain steps as a directed run; ``evaluate`` exists so a
search can score and so a test can see that a directed run never asked for a score.

``apply_request``, ``prepare`` and ``run`` are provisional until the consumer comparison settles
the boundary. ``run`` verifies what the caller approved in ``config.domain`` before it submits.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from clo.adapters.base_adapter import PlatformFailure, claim_output_leaf
from clo.models.domain import (
    Blocker,
    DomainContext,
    DomainPreparation,
    ExecutionFacts,
    OutputSlot,
    PreparationContext,
    RealizedSeed,
    SeedPolicy,
    Submission,
    Work,
)
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput

PIPELINE = "workflow/pipeline.json"
BINDINGS = "workflow/bindings.json"
SEED_LOCATION = "sampler.seed"


def dump(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def render_bytes(pipeline: bytes, source: bytes) -> bytes:
    """The one rule that fixes every rendered byte: pipeline bytes plus input bytes."""
    return f"render {hashlib.sha256(pipeline + source).hexdigest()}\n".encode()


def _fault() -> str:
    return os.environ.get("REFERENCE_FAULT", "").partition("@")[0]


def _execution_fault(job_number: int) -> str:
    name, _, nth = os.environ.get("REFERENCE_FAULT", "").partition("@")
    return name if not nth or int(nth) == job_number else ""


def _declared_names(env: Mapping[str, str]) -> list[str]:
    return sorted(name for name in env if name.startswith("REF_"))


def _ledger() -> Path:
    return Path(os.environ["REFERENCE_LEDGER"])


def log_entry(entry: dict[str, object]) -> None:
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


def _seed(pipeline: dict[str, dict[str, dict[str, object]]]) -> SeedPolicy:
    _, _, value = str(pipeline["nodes"]["sampler"]["seed"]).partition(":")
    return {SEED_LOCATION: int(value) if value else "draw"}


def _replicas(pipeline: dict[str, dict[str, dict[str, object]]]) -> int:
    value = pipeline["nodes"]["sampler"].get("replicas", 1)
    assert isinstance(value, int)
    return value


def _realized(
    pipeline: dict[str, dict[str, dict[str, object]]], run_id: str | None, experiment_id: str | None
) -> list[RealizedSeed]:
    """One realized seed per replica and location: a literal as asked, a draw derived from the run
    and experiment so a repair of the same experiment draws the same."""
    asked = _seed(pipeline)[SEED_LOCATION]
    realized: list[RealizedSeed] = []
    for replica in range(_replicas(pipeline)):
        drawn = hashlib.sha256(f"{run_id}:{experiment_id}:{replica}".encode()).digest()[:4]
        number = int.from_bytes(drawn, "big") if asked == "draw" else asked
        realized.append(RealizedSeed(replica=replica, location=SEED_LOCATION, value=number))
    return realized


def _output_name(replica: int) -> str:
    return "out.txt" if replica == 0 else f"out-{replica}.txt"


def _inputs(candidate_dir: Path) -> dict[str, str]:
    bindings = json.loads((candidate_dir / BINDINGS).read_text())
    return {slot: path for slot, path in sorted(bindings.items()) if isinstance(path, str)}


def _load(directory: Path) -> dict[str, dict[str, dict[str, object]]]:
    document: dict[str, dict[str, dict[str, object]]] = json.loads(
        (directory / PIPELINE).read_text()
    )
    return document


def _at_base(candidate: Path, base_commit: str, path: str) -> dict[str, Any]:
    """``path`` as the selected base holds it, read with Git through the candidate checkout."""
    shown = subprocess.run(
        ["git", "-C", str(candidate), "show", f"{base_commit}:{path}"],
        capture_output=True,
        check=True,
    ).stdout
    document: dict[str, Any] = json.loads(shown)
    return document


def _targets(candidate: Path, base_commit: str | None) -> list[str]:
    """The effects the candidate has: each setting that differs from the base's, ``seed`` when the
    seed policy differs and ``inputs.<slot>`` when a binding differs. No base, no change."""
    if base_commit is None:
        return []
    now = _load(candidate)
    before = _at_base(candidate, base_commit, PIPELINE)
    settings, earlier = _flat_settings(now), _flat_settings(before)
    found = [key for key in settings.keys() | earlier.keys() if settings.get(key) != earlier.get(key)]
    if _seed(now) != _seed(before):
        found.append("seed")
    slots = _inputs(candidate)
    earlier_slots = {
        slot: path
        for slot, path in _at_base(candidate, base_commit, BINDINGS).items()
        if isinstance(path, str)
    }
    found += [
        f"inputs.{slot}"
        for slot in slots.keys() | earlier_slots.keys()
        if slots.get(slot) != earlier_slots.get(slot)
    ]
    return sorted(found)


def _domain_identity(candidate_dir: Path) -> str:
    content = (candidate_dir / PIPELINE).read_bytes() + b"\0" + (candidate_dir / BINDINGS).read_bytes()
    return hashlib.sha256(content).hexdigest()


def _verify_approval(context: DomainContext, candidate_dir: Path, project_dir: Path) -> None:
    """Refuse before submitting anything the caller did not approve."""
    for item in context.inputs:
        digest = hashlib.sha256((project_dir / item.path).read_bytes()).hexdigest()
        if digest != item.sha256:
            raise PlatformFailure(f"the approved input '{item.slot}' changed")
    if context.facts != {"domain_sha256": _domain_identity(candidate_dir)}:
        raise PlatformFailure("the candidate is not the one that was prepared")


class ReferenceAdapter:
    platform_config_schema = None
    platform_policy_schema = None

    def apply_request(self, request: dict[str, object], candidate_dir: Path) -> list[Blocker]:
        path = candidate_dir / PIPELINE
        pipeline = json.loads(path.read_text())
        changes = request["set"]
        assert isinstance(changes, dict)
        if _fault() == "pinned_control" and "tint.strength" in changes:
            return [Blocker(code="control_pinned", message="tint.strength is pinned and cannot change")]
        for dotted, value in changes.items():
            node, _, key = dotted.partition(".")
            pipeline["nodes"][node][key] = value
        path.write_text(dump(pipeline))
        if _fault() == "widen_scope":
            bindings = candidate_dir / BINDINGS
            document = json.loads(bindings.read_text())
            document["touched"] = True
            bindings.write_text(dump(document))
        return []

    def prepare(self, candidate_dir: Path, context: PreparationContext) -> DomainPreparation:
        digest = hashlib.sha256((candidate_dir / PIPELINE).read_bytes()).hexdigest()
        log_entry({"kind": "validate", "candidate": str(candidate_dir), "pipeline_sha256": digest})
        pipeline = _load(candidate_dir)
        blockers: list[Blocker] = []
        if _fault() == "resource_blocked":
            blockers.append(Blocker(code="resource_unavailable", message="render pool offline"))
        replicas = _replicas(pipeline)
        return DomainPreparation(
            blockers=blockers,
            inputs=_inputs(candidate_dir),
            targets=_targets(candidate_dir, context.base_commit),
            settings=_flat_settings(pipeline),
            seed=_seed(pipeline),
            expected_work=Work(submissions=1, replicas=replicas, outputs=replicas),
            facts={"domain_sha256": _domain_identity(candidate_dir)},
        )

    def run(
        self,
        plugin_dir: Path,
        manifest: object,  # noqa: ARG002 -- required by PlatformAdapter Protocol
        config: ExecutionConfig,
    ) -> RunnerOutput:
        project_dir = config.project_dir or plugin_dir
        if config.domain is not None:
            _verify_approval(config.domain, plugin_dir, project_dir)
        leaf = claim_output_leaf(config)
        if leaf is None:
            leaf = Path(tempfile.mkdtemp(prefix="standalone-", dir=_standalone_root(project_dir)))
        identities = [i for i in (config.run_id, config.experiment_id, config.attempt_id) if i]
        job_number = _jobs() + 1
        job = f"job-{job_number:04d}"
        fault = _execution_fault(job_number)
        pipeline_bytes = (plugin_dir / PIPELINE).read_bytes()
        pipeline = json.loads(pipeline_bytes)
        source = (project_dir / _inputs(plugin_dir)["source"]).read_bytes()
        realized = _realized(pipeline, config.run_id, config.experiment_id)
        log_entry(
            {
                "kind": "submit",
                "token": config.attempt_id,
                "job": job,
                "retained_at_submit": _retained(project_dir, plugin_dir, identities),
                "pipeline_sha256": hashlib.sha256(pipeline_bytes).hexdigest(),
                "source_sha256": hashlib.sha256(source).hexdigest(),
                "seeds": [seed.model_dump() for seed in realized],
                "env": _declared_names(config.env),
            }
        )
        if fault == "die_after_submit":
            os._exit(75)
        if fault == "raise_after_submit":
            raise RuntimeError("the render pool dropped the connection")
        rendered = render_bytes(pipeline_bytes, source)
        (leaf / "settings.json").write_text(dump(_flat_settings(pipeline)))
        (leaf / "trace.txt").write_text(f"{job} replica 0\n")
        failing = fault == "fail_with_partial"
        replicas = _replicas(pipeline)
        outputs: list[OutputSlot] = []
        for replica in range(replicas):
            path = leaf / _output_name(replica)
            gap = fault == "gap_in_last_output" and replica == replicas - 1
            if not gap:
                path.write_bytes(b"partial " + rendered[:12] if failing else rendered)
            outputs.append(
                OutputSlot(
                    slot=f"replica-{replica}",
                    replica=replica,
                    file=None if gap else path.relative_to(project_dir).as_posix(),
                )
            )
        names = [*(_output_name(r) for r in range(replicas)), "settings.json", "trace.txt"]
        facts = ExecutionFacts(
            outcome="failed" if failing else "succeeded",
            settings=_flat_settings(pipeline),
            seed=_seed(pipeline),
            submissions=[
                Submission(replica=replica, reference=job, state="accepted")
                for replica in range(replicas)
            ],
            seeds=realized,
            outputs=outputs,
            files=[
                (leaf / name).relative_to(project_dir).as_posix()
                for name in names
                if (leaf / name).exists()
            ],
        )
        return RunnerOutput(exit_code=1 if failing else 0, stdout="", stderr="", execution=facts)

    def prompt_fragment(self) -> str:
        return ""

    def check(self, _diff: str, _context: object) -> list[object]:
        return []

    def scaffold_check(
        self, _plugin_dir: Path, _manifest: object, _env: Mapping[str, str]
    ) -> list[object]:
        return []

    def has_comparable_output(self, _output: object) -> bool:
        return True

    def describe_runner_output(self, _output: object) -> str:
        return "the reference platform reported no usable output"

    def evaluate(
        self, _output: object, plugin_dir: Path, _manifest: object, config: ExecutionConfig
    ) -> EvaluationResult:
        """Score the pipeline the candidate holds: ``1 - tint.strength``. Never reads a file the
        execution wrote, so a score does not depend on how a driver located its output."""
        log_entry({"kind": "evaluate", "env": _declared_names(config.env)})
        strength = json.loads((plugin_dir / PIPELINE).read_text())["nodes"]["tint"]["strength"]
        return EvaluationResult(aggregate_metrics={"score": round(1.0 - float(strength), 4)})


def _standalone_root(project_dir: Path) -> Path:
    root = project_dir / "clo" / "output" / "standalone"
    root.mkdir(parents=True, exist_ok=True)
    return root
