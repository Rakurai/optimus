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
``edit_manifest``      the edit also adds the bindings file to the manifest's surface, a file
                       that no structural operation declares
``resource_blocked``   the platform reports its render pool unavailable in the plan
``pinned_control``     the project pins ``tint.strength``, so the editor declines to change it
``die_after_ack``      the job is in the ledger and the platform's own journal, then the process
                       ends before it can answer (a lost reply after a known job)
=====================  ====================================================================

``REFERENCE_EDITOR=drifts`` makes the editor unrepeatable and composes with any fault: each call
after the first adds 0.01 per earlier call to every number it sets. Every editor call is an
``edit`` entry in the ledger, so a test sees how often the editor really ran.

``REFERENCE_MEMBER`` selects what happens to the last member of a multi-member execution and
composes with any fault above. It never changes what a review or preparation reports, and it does
nothing when the execution has a single member:

=====================  ====================================================================
``runtime_failure``    the last replica was acknowledged, then failed at runtime
``rejected``           the platform refused the last replica's own submission: no job exists
                       (needs ``sampler.dispatch`` ``per_replica``)
``output_failed``      the last named output of the last replica has an explicit terminal
                       failure beside the files that were decoded (needs ``sampler.outputs`` 2)
``naked_gap``          the platform claims a partial batch, but the last slot has no file and
                       no explanation
``unknown_ack``        the platform claims a partial batch, but the last replica's
                       acknowledgement never arrived (needs ``sampler.dispatch`` ``per_replica``)
=====================  ====================================================================

Every member scenario reports the outcome ``partial``. ``REFERENCE_COMPARE=declines_partial``
makes the platform decline to compare a partial result, and ``REFERENCE_EVAL=no_metric`` makes its
evaluator report no metric. ``sampler.dispatch`` is ``batch`` (one job for every replica, the
default) or ``per_replica`` (one job each). ``sampler.outputs`` is the number of named outputs per
replica, 1 (the default) or 2 (``image`` and ``mask``).

Every execution journals into the output leaf it claimed, in ``.reference-journal.json``: first its
intent (the attempt identity), and the job reference only once the platform has acknowledged the
job. The platform keeps each job's result in its own store beside the ledger. ``recover`` reports a
journaled job from that store without a candidate checkout and never submits; each lookup it makes
is a ``lookup`` ledger entry. A lookup refuses a stored job that is not the one acknowledged to the
attempt and writes each file once: bytes identical to what the leaf holds are reused and different
bytes are refused, so overlapping or interrupted recoveries never replace retained evidence.
``bootstrap_foreign_platform`` makes ``bootstrap`` declare a platform other than the one it was
selected as. ``REFERENCE_FAULT`` also selects a recovery fault, only for ``recover``:

=====================  ====================================================================
``lookup_unreachable`` the platform cannot be reached for the lookup (raises)
``lookup_conflict``    the platform reports two different accepted jobs for the attempt
``lookup_foreign``     the report claims success and names a file outside the attempt's leaf
``lookup_incomplete``  the report claims success but one output slot has no file
``lookup_failed``      the job is known to have failed and left partial output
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
from clo.models.manifest import Manifest, SecretsConfig

REGISTERED_NAME = "reference"
"""The name this platform is installed under in the ``clo.platforms`` group."""
PIPELINE = "workflow/pipeline.json"
BINDINGS = "workflow/bindings.json"
DECLARATIONS = "workflow/inputs.json"
SEED_LOCATION = "sampler.seed"
JOURNAL = ".reference-journal.json"
ADDABLE = "workflow/extras/new.txt"
REMOVABLE = "workflow/extras/old.txt"
RUNTIME_REASON = "the sampler crashed on the last replica after its job was accepted"
REJECT_REASON = "the render pool refused the submission of the last replica"
OUTPUT_REASON = "the mask stage failed on the last output"
LABELS = ("image", "mask")

Slot = tuple[int, str, str | None, str | None]
"""One expected output: replica, slot name, file name (``None`` when there is none), reason."""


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


def _ledger_entries() -> list[dict[str, Any]]:
    ledger = _ledger()
    if not ledger.exists():
        return []
    return [json.loads(line) for line in ledger.read_text().splitlines()]


def _jobs() -> int:
    return sum(1 for entry in _ledger_entries() if entry["kind"] == "submit")


def _jobs_dir() -> Path:
    path = _ledger().parent / "platform-jobs"
    path.mkdir(exist_ok=True)
    return path


def _journal(leaf: Path, entry: dict[str, object]) -> None:
    (leaf / JOURNAL).write_text(json.dumps(entry, sort_keys=True) + "\n")


def _stored_job(job: object, token: str | None) -> dict[str, Any]:
    """The platform's record of ``job``, only when it is the job ``token`` was acknowledged.

    Every file name it holds must be a bare name other than the journal, so materializing it
    cannot reach outside the attempt's leaf or replace the journal.
    """
    try:
        record: dict[str, Any] = json.loads((_jobs_dir() / f"{job}.json").read_text())
    except (OSError, ValueError):
        raise PlatformFailure("the platform has no readable record of the journaled job") from None
    if record.get("job") != job or record.get("token") != token:
        raise PlatformFailure("the stored job belongs to another attempt")
    if any(Path(name).name != name or name == JOURNAL for name in record["files"]):
        raise PlatformFailure("the stored job names output outside the attempt's leaf")
    return record


def _write_once(leaf: Path, name: str, data: bytes) -> None:
    """Put ``data`` in ``leaf/name`` unless the file exists; identical bytes already there are reused.

    The file appears whole or not at all (a hard link of a finished temporary file), so
    overlapping recoveries never see or replace each other's half-written bytes. Different bytes
    already there are evidence and are refused, never overwritten.
    """
    descriptor, temporary = tempfile.mkstemp(dir=leaf, prefix=".incoming-")
    try:
        with os.fdopen(descriptor, "wb") as fh:
            fh.write(data)
        try:
            os.link(temporary, leaf / name)
        except FileExistsError:
            target = leaf / name
            if target.is_symlink() or not target.is_file() or target.read_bytes() != data:
                raise PlatformFailure(f"'{name}' already holds different content") from None
    finally:
        os.unlink(temporary)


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


def _outputs(pipeline: dict[str, dict[str, dict[str, object]]]) -> int:
    value = pipeline["nodes"]["sampler"].get("outputs", 1)
    assert isinstance(value, int)
    return value


def _per_replica(pipeline: dict[str, dict[str, dict[str, object]]]) -> bool:
    return pipeline["nodes"]["sampler"].get("dispatch", "batch") == "per_replica"


def _member() -> str:
    return os.environ.get("REFERENCE_MEMBER", "")


def _plan(pipeline: dict[str, dict[str, dict[str, object]]]) -> list[Slot]:
    """Every expected output with what the selected member scenario makes of it."""
    slots: list[Slot] = []
    for replica in range(_replicas(pipeline)):
        if _outputs(pipeline) == 1:
            slots.append((replica, f"replica-{replica}", _output_name(replica), None))
            continue
        for label in LABELS[: _outputs(pipeline)]:
            slots.append((replica, f"replica-{replica}.{label}", f"{label}-{replica}.txt", None))
    member = _member()
    last = slots[-1]
    if _replicas(pipeline) > 1 and member in ("runtime_failure", "rejected", "unknown_ack"):
        reason = REJECT_REASON if member == "rejected" else RUNTIME_REASON
        return [(r, s, None, reason) if r == last[0] else (r, s, n, f) for r, s, n, f in slots]
    if _outputs(pipeline) > 1 and member == "output_failed":
        return [*slots[:-1], (last[0], last[1], None, OUTPUT_REASON)]
    if len(slots) > 1 and member == "naked_gap":
        return [*slots[:-1], (last[0], last[1], None, None)]
    return slots


def _results(
    pipeline_bytes: bytes, source: bytes, job: str, failing: bool, slots: list[Slot], first: bool
) -> dict[str, bytes]:
    """The files one job produces for ``slots``; the first job also keeps the settings."""
    pipeline = json.loads(pipeline_bytes)
    rendered = render_bytes(pipeline_bytes, source)
    lead = min(replica for replica, _, _, _ in slots)
    contents = {"trace.txt" if first else f"trace-{lead}.txt": f"{job} replica {lead}\n".encode()}
    if first:
        contents["settings.json"] = dump(_flat_settings(pipeline)).encode()
    for _, _, name, _ in slots:
        if name is not None:
            contents[name] = b"partial " + rendered[:12] if failing else rendered
    return contents


def _store_job(
    job: str,
    token: str | None,
    state: str,
    contents: dict[str, bytes],
    slots: list[Slot],
    pipeline: dict[str, dict[str, dict[str, object]]],
    realized: list[RealizedSeed],
) -> None:
    """The platform's own record of a job, kept outside the project and readable by its reference."""
    record = {
        "job": job,
        "token": token,
        "state": state,
        "files": {name: data.hex() for name, data in contents.items()},
        "slots": slots,
        "settings": _flat_settings(pipeline),
        "seed": _seed(pipeline),
        "seeds": [seed.model_dump() for seed in realized],
    }
    (_jobs_dir() / f"{job}.json").write_text(json.dumps(record))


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

    def bootstrap(self, project_name: str) -> Manifest:
        """The platform's defaults for an empty project, in memory only. Writes nothing.

        ``bootstrap_foreign_platform`` makes it declare another platform than the registered one.
        """
        declared = "elsewhere" if _fault() == "bootstrap_foreign_platform" else REGISTERED_NAME
        return Manifest(
            id=project_name,
            name=project_name,
            platform=declared,
            secrets=SecretsConfig(optional=["REF_RUNNER_KEY"]),
        )

    def structural_paths(self) -> list[str]:
        """The files a structural operation may also write: input bindings and their declarations."""
        if _fault() == "malformed_structural_paths":
            return [1]  # type: ignore[list-item]
        return [BINDINGS, DECLARATIONS]

    def apply_request(self, request: dict[str, object], candidate_dir: Path) -> list[Blocker]:
        """Edit the candidate. ``set`` changes pipeline controls; ``files`` writes (text) or
        removes (``None``) other files. Every call is an ``edit`` ledger entry. Under
        ``REFERENCE_EDITOR=drifts`` each call after the first adds a little more to each number
        it sets, as an editor that is not repeatable would."""
        path = candidate_dir / PIPELINE
        pipeline = json.loads(path.read_text())
        changes = request.get("set", {})
        assert isinstance(changes, dict)
        bound = request.get("bind", {})
        assert isinstance(bound, dict)
        if bound:
            bindings = json.loads((candidate_dir / BINDINGS).read_text())
            bindings.update(bound)
            (candidate_dir / BINDINGS).write_text(dump(bindings))
            (candidate_dir / DECLARATIONS).write_text(dump({"slots": sorted(bindings)}))
        if _fault() == "edit_manifest":
            manifest_path = candidate_dir / "clo" / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["surface"].append({"id": "bindings", "kind": "json_config", "path": BINDINGS})
            manifest_path.write_text(dump(manifest))
        files = request.get("files", {})
        assert isinstance(files, dict)
        for name, text in files.items():
            if name != (ADDABLE if text is not None else REMOVABLE):
                raise PlatformFailure("the editor writes or removes only its fixed test files")
        earlier = sum(1 for e in _ledger_entries() if e["kind"] == "edit")
        log_entry({"kind": "edit", "request": request})
        drift = 0.01 * earlier if os.environ.get("REFERENCE_EDITOR") == "drifts" else 0.0
        if _fault() == "pinned_control" and "tint.strength" in changes:
            return [Blocker(code="control_pinned", message="tint.strength is pinned and cannot change")]
        for dotted, value in changes.items():
            node, _, key = dotted.partition(".")
            pipeline["nodes"][node][key] = round(value + drift, 4) if drift else value
        path.write_text(dump(pipeline))
        for name, text in files.items():
            if text is None:
                (candidate_dir / name).unlink()
            else:
                (candidate_dir / name).parent.mkdir(parents=True, exist_ok=True)
                (candidate_dir / name).write_text(text)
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
            expected_work=Work(
                submissions=replicas if _per_replica(pipeline) else 1,
                replicas=replicas,
                outputs=replicas * _outputs(pipeline),
            ),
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
        pipeline_bytes = (plugin_dir / PIPELINE).read_bytes()
        pipeline = json.loads(pipeline_bytes)
        replicas = _replicas(pipeline)
        fault = _execution_fault(_jobs() + 1)
        source = (project_dir / _inputs(plugin_dir)["source"]).read_bytes()
        realized = _realized(pipeline, config.run_id, config.experiment_id)
        retained = _retained(project_dir, plugin_dir, identities)
        failing = fault == "fail_with_partial"
        slots = _plan(pipeline)
        if fault == "gap_in_last_output":
            slots = [*slots[:-1], (slots[-1][0], slots[-1][1], None, None)]
        groups = [[r] for r in range(replicas)] if _per_replica(pipeline) else [list(range(replicas))]
        last, member = replicas - 1, _member() if replicas > 1 else ""
        _journal(leaf, {"token": config.attempt_id})
        receipts: list[Submission] = []
        contents: dict[str, bytes] = {}
        acknowledged: list[str] = []
        for index, group in enumerate(groups):
            if member == "rejected" and last in group:
                log_entry({"kind": "reject", "token": config.attempt_id, "replica": last})
                receipts.append(Submission(replica=last, reference=None, state="rejected"))
                continue
            job = f"job-{_jobs() + 1:04d}"
            log_entry(
                {
                    "kind": "submit",
                    "token": config.attempt_id,
                    "job": job,
                    "retained_at_submit": retained,
                    "pipeline_sha256": hashlib.sha256(pipeline_bytes).hexdigest(),
                    "source_sha256": hashlib.sha256(source).hexdigest(),
                    "seeds": [seed.model_dump() for seed in realized],
                    "env": _declared_names(config.env),
                }
            )
            mine = [slot for slot in slots if slot[0] in group]
            made = _results(pipeline_bytes, source, job, failing, mine, index == 0)
            state = "failed" if failing else "partial" if any(s[2] is None for s in mine) else "done"
            _store_job(job, config.attempt_id, state, made, mine, pipeline, realized)
            contents.update(made)
            if member == "unknown_ack" and last in group:
                receipts.append(Submission(replica=last, reference=None, state="unknown"))
                continue
            acknowledged.append(job)
            receipts += [Submission(replica=r, reference=job, state="accepted") for r in group]
        if fault == "die_after_submit":
            os._exit(75)
        if fault == "raise_after_submit":
            raise RuntimeError("the render pool dropped the connection")
        ack: dict[str, object] = (
            {"job": acknowledged[0]} if len(groups) == 1 else {"jobs": acknowledged}
        )
        _journal(leaf, {"token": config.attempt_id, **ack})
        if fault == "die_after_ack":
            os._exit(75)
        for name, data in contents.items():
            (leaf / name).write_bytes(data)
        outputs = [
            OutputSlot(
                slot=slot,
                replica=replica,
                file=None if name is None else (leaf / name).relative_to(project_dir).as_posix(),
                failure=reason,
            )
            for replica, slot, name, reason in slots
        ]
        claimed_success = fault == "gap_in_last_output" or all(o.file for o in outputs)
        facts = ExecutionFacts(
            outcome="failed" if failing else "succeeded" if claimed_success else "partial",
            settings=_flat_settings(pipeline),
            seed=_seed(pipeline),
            submissions=sorted(receipts, key=lambda receipt: receipt.replica),
            seeds=realized,
            outputs=outputs,
            files=[
                (leaf / name).relative_to(project_dir).as_posix()
                for name in [*contents, JOURNAL]
            ],
        )
        return RunnerOutput(exit_code=1 if failing else 0, stdout="", stderr="", execution=facts)

    def recover(self, _manifest: object, config: ExecutionConfig) -> RunnerOutput:
        """Report what the platform recorded for the attempt's journaled job.

        Needs no candidate checkout and submits nothing. A missing journal or one that belongs to
        another attempt is refused. A journal without a job reference means the acknowledgement
        never arrived, so the job cannot be established and the report stays uncertain.
        """
        assert config.output_dir is not None and config.project_dir is not None
        assert config.domain is not None
        leaf, project = config.output_dir, config.project_dir
        try:
            journal = json.loads((leaf / JOURNAL).read_text())
        except (OSError, ValueError):
            raise PlatformFailure("the attempt has no readable journal") from None
        if journal.get("token") != config.attempt_id:
            raise PlatformFailure("the journal belongs to another attempt")
        journaled = project_relative(leaf / JOURNAL, project)
        context = config.domain
        job = journal.get("job")
        if job is None:
            return RunnerOutput(
                exit_code=1,
                stdout="",
                stderr="",
                execution=ExecutionFacts(
                    outcome="uncertain",
                    settings=context.settings,
                    seed=context.seed,
                    submissions=[Submission(replica=0, reference=None, state="unknown")],
                    seeds=[],
                    outputs=[],
                    files=[journaled],
                ),
            )
        fault = _fault()
        log_entry(
            {"kind": "lookup", "job": job, "token": config.attempt_id, "env": sorted(config.env)}
        )
        if fault == "lookup_unreachable":
            raise PlatformFailure("the render pool is unreachable")
        record = _stored_job(job, config.attempt_id)
        failing = fault == "lookup_failed" or record["state"] == "failed"
        for name, hexed in record["files"].items():
            data = bytes.fromhex(hexed)
            if failing and name.startswith("out") and record["state"] != "failed":
                data = b"partial " + data[:12]
            _write_once(leaf, name, data)
        last = len(record["slots"]) - 1
        slots = [
            OutputSlot(
                slot=slot,
                replica=replica,
                file=None
                if name is None or (fault == "lookup_incomplete" and index == last)
                else project_relative(leaf / name, project),
                failure=reason,
            )
            for index, (replica, slot, name, reason) in enumerate(record["slots"])
        ]
        receipts = [
            Submission(replica=replica, reference=job, state="accepted")
            for replica in sorted({slot[0] for slot in record["slots"]})
        ]
        if fault == "lookup_conflict":
            receipts.append(Submission(replica=0, reference="job-9999", state="accepted"))
        files = [project_relative(leaf / name, project) for name in [*record["files"], JOURNAL]]
        if fault == "lookup_foreign":
            files.append("NOTES.md")
        facts = ExecutionFacts(
            outcome="failed" if failing else "partial" if record["state"] == "partial" else "succeeded",
            settings=record["settings"],
            seed=record["seed"],
            submissions=receipts,
            seeds=[RealizedSeed(**seed) for seed in record["seeds"]],
            outputs=slots,
            files=files,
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

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        """A partial result is comparable when it holds a decoded output, unless the platform
        declines to compare one. Everything else is as before."""
        facts = output.execution
        if facts is None or facts.outcome != "partial":
            return True
        declined = os.environ.get("REFERENCE_COMPARE") == "declines_partial"
        return not declined and any(slot.file for slot in facts.outputs)

    def describe_runner_output(self, _output: object) -> str:
        return "the reference platform reported no usable output"

    def evaluate(
        self, _output: object, plugin_dir: Path, _manifest: object, config: ExecutionConfig
    ) -> EvaluationResult:
        """Score the pipeline the candidate holds: ``1 - tint.strength``. Never reads a file the
        execution wrote, so a score does not depend on how a driver located its output."""
        log_entry({"kind": "evaluate", "env": _declared_names(config.env)})
        if os.environ.get("REFERENCE_EVAL") == "no_metric":
            return EvaluationResult(aggregate_metrics={})
        strength = json.loads((plugin_dir / PIPELINE).read_text())["nodes"]["tint"]["strength"]
        return EvaluationResult(aggregate_metrics={"score": round(1.0 - float(strength), 4)})


def project_relative(path: Path, project: Path) -> str:
    return path.relative_to(project).as_posix()


def _standalone_root(project_dir: Path) -> Path:
    root = project_dir / "clo" / "output" / "standalone"
    root.mkdir(parents=True, exist_ok=True)
    return root


PlainReferenceAdapter = type(
    "PlainReferenceAdapter",
    (),
    {
        name: member
        for name, member in vars(ReferenceAdapter).items()
        if name not in {"structural_paths", "__dict__", "__weakref__"}
    },
)
"""The reference platform without the optional ``structural_paths`` hook."""
