"""The domain steps a directed run, a search and standalone evaluation share.

A caller prepares a candidate through its platform, checks what the platform reports against its
own grant, then executes through ``PlatformAdapter.run``. The platform reports; the caller decides.
A caller's checks never depend on the platform's own validation, and no step here submits except
:func:`execute`, which calls ``run`` once.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

from clo.adapters.base import DomainPlatform, ExecutablePlatform, RecoverablePlatform
from clo.adapters.base_adapter import PlatformFailure, platform_call
from clo.core.secrets import scaffold_environment
from clo.models.domain import (
    Blocker,
    DomainContext,
    DomainPreparation,
    ExecutionFacts,
    FileEvidence,
    InputIdentity,
    Outcome,
    OutputSlot,
    PreparationContext,
    Submission,
    Work,
)
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest, SurfaceEntry

UNANSWERED = "The submission may have been accepted, so Optimus will not resubmit it."


def preparation_context(
    project: Path,
    base_commit: str | None,
    manifest: Manifest,
    platform_policy: dict[str, object] | None = None,
) -> PreparationContext:
    """What every driver gives ``prepare``: the original project, the selected base (``None`` when
    there is none, as standalone), the manifest, the selected policy's platform section when there
    is one and the declared scaffold values that are set. No runner, evaluator or optimizer value
    is included."""
    return PreparationContext(
        project_dir=project,
        base_commit=base_commit,
        manifest=manifest,
        platform_policy=platform_policy,
        env=scaffold_environment(manifest),
    )


def _prepared(
    platform: DomainPlatform, candidate_dir: Path, context: PreparationContext
) -> DomainPreparation:
    return DomainPreparation.model_validate(platform.prepare(candidate_dir, context))


def prepare(
    platform: DomainPlatform, candidate_dir: Path, context: PreparationContext
) -> DomainPreparation:
    """What the platform reports about ``candidate_dir``, validated where it enters.

    Any failure of the platform, a malformed report included, is a :class:`PlatformFailure` that
    holds only the exception's type name.
    """
    return platform_call(PlatformFailure, "preparer", _prepared, platform, candidate_dir, context)


def allowed_paths(surface: list[SurfaceEntry]) -> list[str]:
    return [e.path.rstrip("/") + "/" if e.directory else e.path for e in surface]


def in_scope(path: str, allowed: list[str]) -> bool:
    return any(path.startswith(a) if a.endswith("/") else path == a for a in allowed)


def outside_scope(paths: Iterable[str], allowed: list[str]) -> list[str]:
    """The paths a grant of ``allowed`` does not cover, whatever the platform thinks of them."""
    return [path for path in paths if not in_scope(path, allowed)]


def ungranted_targets(targets: Iterable[str], granted: Iterable[str]) -> list[str]:
    """The targets the platform named that ``granted`` does not list. Targets are opaque."""
    allowed = set(granted)
    return [target for target in targets if target not in allowed]


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def input_identities(
    project: Path, declared: dict[str, str]
) -> tuple[list[InputIdentity], list[Blocker]]:
    """Resolve each declared slot in ``project`` and digest its bytes as they are now."""
    root = project.resolve()
    inputs: list[InputIdentity] = []
    blockers: list[Blocker] = []
    for slot, rel in sorted(declared.items()):
        path = (root / rel).resolve()
        if root not in path.parents:
            message = f"Input '{slot}' ({rel}) is not inside the project"
            blockers.append(Blocker(code="INPUT_OUTSIDE_PROJECT", message=message))
        elif not path.is_file():
            message = f"Input '{slot}' ({rel}) is missing"
            blockers.append(Blocker(code="INPUT_MISSING", message=message))
        else:
            inputs.append(InputIdentity(slot=slot, path=rel, sha256=file_sha256(path)))
    return inputs, blockers


def changed_inputs(live: list[InputIdentity], granted: dict[str, str]) -> list[str]:
    now = {i.slot: i.sha256 for i in live}
    return sorted(slot for slot in now.keys() | granted.keys() if now.get(slot) != granted.get(slot))


def retained_files(
    root: Path, leaf: Path | None, reported: list[str]
) -> tuple[list[FileEvidence], int]:
    """Every file in the attempt's output ``leaf`` plus every reported one, digested as found now.

    Paths are relative to ``root``, which may be an output root outside the project. Without a
    ``leaf`` the platform owns where its evidence lives and only reported files are retained.
    Returns the evidence and how many reported paths lie outside the leaf (outside ``root`` when
    there is none). Those are not followed: only what the attempt itself claimed can be retained.
    """
    base = root.resolve()
    inside = leaf.resolve() if leaf is not None else base
    paths = {
        p.relative_to(base).as_posix()
        for p in (inside.rglob("*") if leaf is not None and inside.is_dir() else [])
        if p.is_file() and not p.is_symlink()
    }
    outside = 0
    for rel in reported:
        target = (base / rel).resolve()
        if inside in target.parents:
            paths.add(target.relative_to(base).as_posix())
        else:
            outside += 1
    evidence: list[FileEvidence] = []
    for rel in sorted(paths):
        present = (base / rel).is_file()
        evidence.append(
            FileEvidence(
                path=rel,
                sha256=file_sha256(base / rel) if present else None,
                status="verified" if present else "missing",
            )
        )
    return evidence, outside


def media_status(project: Path, evidence: FileEvidence) -> FileEvidence:
    """``evidence`` against the file as it is now, never following a link or leaving the project.

    A path with a link anywhere along it, or that is not a regular file, is not the recorded
    file and reads as changed without being opened. A path that is absent or lies outside the
    project reads as missing.
    """
    if evidence.sha256 is None:
        return evidence
    rel = PurePosixPath(evidence.path)
    if rel.is_absolute() or ".." in rel.parts:
        return evidence.model_copy(update={"status": "missing"})
    current = project
    mode = 0
    for part in rel.parts:
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return evidence.model_copy(update={"status": "missing"})
        if stat.S_ISLNK(mode):
            return evidence.model_copy(update={"status": "changed"})
    intact = stat.S_ISREG(mode) and file_sha256(current) == evidence.sha256
    return evidence.model_copy(update={"status": "verified" if intact else "changed"})


@dataclass(frozen=True)
class Executed:
    """How one execution ended, from the platform's report and the files its attempt left.

    ``output`` is the platform's whole report, kept so a caller can evaluate it independently of
    its facts. ``facts`` is whatever valid report the platform gave and is kept even when the
    outcome is not its own claim.
    """

    outcome: Outcome
    detail: str | None
    output: RunnerOutput | None
    facts: ExecutionFacts | None
    files: list[FileEvidence]


_MAX_REFERENCE = 200


def _valid_reference(reference: str | None) -> bool:
    return (
        reference is not None
        and 0 < len(reference) <= _MAX_REFERENCE
        and reference == reference.strip()
        and reference.isprintable()
    )


def _unreliable_receipts(receipts: list[Submission], limits: Work, mixed: bool) -> str | None:
    """Why the receipts cannot be believed, or ``None``. Any problem means a job may exist that
    nothing identifies, so the outcome is ``uncertain`` whatever the platform claims.

    Only an explicit ``partial`` report or a failure that stopped the batch (see
    :func:`_is_stop`) may mix accepted and rejected receipts, which ``mixed`` says. A rejection is
    then a known refusal that has no job reference, and it counts against the authorized
    submissions beside each distinct accepted job."""
    replicas = [r.replica for r in receipts]
    states = {r.state for r in receipts}
    accepted = [r for r in receipts if r.state == "accepted"]
    rejected = [r for r in receipts if r.state == "rejected"]
    submitted = len({r.reference for r in accepted}) + (len(rejected) if mixed else 0)
    problems = [
        ("unknown" in states, "The platform did not acknowledge a submission"),
        (
            {"accepted", "rejected"} <= states and not mixed,
            "The platform acknowledged some submissions and rejected others",
        ),
        (
            mixed and any(r.reference is not None for r in rejected),
            "The platform reported a job reference for a rejected submission",
        ),
        (
            submitted > limits.submissions or any(not 0 <= n < limits.replicas for n in replicas),
            f"The platform reported submissions beyond the {limits.submissions} authorized",
        ),
        (len(set(replicas)) != len(replicas), "The platform reported two receipts for one replica"),
        (
            not all(_valid_reference(r.reference) for r in accepted),
            "The platform acknowledged a submission without a valid job identity",
        ),
    ]
    return next((message for found, message in problems if found), None)


def _missing_receipts(receipts: list[Submission], limits: Work, claim: str) -> str | None:
    missing = sorted(set(range(limits.replicas)) - {r.replica for r in receipts})
    if missing:
        return f"The platform reported {claim} without a receipt for replica(s) " + ", ".join(
            map(str, missing)
        )
    return None


def _job_without_output(facts: ExecutionFacts, limits: Work, claim: str) -> str | None:
    """A settled output batch needs terminal evidence from each distinct accepted job: a slot,
    with a file or a failure, on a replica that job covers. An acknowledgement alone does not
    settle the job, so the outcome stays uncertain. Planned work with no output slots has none
    to report, so only it is exempt."""
    if limits.outputs == 0:
        return None
    reported = {o.replica for o in facts.outputs}
    silent = sorted(
        {r.reference for r in facts.submissions if r.state == "accepted" and r.reference}
        - {
            r.reference
            for r in facts.submissions
            if r.state == "accepted" and r.replica in reported
        }
    )
    if silent:
        return f"The platform reported {claim} without an output slot for job(s) " + ", ".join(
            silent
        )
    return None


def _output_after_rejection(facts: ExecutionFacts) -> str | None:
    """A file for a replica whose submission was rejected means work happened that no receipt
    identifies, so a partial report that carries one cannot be believed."""
    refused = {r.replica for r in facts.submissions if r.state == "rejected"}
    if any(o.file is not None for o in facts.outputs if o.replica in refused):
        return "The platform reported output for a replica whose submission it rejected"
    return None


def _failure(slot: OutputSlot) -> str | None:
    """The platform's explanation for a missing output. A blank one explains nothing."""
    return (slot.failure or "").strip() or None


def _is_stop(facts: ExecutionFacts) -> bool:
    """A failure report whose receipts hold both an accepted and a rejected submission: the
    claim that a rejection stopped the batch after work was accepted."""
    states = {r.state for r in facts.submissions}
    return facts.outcome == "failed" and {"accepted", "rejected"} <= states


def _unestablished_stop(facts: ExecutionFacts, limits: Work, present: set[str]) -> str | None:
    """Why a stopped batch is not a known one, or ``None``. Every accepted job needs terminal
    evidence, no output may come from a replica without an accepted receipt, and each slot with
    no verified file, like each such replica, needs the platform's own terminal explanation. A
    replica never submitted has no receipt and needs none."""
    accepted = {r.replica for r in facts.submissions if r.state == "accepted"}
    unexplained = [o.slot for o in facts.outputs if o.file not in present and _failure(o) is None]
    explained = {o.replica for o in facts.outputs if _failure(o) is not None}
    unsent = sorted(set(range(limits.replicas)) - accepted - explained)
    if any(o.file is not None for o in facts.outputs if o.replica not in accepted):
        return "The platform reported output for a replica without an accepted submission"
    if unexplained:
        return "The platform left these output slots with no file and no failure: " + ", ".join(
            unexplained
        )
    if unsent:
        return "The platform gave no failed output for replica(s) " + ", ".join(map(str, unsent))
    return _job_without_output(facts, limits, "a stopped batch")


def typed_json(document: object) -> str:
    """``document`` as JSON data, in which ``true``, ``1`` and ``1.0`` are three different values."""
    return json.dumps(document, sort_keys=True)


def _unrealized_seeds(facts: ExecutionFacts, context: DomainContext, claim: str) -> str | None:
    """Why the realized seeds are not the policy's, or ``None``. Each replica, a rejected one
    included, must report each declared location once: a literal exactly, a draw as any integer."""
    expected = {(r, location) for r in range(context.limits.replicas) for location in context.seed}
    reported = Counter((s.replica, s.location) for s in facts.seeds)
    if reported.keys() != expected or any(n > 1 for n in reported.values()):
        return f"The platform reported {claim} without one realized seed per replica and location"
    for seed in facts.seeds:
        if context.seed[seed.location] not in ("draw", seed.value):
            return f"The platform reported {claim} with another value for fixed seed {seed.location}"
    return None


def _unsettled_batch(facts: ExecutionFacts, present: set[str]) -> str | None:
    """Why a ``partial`` claim is not one, or ``None``. A partial batch has at least one verified
    output file, and every other slot, a refused replica's included, has a terminal failure."""
    gaps = [o.slot for o in facts.outputs if o.file not in present and _failure(o) is None]
    if gaps:
        return "The platform left these output slots with no file and no failure: " + ", ".join(gaps)
    if not any(o.file in present for o in facts.outputs):
        return "The platform reported a partial batch with no output file to compare"
    failed = {o.replica for o in facts.outputs if _failure(o) is not None}
    if not failed:
        return "The platform reported a partial batch in which no output failed"
    refused = {r.replica for r in facts.submissions if r.state == "rejected"}
    if refused - failed:
        return "The platform rejected a replica without reporting a failed output for it"
    return None


def _unfaithful_report(facts: ExecutionFacts, context: DomainContext, claim: str) -> str | None:
    """Why a report of ``claim`` departs from what was reviewed and authorized, or ``None``: the
    settings, the realized seeds and the shape of the output slots."""
    if typed_json(facts.settings) != typed_json(context.settings) or facts.seed != context.seed:
        return f"The platform reported {claim} with settings other than the reviewed ones"
    if unrealized := _unrealized_seeds(facts, context, claim):
        return unrealized
    slots = [(o.replica, o.slot) for o in facts.outputs]
    if (
        len(slots) != context.limits.outputs
        or len(set(slots)) != len(slots)
        or any(not 0 <= replica < context.limits.replicas for replica, _ in slots)
    ):
        return (
            f"The platform reported {claim} with {len(slots)} output slot(s) "
            f"where {context.limits.outputs} distinct ones on the {context.limits.replicas} "
            "authorized replica(s) were authorized"
        )
    return None


def _contradiction(
    facts: ExecutionFacts, context: DomainContext, files: list[FileEvidence]
) -> str | None:
    partial = facts.outcome == "partial"
    claim = "a partial batch" if partial else "success"
    if not partial and any(r.state == "rejected" for r in facts.submissions):
        return "The platform reported success although it rejected a submission"
    if unfaithful := _unfaithful_report(facts, context, claim):
        return unfaithful
    for slot in facts.outputs:
        if slot.file is not None and _failure(slot) is not None:
            return f"The platform reported output slot {slot.slot} with both a file and a failure"
    present = {f.path for f in files if f.status == "verified"}
    if partial:
        return _unsettled_batch(facts, present)
    gaps = [o.slot for o in facts.outputs if o.file not in present]
    if gaps:
        return "The platform reported success but these output slots have no file: " + ", ".join(gaps)
    return None


def _settle(
    facts: ExecutionFacts | None,
    context: DomainContext,
    files: list[FileEvidence],
    outside: int,
    relocated: bool,
    reason: str,
) -> tuple[Outcome, str | None]:
    """An unreliable receipt set, or the platform's own uncertainty, is ``uncertain``: a retry
    could duplicate work. A failure the platform reports with a clear receipt set, or none because
    it never submitted, is ``failed``, and so is a success or partial claim a clear receipt set
    contradicts. A ``partial`` claim settles as such only when it passes every check a success
    does and also names a failure for each missing output beside at least one verified file. A
    failure that mixes accepted and rejected receipts stays ``failed`` only as a known stop, whose
    jobs, rejections and unsent replicas are all explained; otherwise it is ``uncertain``."""
    if facts is None:
        return "uncertain", f"The platform did not report a result ({reason}). {UNANSWERED}"
    present = {f.path for f in files if f.status == "verified"}
    if problem := _receipt_problem(facts, context.limits, present):
        return "uncertain", f"{problem}. {UNANSWERED}"
    if misplaced := _misplaced(outside, relocated):
        return "failed", misplaced
    if facts.outcome == "failed":
        return "failed", None
    if contradiction := _contradiction(facts, context, files):
        return "failed", contradiction
    return ("partial", None) if facts.outcome == "partial" else ("succeeded", None)


def _receipt_problem(facts: ExecutionFacts, limits: Work, present: set[str]) -> str | None:
    """Why the receipts and the platform's own claim leave the submissions unestablished."""
    stop = _is_stop(facts)
    problem = _unreliable_receipts(facts.submissions, limits, facts.outcome == "partial" or stop)
    if problem:
        return problem
    if facts.outcome == "uncertain":
        return "The platform could not establish how a submitted job ended"
    if stop:
        return _unestablished_stop(facts, limits, present)
    if facts.outcome == "succeeded":
        return _missing_receipts(facts.submissions, limits, "success") or _job_without_output(
            facts, limits, "success"
        )
    if facts.outcome == "partial":
        return (
            _missing_receipts(facts.submissions, limits, "a partial batch")
            or _output_after_rejection(facts)
            or _job_without_output(facts, limits, "a partial batch")
        )
    return None


def _misplaced(outside: int, relocated: bool) -> str | None:
    if relocated:
        return "The platform named its own output location where Optimus assigned one"
    if outside:
        return f"The platform reported {outside} file(s) outside its output location"
    return None


def execute(
    root: Path,
    leaf: Path | None,
    platform: ExecutablePlatform,
    plugin_dir: Path,
    manifest: Manifest,
    config: ExecutionConfig,
    context: DomainContext,
) -> Executed:
    """Run the prepared candidate once through ``platform.run`` and settle how it ended.

    The platform receives a deep copy of ``context`` in ``config.domain`` and nothing else of the
    caller's approval, so nothing it does to that copy changes the approval. Its report is believed only where it is consistent with its own receipts, the
    output slots, the reviewed settings and the authorized work. A raised exception, a report
    that is not a :class:`RunnerOutput` with execution facts and a lost reply all end
    ``uncertain``; none of them is retried. Whatever the attempt's ``leaf`` holds is kept, or only
    the files the platform reports under ``root`` when it owns its output location, or under its
    own ``standalone_root`` when it names one. A report that names one where ``leaf`` is assigned
    fails: only a standalone execution may choose its location.
    :class:`OutputClaimError` propagates: nothing was submitted.
    """
    reason = ""
    output: object = None
    try:
        output = platform_call(
            PlatformFailure,
            "runner",
            platform.run,
            plugin_dir,
            manifest,
            config.model_copy(update={"domain": context.model_copy(deep=True)}),
        )
    except PlatformFailure as exc:
        reason = exc.message
    return _concluded(root, leaf, output, reason, context)


def _concluded(
    root: Path, leaf: Path | None, output: object, reason: str, context: DomainContext
) -> Executed:
    report = output if isinstance(output, RunnerOutput) else None
    facts = report.execution if report else None
    if facts is None and not reason:
        reason = "its report was not a valid execution result"
    slots = [o.file for o in facts.outputs if o.file] if facts else []
    reported = list(dict.fromkeys([*facts.files, *slots])) if facts else []
    chosen = facts.standalone_root if facts else None
    files, outside = retained_files(chosen if chosen and leaf is None else root, leaf, reported)
    outcome, detail = _settle(facts, context, files, outside, bool(chosen and leaf), reason)
    return Executed(outcome=outcome, detail=detail, output=report, facts=facts, files=files)


def recover(
    root: Path,
    leaf: Path,
    platform: RecoverablePlatform,
    manifest: Manifest,
    config: ExecutionConfig,
    context: DomainContext,
) -> Executed:
    """Ask the platform what it recorded for the attempt that claimed ``leaf`` and settle it as
    :func:`execute` settles a run, with the same receipt, slot and file checks. Submits nothing.

    Unlike a run, a failed lookup is not an outcome: the platform's refusal, an exception or a
    report that is not an execution result raises :class:`PlatformFailure`, so the attempt keeps
    what it already recorded.
    """
    output = platform_call(
        PlatformFailure,
        "recoverer",
        platform.recover,
        manifest,
        config.model_copy(update={"domain": context.model_copy(deep=True)}),
    )
    if not isinstance(output, RunnerOutput) or output.execution is None:
        raise PlatformFailure("the recoverer's report was not a valid execution result")
    return _concluded(root, leaf, output, "", context)


@runtime_checkable
class DomainExecutor(DomainPlatform, ExecutablePlatform, Protocol):
    """A platform that can both prepare a candidate and execute it."""


class Refused(Exception):  # noqa: N818 -- a refusal, not an error: nothing was submitted
    """The caller's own checks refused a standalone execution before anything was submitted."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def surface_digest(project: Path, surface: list[SurfaceEntry]) -> str:
    """Identifies the working files of ``surface`` as they are now, with no Git involved."""
    root = project.resolve()
    digest = hashlib.sha256()
    for entry in sorted(surface, key=lambda e: e.path):
        found = (root / entry.path).rglob("*") if entry.directory else [root / entry.path]
        for path in sorted(p for p in found if p.is_file()):
            digest.update(f"{path.relative_to(root).as_posix()}\0{file_sha256(path)}\n".encode())
    return digest.hexdigest()


def run_standalone(
    platform: DomainExecutor, project: Path, manifest: Manifest, config: ExecutionConfig
) -> Executed:
    """Prepare the working files of ``project`` and execute them once, with no base to compare.

    The platform's preparation, the project's input bytes and the declared work are checked as for
    any other caller, and nothing is submitted when a blocker or an effect remains: with no base
    there is no change, so a platform that names a target is refused. What the platform prepared is
    what it receives to execute, and what it reports is settled by :func:`execute`.
    """
    prepared = prepare(platform, project, preparation_context(project, None, manifest))
    inputs, input_blockers = input_identities(project, prepared.inputs)
    blockers = [*input_blockers, *prepared.blockers]
    if blockers:
        raise Refused("BLOCKED", "; ".join(f"[{b.code}] {b.message}" for b in blockers))
    effects = ungranted_targets(prepared.targets, [])
    if effects:
        raise Refused(
            "TARGET_NOT_GRANTED",
            "Standalone evaluation has no change, but the platform named: " + ", ".join(effects),
        )
    context = DomainContext(
        base_commit=None,
        candidate_digest=surface_digest(project, manifest.surface),
        inputs=inputs,
        targets=prepared.targets,
        settings=prepared.settings,
        seed=prepared.seed,
        facts=prepared.facts,
        limits=prepared.expected_work,
    )
    return execute(project, None, platform, project, manifest, config, context)
