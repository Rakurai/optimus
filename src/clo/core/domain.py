"""The domain steps a directed run, a search and standalone evaluation share.

A caller prepares a candidate through its platform, checks what the platform reports against its
own grant, then executes through ``PlatformAdapter.run``. The platform reports; the caller decides.
A caller's checks never depend on the platform's own validation, and no step here submits except
:func:`execute`, which calls ``run`` once.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from clo.adapters.base import DomainPlatform, ExecutablePlatform
from clo.adapters.base_adapter import PlatformFailure, platform_call
from clo.models.domain import (
    Blocker,
    DomainContext,
    DomainPreparation,
    ExecutionFacts,
    FileEvidence,
    InputIdentity,
    Outcome,
    Submission,
)
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest, SurfaceEntry

UNANSWERED = "The submission may have been accepted, so Optimus will not resubmit it."


def _prepared(
    platform: DomainPlatform, candidate_dir: Path, base_dir: Path | None
) -> DomainPreparation:
    return DomainPreparation.model_validate(platform.prepare(candidate_dir, base_dir))


def prepare(
    platform: DomainPlatform, candidate_dir: Path, base_dir: Path | None
) -> DomainPreparation:
    """What the platform reports about ``candidate_dir``, validated where it enters.

    Any failure of the platform, a malformed report included, is a :class:`PlatformFailure` that
    holds only the exception's type name.
    """
    return platform_call(PlatformFailure, "preparer", _prepared, platform, candidate_dir, base_dir)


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


def retained_files(project: Path, leaf: Path, reported: list[str]) -> tuple[list[FileEvidence], int]:
    """Every file in the attempt's output leaf plus every reported one, digested as found now.

    Returns the evidence and how many reported paths lie outside the leaf. Those are not
    followed: only what the attempt itself claimed can be retained for it.
    """
    root = project.resolve()
    inside = leaf.resolve()
    paths = {
        p.relative_to(root).as_posix()
        for p in (inside.rglob("*") if inside.is_dir() else [])
        if p.is_file() and not p.is_symlink()
    }
    outside = 0
    for rel in reported:
        target = (root / rel).resolve()
        if inside in target.parents:
            paths.add(target.relative_to(root).as_posix())
        else:
            outside += 1
    evidence: list[FileEvidence] = []
    for rel in sorted(paths):
        present = (root / rel).is_file()
        evidence.append(
            FileEvidence(
                path=rel,
                sha256=file_sha256(root / rel) if present else None,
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

    ``facts`` is whatever valid report the platform gave and is kept even when the outcome is not
    its own claim.
    """

    outcome: Outcome
    detail: str | None
    facts: ExecutionFacts | None
    files: list[FileEvidence]


def _receipt_problem(receipts: list[Submission], authorized: int) -> str | None:
    if not receipts:
        return "The platform reported no submission receipt"
    if any(r.state == "unknown" for r in receipts):
        return "The platform did not acknowledge a submission"
    if len(receipts) > authorized:
        return f"The platform reported {len(receipts)} submissions where {authorized} were authorized"
    return None


def _contradiction(
    facts: ExecutionFacts, context: DomainContext, files: list[FileEvidence]
) -> str | None:
    if facts.settings != context.settings:
        return "The platform reported success with settings other than the reviewed ones"
    if any(r.state == "rejected" for r in facts.submissions):
        return "The platform reported success although it rejected a submission"
    if len(facts.outputs) != context.limits.outputs:
        return (
            f"The platform reported success with {len(facts.outputs)} output slot(s) "
            f"where {context.limits.outputs} were authorized"
        )
    present = {f.path for f in files if f.status == "verified"}
    gaps = [o.slot for o in facts.outputs if o.file not in present]
    if gaps:
        return "The platform reported success but these output slots have no file: " + ", ".join(gaps)
    return None


def _settle(
    facts: ExecutionFacts | None,
    context: DomainContext,
    files: list[FileEvidence],
    outside: int,
    reason: str,
) -> tuple[Outcome, str | None]:
    """An unreliable or incomplete receipt set is ``uncertain``: a retry could duplicate work.
    A clear receipt set that contradicts a success claim is ``failed``."""
    if facts is None:
        return "uncertain", f"The platform did not report a result ({reason}). {UNANSWERED}"
    problem = _receipt_problem(facts.submissions, context.limits.submissions)
    if problem:
        return "uncertain", f"{problem}. {UNANSWERED}"
    if outside:
        return "failed", f"The platform reported {outside} file(s) outside its output location"
    if facts.outcome == "failed":
        return "failed", None
    contradiction = _contradiction(facts, context, files)
    return ("failed", contradiction) if contradiction else ("succeeded", None)


def execute(
    project: Path,
    leaf: Path,
    platform: ExecutablePlatform,
    plugin_dir: Path,
    manifest: Manifest,
    config: ExecutionConfig,
    context: DomainContext,
) -> Executed:
    """Run the prepared candidate once through ``platform.run`` and settle how it ended.

    The platform receives ``context`` in ``config.domain`` and nothing else of the caller's
    approval. Its report is believed only where it is consistent with its own receipts, the
    output slots, the reviewed settings and the authorized work. A raised exception, a report
    that is not a :class:`RunnerOutput` with execution facts and a lost reply all end
    ``uncertain``; none of them is retried. Whatever the attempt's ``leaf`` holds is kept.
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
            config.model_copy(update={"domain": context}),
        )
    except PlatformFailure as exc:
        reason = exc.message
    facts = output.execution if isinstance(output, RunnerOutput) else None
    if facts is None and not reason:
        reason = "its report was not a valid execution result"
    slots = [o.file for o in facts.outputs if o.file] if facts else []
    reported = list(dict.fromkeys([*facts.files, *slots])) if facts else []
    files, outside = retained_files(project, leaf, reported)
    outcome, detail = _settle(facts, context, files, outside, reason)
    return Executed(outcome=outcome, detail=detail, facts=facts, files=files)
