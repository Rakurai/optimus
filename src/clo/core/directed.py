"""Review one exact change on an older base, then authorize and run it once.

``prepared`` is the part both share: it re-creates the candidate from the base commit in
temporary storage, asks the platform to prepare it, and identifies the candidate by content, so
``run`` can check that the candidate it executes is the one that was reviewed and granted.
``review`` assembles what an operator weighs. ``run`` re-derives the same review, checks it
against the grant, retains the identities in Git and only then dispatches through the shared
domain steps in :mod:`clo.core.domain`.

A directed iteration lives on its own branch ``clo/directed/<iteration id>``, outside the
search branches. Its tip holds ``iteration.json``; an earlier commit records the claim made
before dispatch.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

import pydantic

from clo.adapters.base import (
    DomainPlatform,
    ExecutablePlatform,
    PlatformAdapter,
    RequestEditor,
    StructuralPlatform,
)
from clo.adapters.base_adapter import OutputClaimError, PlatformFailure, platform_call
from clo.core import domain, git_ops
from clo.core.plugin_context import PluginContext, PluginPaths
from clo.core.secrets import SecretsError, check_declarations, policy_optimizer, runner_environment
from clo.models.directed import (
    Attempt,
    BaseRevision,
    Difference,
    DirectedReview,
    FileChange,
    Grant,
    Iteration,
    IterationSummary,
    ProtectedFile,
    Scope,
)
from clo.models.domain import Blocker, DomainContext, DomainPreparation, Work
from clo.models.evaluation import ExecutionConfig
from clo.models.manifest import Manifest

AdapterLoader = Callable[[Manifest], PlatformAdapter]

_OPERATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ITERATION_ID = re.compile(r"iter-[0-9a-f]{16}")
_RECORD = "iteration.json"
_CANDIDATE_DIR = "candidate"
_BLOCKERS = pydantic.TypeAdapter(list[Blocker])
_PATHS = pydantic.TypeAdapter(list[str])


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
    platform: DomainPlatform
    base_commit: str
    base_digests: dict[str, str]
    changes: list[FileChange]
    diff: str
    tree: str
    digest: str
    """Identifies the candidate: the base commit, the request, each changed file's resulting bytes and the tree."""


@dataclass(frozen=True)
class Prepared:
    candidate: Candidate
    preparation: DomainPreparation
    declined: bool
    """The editor refused the request, so no preparation was asked for and nothing is unchanged by choice."""
    unchanged: bool
    """The base runs as it is by the operator's choice, so an empty difference is not a no-op edit."""
    structural: bool
    """The operator asked for the platform's structural paths on top of the editable surface."""
    structural_paths: list[str]
    """What the platform declared for a structural review, and empty for any other."""


def _content_digest(path: Path) -> str | None:
    if path.is_symlink():
        return hashlib.sha256(os.readlink(path).encode()).hexdigest()
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return None


def _candidate_digest(
    base_commit: str, request: dict[str, object], changes: list[FileChange], tree: str
) -> str:
    payload = {
        "base": base_commit,
        "request": request,
        "files": [[c.path, c.change, c.after_sha256] for c in changes],
        "tree": tree,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _describe(
    base: str, base_digests: dict[str, str], request: dict[str, object], directory: Path
) -> tuple[list[FileChange], str, str, str]:
    kinds, diff = git_ops.candidate_changes(base, cwd=directory)
    try:
        diff.encode()
    except UnicodeEncodeError:
        raise DirectedError(
            "PATCH_NOT_UTF8",
            "The change touches text that is not valid UTF-8, so it cannot be reviewed; nothing was submitted",
        ) from None
    changes = [
        FileChange(
            path=path,
            change=kinds[path],
            before_sha256=base_digests.get(path),
            after_sha256=_content_digest(directory / path),
        )
        for path in sorted(kinds)
    ]
    tree = git_ops.candidate_tree(cwd=directory)
    return changes, diff, tree, _candidate_digest(base, request, changes, tree)


def _edit(platform: RequestEditor, request: dict[str, object], directory: Path) -> list[Blocker]:
    return _BLOCKERS.validate_python(platform.apply_request(request, directory))


def _refused(blockers: list[Blocker]) -> DomainPreparation:
    """What a review shows when the editor declined: its reasons and nothing the platform did not say."""
    return DomainPreparation(
        blockers=blockers,
        inputs={},
        targets=[],
        settings={},
        seed={},
        expected_work=Work(submissions=0, replicas=0, outputs=0),
        facts={},
    )


def _rebuild(patch: str, directory: Path) -> None:
    try:
        git_ops.apply_patch(patch, cwd=directory)
    except git_ops.GitError:
        raise DirectedError(
            "CANDIDATE_NOT_REBUILT", "The reviewed change does not apply to its base; nothing was submitted"
        ) from None
    except UnicodeEncodeError:
        raise DirectedError(
            "PATCH_NOT_UTF8",
            "The reviewed change holds text that is not valid UTF-8, so it cannot be replayed; nothing was submitted",
        ) from None


@contextmanager
def prepared(
    project: Path,
    base_rev: str,
    request: dict[str, object],
    load: AdapterLoader,
    *,
    unchanged: bool = False,
    structural: bool = False,
    patch: str | None = None,
) -> Iterator[Prepared]:
    """Apply ``request`` to a fresh checkout of ``base_rev`` and have the platform prepare it.

    With ``unchanged`` nothing is applied, so the platform needs no editor. With ``structural`` the
    platform's declared structural paths are asked for before any edit, and a platform that
    declares none refuses the review.
    With a reviewed patch, replay the approved edit without calling the editor again.

    The platform names the effects of the change by reading the base commit with Git through the
    one checkout. The candidate is described after the edit and again after the platform has
    prepared it; a platform that altered the files while doing so is refused, so the content that
    was checked is the content that is held. The checkout is removed on exit. The project's
    checkout, refs and ignored files are untouched. The base's declarations are checked against
    its own policy before the platform is loaded, so a reserved credential name is refused before
    any value is read or any platform code runs.
    """
    if unchanged and structural:
        raise DirectedError("REQUEST_INVALID", "An unchanged review cannot be structural")
    base = git_ops.resolve_commit(base_rev, cwd=project)
    if base is None:
        raise DirectedError("BASE_NOT_FOUND", f"No commit named '{base_rev}' in the project")
    with git_ops.detached_worktree(project, base) as directory:
        manifest = PluginContext.load_manifest_only(directory).manifest
        check_declarations(manifest, policy_optimizer(PluginPaths.from_root(directory).policy))
        platform = load(manifest)
        edits = not unchanged and patch is None
        if not isinstance(platform, DomainPlatform) or not (
            not edits or isinstance(platform, RequestEditor)
        ):
            raise DirectedError(
                "DIRECTED_UNSUPPORTED",
                f"The platform of '{manifest.id}' does not offer directed execution",
            )
        structural_paths: list[str] = []
        if structural:
            if not isinstance(platform, StructuralPlatform):
                raise DirectedError(
                    "STRUCTURAL_UNSUPPORTED",
                    f"The platform of '{manifest.id}' declares no structural paths",
                )
            structural_paths = platform_call(
                PlatformFailure,
                "structural path declaration",
                lambda: _PATHS.validate_python(platform.structural_paths()),
            )
        refusals = (
            platform_call(PlatformFailure, "editor", _edit, platform, request, directory)
            if edits and isinstance(platform, RequestEditor)
            else []
        )
        if patch:
            _rebuild(patch, directory)
        base_digests = git_ops.committed_file_digests(base, cwd=project)
        changes, diff, tree, digest = _describe(base, base_digests, request, directory)
        if refusals:
            preparation = _refused(refusals)
        else:
            context = domain.preparation_context(project, base, manifest)
            preparation = domain.prepare(platform, directory, context)
            if _describe(base, base_digests, request, directory)[3] != digest:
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
            tree=tree,
            digest=digest,
        )
        yield Prepared(
            candidate=candidate,
            preparation=preparation,
            declined=bool(refusals),
            unchanged=unchanged,
            structural=structural,
            structural_paths=structural_paths,
        )


def _review_of(
    project: Path, head: str, requested_base: str, request: dict[str, object], prep: Prepared
) -> DirectedReview:
    candidate, preparation = prep.candidate, prep.preparation
    allowed = domain.allowed_paths(candidate.manifest.surface)
    permitted = [*allowed, *prep.structural_paths]
    outside = domain.outside_scope([c.path for c in candidate.changes], permitted)
    inputs, input_blockers = domain.input_identities(project, preparation.inputs)
    blockers: list[Blocker] = []
    if outside:
        blockers.append(
            Blocker(
                code="OUT_OF_SCOPE",
                message="The candidate changes files outside the permitted scope: "
                + ", ".join(outside),
            )
        )
    if not candidate.changes and not prep.declined and not prep.unchanged:
        blockers.append(Blocker(code="NO_CHANGE", message="The request changes nothing"))
    blockers.extend([*input_blockers, *preparation.blockers])
    return DirectedReview(
        base=BaseRevision(requested=requested_base, commit=candidate.base_commit),
        project_head=head,
        request=request,
        difference=Difference(files=candidate.changes, diff=candidate.diff),
        protected=[
            ProtectedFile(path=path, sha256=digest)
            for path, digest in sorted(candidate.base_digests.items())
            if not domain.in_scope(path, permitted)
        ],
        inputs=inputs,
        settings=preparation.settings,
        seed=preparation.seed,
        scope=Scope(allowed_paths=allowed, structural_paths=prep.structural_paths),
        targets=preparation.targets,
        blockers=blockers,
        expected_work=preparation.expected_work,
        candidate_digest=candidate.digest,
        candidate_tree=candidate.tree,
        unchanged=prep.unchanged,
        structural=prep.structural,
    )


def review(
    project: Path,
    base_rev: str,
    request: dict[str, object],
    load: AdapterLoader,
    *,
    unchanged: bool = False,
    structural: bool = False,
) -> DirectedReview:
    """Describe the exact change ``request`` makes on ``base_rev`` and what executing it would do.

    Nothing is submitted and nothing in the project changes. Every problem found is a blocker in
    the result; only an unusable base, manifest or platform is an error. With ``unchanged`` the
    operator deliberately runs the base as it is: ``request`` is empty and no edit is made. With
    ``structural`` the review also offers the platform's structural paths; ``run`` and ``retry``
    re-derive under the mode the review records.
    """
    head = git_ops.get_head_sha(cwd=project)
    with prepared(
        project, base_rev, request, load, unchanged=unchanged, structural=structural
    ) as prep:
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
    return None if raw is None else _parsed(iteration_id, raw)


def _parsed(iteration_id: str, raw: bytes) -> Iteration:
    try:
        return Iteration.model_validate_json(raw)
    except pydantic.ValidationError:
        raise DirectedError(
            "RECORD_INVALID", f"The retained record of {iteration_id} is not a valid iteration"
        ) from None


def load_local_iteration(project: Path, iteration_id: str) -> tuple[Iteration, str] | None:
    """The iteration on its local branch with the tip it was read at, or ``None`` without one.

    The tip is resolved once and the record is read from that commit, so a caller that retains
    against the tip is retaining against the record it holds.
    """
    if not _ITERATION_ID.fullmatch(iteration_id):
        return None
    tip = git_ops.resolve_commit(f"refs/heads/{_branch(iteration_id)}", cwd=project)
    if tip is None:
        return None
    raw = git_ops.read_committed_file(tip, _RECORD, cwd=project)
    if raw is None:
        raise DirectedError(
            "RECORD_INVALID", f"The retained record of {iteration_id} is not a valid iteration"
        )
    return _parsed(iteration_id, raw), tip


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


def _rechecked(project: Path, record: Iteration) -> Iteration:
    """``record`` with each retained file checked against its recorded digest as it is now."""
    attempts = [
        a.model_copy(update={"files": [domain.media_status(project, f) for f in a.files]})
        for a in record.attempts
    ]
    return record.model_copy(update={"attempts": attempts})


def reopen(project: Path, iteration_id: str) -> Iteration:
    """The retained iteration with each retained file checked against its recorded digest.

    Reopening is read-only: it starts no work, writes nothing and keeps every other fact as
    recorded, so missing or changed media change only their own status. A recorded candidate tree
    and its parent must exist, and the recorded identity must match the grant, or the record is
    refused.
    """
    record = load_iteration(project, iteration_id)
    if record is None:
        raise DirectedError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
    verify_candidate_tree(project, record)
    return _rechecked(project, record)


def verify_candidate_tree(project: Path, record: Iteration) -> None:
    """Refuse a record whose candidate tree is absent, or whose identity differs from the grant's."""
    tree = record.candidate_tree
    if not git_ops.is_tree(tree, cwd=project) or git_ops.resolve_commit(
        record.parent.commit, cwd=project
    ) is None:
        raise DirectedError(
            "CANDIDATE_TREE_UNAVAILABLE",
            f"The candidate tree {tree} of {record.iteration_id} or its parent "
            f"{record.parent.commit} is not in this repository; fetch the iteration's history",
        )
    recorded = _candidate_digest(record.parent.commit, record.requested, record.actual.files, tree)
    if recorded != record.grant.candidate_digest:
        raise DirectedError(
            "CANDIDATE_TREE_MISMATCH",
            f"The candidate tree {tree} of {record.iteration_id} does not match the candidate "
            f"{record.grant.candidate_digest} its grant authorized against {record.parent.commit}",
        )


def _retain(project: Path, record: Iteration, tip: str | None) -> str:
    """Commit ``record`` on its branch, which must still be at ``tip`` (absent when ``None``).

    The first commit also holds the candidate tree under ``candidate/``, which keeps it reachable
    from the branch for every later commit and every clone.
    """
    attempt = record.attempts[-1]
    kept = {_CANDIDATE_DIR: record.candidate_tree} if tip is None else None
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
        trees=kept,
    )


def _request_digest(review_doc: dict[str, object], grant_doc: dict[str, object]) -> str:
    canonical = json.dumps(
        {"review": review_doc, "grant": grant_doc}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _replay(project: Path, existing: Iteration, operation_id: str, digest: str) -> Iteration:
    """The retained iteration for an identical request, its media checked as it is now."""
    if existing.operation_id != operation_id or existing.request_digest != digest:
        raise DirectedError(
            "OPERATION_REUSED",
            f"Operation '{operation_id}' already holds a different request; "
            "review again and authorize it under a new operation id",
        )
    verify_candidate_tree(project, existing)
    return _rechecked(project, existing)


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


def _authorize(grant: Grant, review_doc: dict[str, object], now: DirectedReview) -> None:
    """Refuse unless the review re-derived from the request is exactly what ``grant`` allows.

    ``now`` comes from the platform and the project as they are, never from the supplied review.
    The files, targets, inputs and work are each compared with the grant before any blocker the
    platform reported is read, so the platform's own opinion of the candidate decides none of them.
    """
    if now.base.commit != grant.base_commit:
        raise DirectedError("BASE_CHANGED", "The request does not start from the granted base")
    if now.candidate_digest != grant.candidate_digest:
        raise DirectedError(
            "CANDIDATE_CHANGED", "The request no longer produces the candidate that was granted"
        )
    widened = domain.outside_scope(
        grant.allowed_paths, [*now.scope.allowed_paths, *now.scope.structural_paths]
    )
    if widened:
        raise DirectedError(
            "SCOPE_WIDENED",
            "The grant allows paths the plugin's scope does not: " + ", ".join(widened),
        )
    outside = domain.outside_scope([f.path for f in now.difference.files], grant.allowed_paths)
    if outside:
        raise DirectedError(
            "OUT_OF_SCOPE", "The candidate changes files the grant does not allow: " + ", ".join(outside)
        )
    ungranted = domain.ungranted_targets(now.targets, grant.targets)
    if ungranted:
        raise DirectedError(
            "TARGET_NOT_GRANTED",
            "The candidate affects targets the grant does not allow: " + ", ".join(ungranted),
        )
    changed = domain.changed_inputs(now.inputs, grant.inputs)
    if changed:
        raise DirectedError("INPUTS_CHANGED", "Inputs differ from the grant: " + ", ".join(changed))
    work = now.expected_work
    if grant.work != work:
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
    if domain.typed_json(review_doc) != domain.typed_json(now.model_dump(mode="json")):
        raise DirectedError("REVIEW_TAMPERED", "The review is not what its request produces now")


def _drift(project: Path, grant: Grant, declared_inputs: dict[str, str]) -> str | None:
    head = git_ops.get_head_sha(cwd=project)
    if head != grant.expected_head:
        return f"The project head moved to {head} after authorization"
    changed = domain.changed_inputs(domain.input_identities(project, declared_inputs)[0], grant.inputs)
    if changed:
        return "Inputs changed after authorization: " + ", ".join(changed)
    return None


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
    _retain(project, claim.model_copy(update={"attempts": [*claim.attempts[:-1], refused]}), tip)
    raise DirectedError(
        "OUTPUT_CLAIMED",
        f"{detail} (kept as {claim.iteration_id}); the occupant of "
        f"{leaf.relative_to(project).as_posix()} was left as found",
    )


def _dispatch(
    project: Path,
    platform: ExecutablePlatform,
    prep: Prepared,
    now: DirectedReview,
    claim: Iteration,
    tip: str,
    env: dict[str, str],
) -> Iteration:
    attempt = claim.attempts[-1]
    drift = _drift(project, claim.grant, prep.preparation.inputs)
    if drift:
        refused = attempt.model_copy(update={"outcome": "not_submitted", "detail": drift})
        _retain(project, claim.model_copy(update={"attempts": [*claim.attempts[:-1], refused]}), tip)
        raise DirectedError(
            "NOT_SUBMITTED", f"{drift}; nothing was submitted (kept as {claim.iteration_id})"
        )
    leaf = project / "clo" / "output" / claim.iteration_id / attempt.attempt_id
    if os.path.lexists(leaf):
        _refuse_claimed(project, claim, tip, leaf)
    candidate = prep.candidate
    paths = PluginPaths.from_root(candidate.directory)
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
    context = DomainContext(
        base_commit=candidate.base_commit,
        candidate_digest=candidate.digest,
        inputs=now.inputs,
        targets=now.targets,
        settings=now.settings,
        seed=now.seed,
        facts=prep.preparation.facts,
        limits=claim.grant.work,
    )
    try:
        executed = domain.execute(
            project, leaf, platform, candidate.directory, candidate.manifest, config, context
        )
    except OutputClaimError:
        _refuse_claimed(project, claim, tip, leaf)
    facts = executed.facts
    final = Attempt(
        attempt_id=attempt.attempt_id,
        outcome=executed.outcome,
        reported_settings=facts.settings if facts else None,
        reported_seed=facts.seed if facts else None,
        submissions=facts.submissions if facts else [],
        seeds=facts.seeds if facts else [],
        outputs=facts.outputs if facts else [],
        files=executed.files,
        detail=executed.detail,
    )
    done = claim.model_copy(update={"attempts": [*claim.attempts[:-1], final]})
    _retain(project, done, tip)
    return done


def pending_attempt(iteration_id: str, number: int) -> Attempt:
    """The claim a dispatch commits before it calls the platform: uncertain until it is settled."""
    return Attempt(
        attempt_id=f"{iteration_id}-attempt-{number:03d}",
        outcome="uncertain",
        reported_settings=None,
        reported_seed=None,
        submissions=[],
        seeds=[],
        outputs=[],
        files=[],
        detail=_PENDING,
    )


def begin(
    project: Path,
    reviewed: DirectedReview,
    review_doc: dict[str, object],
    grant: Grant,
    load: AdapterLoader,
    claim_of: Callable[[DirectedReview], Iteration],
    tip: str | None,
    on_conflict: Callable[[git_ops.RecordConflictError], Iteration],
) -> Iteration:
    """Authorize ``reviewed`` against ``grant`` as it is now, claim the attempt, then dispatch it.

    The candidate is rebuilt from the reviewed patch, never by asking the editor again, and must
    produce the reviewed tree. ``claim_of`` builds the iteration whose last attempt is the pending
    claim from the re-derived review; ``tip`` is the record's tip it was read at (``None`` for a new iteration). The claim is
    committed to that tip before the platform is called. When the branch moved meanwhile,
    ``on_conflict`` decides what the caller returns and nothing is dispatched.
    """
    if reviewed.blockers:
        raise DirectedError(
            "BLOCKED", "; ".join(f"[{b.code}] {b.message}" for b in reviewed.blockers)
        )
    with prepared(
        project,
        reviewed.base.commit,
        reviewed.request,
        load,
        unchanged=reviewed.unchanged,
        structural=reviewed.structural,
        patch=reviewed.difference.diff,
    ) as prep:
        platform = prep.candidate.platform
        if not isinstance(platform, ExecutablePlatform):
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
        claim = claim_of(now)
        if claim.candidate_tree != now.candidate_tree:
            raise DirectedError(
                "CANDIDATE_CHANGED",
                f"The candidate is tree {now.candidate_tree} but {claim.iteration_id} ran {claim.candidate_tree}",
            )
        try:
            claimed_tip = _retain(project, claim, tip)
        except git_ops.RecordConflictError as exc:
            return on_conflict(exc)
        return _dispatch(project, platform, prep, now, claim, claimed_tip, env)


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
    request returns the retained iteration, its files checked as they are now, without touching
    the platform or the repository; a different one under the same operation id is refused.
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
        return _replay(project, existing, operation_id, digest)
    _check_starting_point(project, reviewed, grant)

    def claim_of(now: DirectedReview) -> Iteration:
        return Iteration(
            operation_id=operation_id,
            iteration_id=iteration_id,
            parent=now.base,
            requested=reviewed.request,
            actual=now.difference,
            candidate_tree=now.candidate_tree,
            inputs=now.inputs,
            reviewed_settings=now.settings,
            reviewed_seed=now.seed,
            grant=grant,
            request_digest=digest,
            attempts=[pending_attempt(iteration_id, 1)],
        )

    def lost(conflict: git_ops.RecordConflictError) -> Iteration:
        raced = load_iteration(project, iteration_id)
        if raced is None:
            raise conflict
        return _replay(project, raced, operation_id, digest)

    return begin(project, reviewed, review_doc, grant, load, claim_of, None, lost)
