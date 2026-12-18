"""Review one exact change on an older base, then authorize and run it once.

``prepared`` is the part both share: it re-creates the candidate from the base commit in
temporary storage, asks the platform to validate and plan it, and identifies the candidate by
content, so ``run`` can check that the candidate it executes is the one that was reviewed and
granted. ``review`` assembles what an operator weighs. ``run`` re-derives the same review,
checks it against the grant, retains the identities in Git and only then dispatches.

A directed iteration lives on its own branch ``clo/directed/<iteration id>``, outside the
search branches. Its tip holds ``iteration.json``; an earlier commit records the claim made
before dispatch.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NoReturn

import pydantic

from clo.adapters.base import DirectedExecutor, DirectedPlatform, PlatformAdapter
from clo.adapters.base_adapter import OutputClaimError, PlatformFailure, platform_call
from clo.core import git_ops
from clo.core.plugin_context import PluginContext, PluginPaths
from clo.core.secrets import SecretsError, check_declarations, policy_optimizer, runner_environment
from clo.models.directed import (
    Attempt,
    BaseRevision,
    Blocker,
    Difference,
    DirectedReview,
    FileChange,
    FileEvidence,
    Grant,
    InputIdentity,
    Iteration,
    IterationSummary,
    PlatformExecution,
    PlatformPlan,
    ProtectedFile,
    Resources,
    Scope,
)
from clo.models.evaluation import ExecutionConfig
from clo.models.manifest import Manifest, SurfaceEntry

AdapterLoader = Callable[[Manifest], PlatformAdapter]

_OPERATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ITERATION_ID = re.compile(r"iter-[0-9a-f]{16}")
_RECORD = "iteration.json"


class DirectedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Candidate:
    """The base with the requested change applied, valid only inside ``prepared``."""

    directory: Path
    manifest: Manifest
    platform: DirectedPlatform
    base_commit: str
    base_digests: dict[str, str]
    changes: list[FileChange]
    diff: str
    digest: str
    """Identifies the actual content: the base commit and each changed file's resulting bytes."""


@dataclass(frozen=True)
class Prepared:
    candidate: Candidate
    problems: list[Blocker]
    plan: PlatformPlan


def _content_digest(path: Path) -> str | None:
    if path.is_symlink():
        return hashlib.sha256(os.readlink(path).encode()).hexdigest()
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return None


def _candidate_digest(base_commit: str, changes: list[FileChange]) -> str:
    payload = {
        "base": base_commit,
        "files": [[c.path, c.change, c.after_sha256] for c in changes],
    }
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _describe(
    base: str, base_digests: dict[str, str], directory: Path
) -> tuple[list[FileChange], str, str]:
    kinds, diff = git_ops.candidate_changes(base, cwd=directory)
    changes = [
        FileChange(
            path=path,
            change=kinds[path],
            before_sha256=base_digests.get(path),
            after_sha256=_content_digest(directory / path),
        )
        for path in sorted(kinds)
    ]
    return changes, diff, _candidate_digest(base, changes)


def _validation_blockers(platform: DirectedPlatform, directory: Path) -> list[Blocker]:
    return [Blocker.model_validate(item) for item in platform.validate_candidate(directory)]


def _plan(platform: DirectedPlatform, directory: Path) -> PlatformPlan:
    return PlatformPlan.model_validate(platform.plan_execution(directory))


@contextmanager
def prepared(
    project: Path, base_rev: str, request: dict[str, object], load: AdapterLoader
) -> Iterator[Prepared]:
    """Apply ``request`` to a fresh checkout of ``base_rev``, validate and plan the result.

    The candidate is described after the edit and again after the platform has validated and
    planned it; a platform that altered the files while doing so is refused, so the content that
    was checked is the content that is held. The checkout is removed on exit. The project's
    checkout, refs and ignored files are untouched.
    """
    base = git_ops.resolve_commit(base_rev, cwd=project)
    if base is None:
        raise DirectedError("BASE_NOT_FOUND", f"No commit named '{base_rev}' in the project")
    with git_ops.detached_worktree(project, base) as directory:
        manifest = PluginContext.load_manifest_only(directory).manifest
        platform = load(manifest)
        if not isinstance(platform, DirectedPlatform):
            raise DirectedError(
                "DIRECTED_UNSUPPORTED",
                f"The platform of '{manifest.id}' does not offer directed execution",
            )
        platform_call(PlatformFailure, "editor", platform.apply_request, request, directory)
        base_digests = git_ops.committed_file_digests(base, cwd=project)
        changes, diff, digest = _describe(base, base_digests, directory)
        problems = platform_call(
            PlatformFailure, "validator", _validation_blockers, platform, directory
        )
        plan = platform_call(PlatformFailure, "planner", _plan, platform, directory)
        if _describe(base, base_digests, directory)[2] != digest:
            raise DirectedError(
                "CANDIDATE_ALTERED", "The platform changed the candidate while checking it"
            )
        candidate = Candidate(
            directory=directory,
            manifest=manifest,
            platform=platform,
            base_commit=base,
            base_digests=base_digests,
            changes=changes,
            diff=diff,
            digest=digest,
        )
        yield Prepared(candidate=candidate, problems=problems, plan=plan)


def _allowed_paths(surface: list[SurfaceEntry]) -> list[str]:
    return [e.path.rstrip("/") + "/" if e.directory else e.path for e in surface]


def _in_scope(path: str, allowed: list[str]) -> bool:
    return any(path.startswith(a) if a.endswith("/") else path == a for a in allowed)


def _input_identities(
    project: Path, declared: dict[str, str]
) -> tuple[list[InputIdentity], list[Blocker]]:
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
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            inputs.append(InputIdentity(slot=slot, path=rel, sha256=digest))
    return inputs, blockers


def _review_of(
    project: Path, head: str, requested_base: str, request: dict[str, object], prep: Prepared
) -> DirectedReview:
    candidate, plan = prep.candidate, prep.plan
    allowed = _allowed_paths(candidate.manifest.surface)
    outside = [c.path for c in candidate.changes if not _in_scope(c.path, allowed)]
    inputs, input_blockers = _input_identities(project, plan.inputs)
    blockers = [*prep.problems]
    if outside:
        blockers.append(
            Blocker(
                code="OUT_OF_SCOPE",
                message="The candidate changes files outside the permitted scope: "
                + ", ".join(outside),
            )
        )
    if not candidate.changes:
        blockers.append(Blocker(code="NO_CHANGE", message="The request changes nothing"))
    blockers.extend([*input_blockers, *plan.blockers])
    return DirectedReview(
        base=BaseRevision(requested=requested_base, commit=candidate.base_commit),
        project_head=head,
        request=request,
        difference=Difference(files=candidate.changes, diff=candidate.diff),
        protected=[
            ProtectedFile(path=path, sha256=digest)
            for path, digest in sorted(candidate.base_digests.items())
            if not _in_scope(path, allowed)
        ],
        inputs=inputs,
        settings=plan.settings,
        seed=plan.seed,
        scope=Scope(allowed_paths=allowed),
        blockers=blockers,
        expected_work=plan.expected_work,
        candidate_digest=candidate.digest,
    )


def review(
    project: Path, base_rev: str, request: dict[str, object], load: AdapterLoader
) -> DirectedReview:
    """Describe the exact change ``request`` makes on ``base_rev`` and what executing it would do.

    Nothing is submitted and nothing in the project changes. Every problem found is a blocker in
    the result; only an unusable base, manifest or platform is an error.
    """
    head = git_ops.get_head_sha(cwd=project)
    with prepared(project, base_rev, request, load) as prep:
        return _review_of(project, head, base_rev, request, prep)


def _parse[M: pydantic.BaseModel](model: type[M], document: dict[str, object], code: str) -> M:
    try:
        return model.model_validate(document)
    except pydantic.ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise DirectedError(code, f"The {model.__name__} document is not valid: {problems}") from None


def _iteration_id(operation_id: str) -> str:
    return "iter-" + hashlib.sha256(operation_id.encode()).hexdigest()[:16]


def _branch(iteration_id: str) -> str:
    return f"clo/directed/{iteration_id}"


def load_iteration(project: Path, iteration_id: str) -> Iteration | None:
    """The retained iteration ``iteration_id`` names, or ``None`` when there is none.

    The identifier is matched against its own shape before it names any ref. A record that exists
    but cannot be read is an error, never ``None``, so it is not mistaken for a new operation.
    """
    if not _ITERATION_ID.fullmatch(iteration_id):
        return None
    raw = git_ops.read_record(_branch(iteration_id), _RECORD, cwd=project)
    if raw is None:
        return None
    try:
        return Iteration.model_validate_json(raw)
    except pydantic.ValidationError:
        raise DirectedError(
            "RECORD_INVALID", f"The retained record of {iteration_id} is not a valid iteration"
        ) from None


def _recorded_ids(project: Path) -> list[str]:
    pattern = _branch("iter-*")
    found = {
        *git_ops.list_branches(pattern, cwd=project),
        *(b for _, b in git_ops.list_remote_tracking_branches(pattern, cwd=project)),
    }
    return sorted(i for name in found if _ITERATION_ID.fullmatch(i := name.rsplit("/", 1)[-1]))


def discover(project: Path) -> list[IterationSummary]:
    """Every retained iteration on a local branch or an already fetched remote-tracking ref.

    Nothing is fetched or written. A record that cannot be read stops discovery.
    """
    summaries: list[IterationSummary] = []
    for iteration_id in _recorded_ids(project):
        record = load_iteration(project, iteration_id)
        if record is not None:
            summaries.append(
                IterationSummary(
                    iteration_id=record.iteration_id,
                    operation_id=record.operation_id,
                    outcome=record.outcome,
                    parent=record.parent,
                    requested=record.requested,
                )
            )
    return summaries


def _media_status(project: Path, evidence: FileEvidence) -> FileEvidence:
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
    status = "verified" if stat.S_ISREG(mode) and _file_sha256(current) == evidence.sha256 else "changed"
    return evidence.model_copy(update={"status": status})


def reopen(project: Path, iteration_id: str) -> Iteration:
    """The retained iteration with each retained file checked against its recorded digest.

    Reopening is read-only: it starts no work, writes nothing and keeps every other fact as
    recorded, so missing or changed media change only their own status.
    """
    record = load_iteration(project, iteration_id)
    if record is None:
        raise DirectedError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
    attempts = [
        a.model_copy(update={"files": [_media_status(project, f) for f in a.files]})
        for a in record.attempts
    ]
    return record.model_copy(update={"attempts": attempts})


def _retain(project: Path, record: Iteration, tip: str | None) -> str:
    """Commit ``record`` on its branch, which must still be at ``tip`` (absent when ``None``)."""
    attempt = record.attempts[-1]
    message = "\n".join(
        [
            f"clo-directed: {record.iteration_id} {record.outcome}",
            "",
            f"CLO-Directed-Operation: {record.operation_id}",
            f"CLO-Directed-Iteration: {record.iteration_id}",
            f"CLO-Directed-Attempt: {attempt.attempt_id}",
            f"CLO-Directed-Outcome: {record.outcome}",
            f"CLO-Directed-Parent: {record.parent.commit}",
        ]
    )
    data = (record.model_dump_json(indent=2) + "\n").encode()
    return git_ops.commit_record(
        branch=_branch(record.iteration_id),
        files={_RECORD: data},
        message=message,
        tip=tip,
        cwd=project,
    )


def _request_digest(review_doc: dict[str, object], grant_doc: dict[str, object]) -> str:
    canonical = json.dumps(
        {"review": review_doc, "grant": grant_doc}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _replay(existing: Iteration, operation_id: str, digest: str) -> Iteration:
    if existing.operation_id != operation_id or existing.request_digest != digest:
        raise DirectedError(
            "OPERATION_REUSED",
            f"Operation '{operation_id}' already holds a different request; "
            "review again and authorize it under a new operation id",
        )
    return existing


def _check_starting_point(project: Path, review_doc: DirectedReview, grant: Grant) -> None:
    """Refuse before any plugin code runs when the review and grant name different starting points."""
    if grant.base_commit != review_doc.base.commit:
        raise DirectedError(
            "BASE_CHANGED",
            f"The grant starts from {grant.base_commit} but the review from {review_doc.base.commit}",
        )
    head = git_ops.get_head_sha(cwd=project)
    if head != grant.expected_head:
        raise DirectedError(
            "HEAD_CHANGED", f"The project head is {head} but the grant expects {grant.expected_head}"
        )
    if review_doc.project_head != grant.expected_head:
        raise DirectedError(
            "HEAD_CHANGED",
            f"The review was made at head {review_doc.project_head} "
            f"but the grant expects {grant.expected_head}",
        )
    if review_doc.candidate_digest != grant.candidate_digest:
        raise DirectedError(
            "CANDIDATE_NOT_GRANTED", "The grant is for a different candidate than the review"
        )


def _changed_inputs(live: list[InputIdentity], granted: dict[str, str]) -> list[str]:
    now = {i.slot: i.sha256 for i in live}
    return sorted(slot for slot in now.keys() | granted.keys() if now.get(slot) != granted.get(slot))


def _authorize(grant: Grant, review_doc: dict[str, object], now: DirectedReview) -> None:
    """Refuse unless the review re-derived from the request is exactly what ``grant`` allows.

    ``now`` comes from the platform and the project as they are, never from the supplied review.
    """
    if now.base.commit != grant.base_commit:
        raise DirectedError("BASE_CHANGED", "The request does not start from the granted base")
    if now.candidate_digest != grant.candidate_digest:
        raise DirectedError(
            "CANDIDATE_CHANGED", "The request no longer produces the candidate that was granted"
        )
    widened = [p for p in grant.allowed_paths if not _in_scope(p, now.scope.allowed_paths)]
    if widened:
        raise DirectedError(
            "SCOPE_WIDENED",
            "The grant allows paths the plugin's scope does not: " + ", ".join(widened),
        )
    outside = [f.path for f in now.difference.files if not _in_scope(f.path, grant.allowed_paths)]
    if outside:
        raise DirectedError(
            "OUT_OF_SCOPE", "The candidate changes files the grant does not allow: " + ", ".join(outside)
        )
    changed = _changed_inputs(now.inputs, grant.inputs)
    if changed:
        raise DirectedError("INPUTS_CHANGED", "Inputs differ from the grant: " + ", ".join(changed))
    work = now.expected_work
    if grant.resources != Resources(replicas=work.replicas, outputs=work.outputs) or (
        grant.budget.submissions != work.submissions
    ):
        raise DirectedError(
            "RESOURCES_MISMATCH",
            f"The grant allows {grant.budget.submissions} submission(s), "
            f"{grant.resources.replicas} replica(s) and {grant.resources.outputs} output(s) but "
            f"the reviewed work is {work.submissions}, {work.replicas} and {work.outputs}",
        )
    if now.blockers:
        raise DirectedError(
            "BLOCKED", "; ".join(f"[{b.code}] {b.message}" for b in now.blockers)
        )
    if review_doc != now.model_dump(mode="json"):
        raise DirectedError("REVIEW_TAMPERED", "The review is not what its request produces now")


def _drift(project: Path, grant: Grant, declared_inputs: dict[str, str]) -> str | None:
    head = git_ops.get_head_sha(cwd=project)
    if head != grant.expected_head:
        return f"The project head moved to {head} after authorization"
    changed = _changed_inputs(_input_identities(project, declared_inputs)[0], grant.inputs)
    if changed:
        return "Inputs changed after authorization: " + ", ".join(changed)
    return None


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _retained_files(
    project: Path, leaf: Path, reported: list[str]
) -> tuple[list[FileEvidence], int]:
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
                sha256=_file_sha256(root / rel) if present else None,
                status="verified" if present else "missing",
            )
        )
    return evidence, outside


_PENDING = (
    "Dispatch began and no result was recorded. The platform may have accepted the submission, "
    "so Optimus will not resubmit it."
)


def _refuse_claimed(project: Path, claim: Iteration, tip: str, leaf: Path) -> NoReturn:
    """Retain that nothing was submitted because ``leaf`` belongs to someone else, then refuse.

    The occupant's files are never listed, hashed, followed or removed: only an attempt that
    claimed its own leaf has output to retain.
    """
    detail = "The attempt's output location was already claimed; nothing was submitted"
    refused = claim.attempts[-1].model_copy(update={"outcome": "not_submitted", "detail": detail})
    _retain(project, claim.model_copy(update={"attempts": [refused]}), tip)
    raise DirectedError(
        "OUTPUT_CLAIMED",
        f"{detail} (kept as {claim.iteration_id}); the occupant of "
        f"{leaf.relative_to(project).as_posix()} was left as found",
    )


def _dispatch(
    project: Path, executor: DirectedExecutor, prep: Prepared, claim: Iteration, tip: str, env: dict[str, str]
) -> Iteration:
    attempt = claim.attempts[-1]
    drift = _drift(project, claim.grant, prep.plan.inputs)
    if drift:
        refused = attempt.model_copy(update={"outcome": "not_submitted", "detail": drift})
        _retain(project, claim.model_copy(update={"attempts": [refused]}), tip)
        raise DirectedError(
            "NOT_SUBMITTED", f"{drift}; nothing was submitted (kept as {claim.iteration_id})"
        )
    leaf = project / "clo" / "output" / claim.iteration_id / attempt.attempt_id
    if os.path.lexists(leaf):
        _refuse_claimed(project, claim, tip, leaf)
    paths = PluginPaths.from_root(prep.candidate.directory)
    config = ExecutionConfig(
        policy_path=paths.policy,
        trace_dir=paths.trace_dir,
        project_dir=project,
        run_id=claim.operation_id,
        experiment_id=claim.iteration_id,
        attempt_id=attempt.attempt_id,
        experiment_dir=leaf.parent,
        output_dir=leaf,
        env=env,
    )
    result: PlatformExecution | None = None
    reason = ""
    try:
        report = platform_call(
            PlatformFailure, "executor", executor.execute, prep.candidate.directory, project, config
        )
        result = PlatformExecution.model_validate(report)
    except PlatformFailure as exc:
        reason = exc.message
    except OutputClaimError:
        _refuse_claimed(project, claim, tip, leaf)
    except pydantic.ValidationError:
        reason = "its report was not a valid execution result"
    files, outside = _retained_files(project, leaf, result.files if result else [])
    if result is None:
        final = attempt.model_copy(
            update={
                "files": files,
                "detail": f"The platform did not report a result ({reason}). "
                "The submission may have been accepted, so Optimus will not resubmit it.",
            }
        )
        done = claim.model_copy(update={"attempts": [final]})
    else:
        final = Attempt(
            attempt_id=attempt.attempt_id,
            outcome="failed" if outside else result.outcome,
            submissions=result.submissions,
            files=files,
            detail=f"The platform reported {outside} file(s) outside its output location"
            if outside
            else None,
        )
        done = claim.model_copy(
            update={"settings": result.settings, "seed": result.seed, "attempts": [final]}
        )
    _retain(project, done, tip)
    return done


def run(
    project: Path,
    review_doc: dict[str, object],
    grant_doc: dict[str, object],
    operation_id: str,
    load: AdapterLoader,
) -> Iteration:
    """Execute the reviewed candidate once under ``operation_id`` if ``grant_doc`` allows it.

    Everything is re-derived from the base commit and the request; the review and the grant are
    only claims to check. Operation, iteration and attempt identities are committed to the
    iteration branch before the platform is called, so a process that dies after submitting
    leaves a record that reads as uncertain and is never resubmitted. Repeating the identical
    request returns the retained iteration without touching the platform or the repository;
    a different one under the same operation id is refused.
    """
    if not _OPERATION_ID.fullmatch(operation_id):
        raise DirectedError(
            "OPERATION_INVALID",
            "An operation id is 1 to 64 letters, digits, '.', '_' or '-' and starts with a letter or digit",
        )
    reviewed = _parse(DirectedReview, review_doc, "REVIEW_INVALID")
    grant = _parse(Grant, grant_doc, "GRANT_INVALID")
    iteration_id = _iteration_id(operation_id)
    digest = _request_digest(review_doc, grant_doc)
    existing = load_iteration(project, iteration_id)
    if existing is not None:
        return _replay(existing, operation_id, digest)
    _check_starting_point(project, reviewed, grant)
    with prepared(project, reviewed.base.commit, reviewed.request, load) as prep:
        executor = prep.candidate.platform
        if not isinstance(executor, DirectedExecutor):
            raise DirectedError(
                "DIRECTED_UNSUPPORTED",
                f"The platform of '{prep.candidate.manifest.id}' cannot execute a directed change",
            )
        now = _review_of(project, grant.expected_head, reviewed.base.requested, reviewed.request, prep)
        _authorize(grant, review_doc, now)
        paths = PluginPaths.from_root(prep.candidate.directory)
        try:
            check_declarations(prep.candidate.manifest, policy_optimizer(paths.policy))
            env = runner_environment(prep.candidate.manifest)
        except SecretsError as exc:
            raise DirectedError("SECRETS_MISSING", str(exc)) from exc
        claim = Iteration(
            operation_id=operation_id,
            iteration_id=iteration_id,
            parent=now.base,
            requested=reviewed.request,
            actual=now.difference,
            inputs=now.inputs,
            settings=now.settings,
            seed=now.seed,
            grant=grant,
            request_digest=digest,
            attempts=[
                Attempt(
                    attempt_id=f"{iteration_id}-attempt-001",
                    outcome="uncertain",
                    submissions=[],
                    files=[],
                    detail=_PENDING,
                )
            ],
        )
        try:
            tip = _retain(project, claim, None)
        except git_ops.RecordConflictError:
            raced = load_iteration(project, iteration_id)
            if raced is None:
                raise
            return _replay(raced, operation_id, digest)
        return _dispatch(project, executor, prep, claim, tip, env)
