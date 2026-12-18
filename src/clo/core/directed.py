"""Review one exact change on an older base, without running anything.

``materialized`` is the reusable part: it re-creates the candidate from the base commit in
temporary storage and identifies it by content, so a later authorization can check that it is
looking at the same candidate. ``review`` assembles what an operator weighs from it.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from clo.adapters.base import DirectedPlatform, PlatformAdapter
from clo.adapters.base_adapter import PlatformFailure, platform_call
from clo.core import git_ops
from clo.core.plugin_context import PluginContext
from clo.models.directed import (
    BaseRevision,
    Blocker,
    Difference,
    DirectedReview,
    FileChange,
    InputIdentity,
    PlatformPlan,
    ProtectedFile,
    Scope,
)
from clo.models.manifest import Manifest, SurfaceEntry

AdapterLoader = Callable[[Manifest], PlatformAdapter]


class DirectedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Candidate:
    """The base with the requested change applied, valid only inside ``materialized``."""

    directory: Path
    manifest: Manifest
    platform: DirectedPlatform
    base_commit: str
    base_digests: dict[str, str]
    changes: list[FileChange]
    diff: str
    digest: str
    """Identifies the actual content: the base commit and each changed file's resulting bytes."""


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


@contextmanager
def materialized(
    project: Path, base_rev: str, request: dict[str, object], load: AdapterLoader
) -> Iterator[Candidate]:
    """Apply ``request`` to a fresh checkout of ``base_rev`` and describe the actual result.

    The checkout is removed on exit. The project's checkout, refs and ignored files are untouched.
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
        kinds, diff = git_ops.candidate_changes(base, cwd=directory)
        base_digests = git_ops.committed_file_digests(base, cwd=project)
        changes = [
            FileChange(
                path=path,
                change=kinds[path],
                before_sha256=base_digests.get(path),
                after_sha256=_content_digest(directory / path),
            )
            for path in sorted(kinds)
        ]
        yield Candidate(
            directory=directory,
            manifest=manifest,
            platform=platform,
            base_commit=base,
            base_digests=base_digests,
            changes=changes,
            diff=diff,
            digest=_candidate_digest(base, changes),
        )


def _allowed_paths(surface: list[SurfaceEntry]) -> list[str]:
    return [e.path.rstrip("/") + "/" if e.directory else e.path for e in surface]


def _in_scope(path: str, allowed: list[str]) -> bool:
    return any(path.startswith(a) if a.endswith("/") else path == a for a in allowed)


def _validation_blockers(platform: DirectedPlatform, directory: Path) -> list[Blocker]:
    return [Blocker.model_validate(item) for item in platform.validate_candidate(directory)]


def _plan(platform: DirectedPlatform, directory: Path) -> PlatformPlan:
    return PlatformPlan.model_validate(platform.plan_execution(directory))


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


def review(
    project: Path, base_rev: str, request: dict[str, object], load: AdapterLoader
) -> DirectedReview:
    """Describe the exact change ``request`` makes on ``base_rev`` and what executing it would do.

    Nothing is submitted and nothing in the project changes. Every problem found is a blocker in
    the result; only an unusable base, manifest or platform is an error.
    """
    head = git_ops.get_head_sha(cwd=project)
    with materialized(project, base_rev, request, load) as candidate:
        problems = platform_call(
            PlatformFailure,
            "validator",
            _validation_blockers,
            candidate.platform,
            candidate.directory,
        )
        plan = platform_call(
            PlatformFailure, "planner", _plan, candidate.platform, candidate.directory
        )
    allowed = _allowed_paths(candidate.manifest.surface)
    outside = [c.path for c in candidate.changes if not _in_scope(c.path, allowed)]
    inputs, input_blockers = _input_identities(project, plan.inputs)
    blockers = [*problems]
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
        base=BaseRevision(requested=base_rev, commit=candidate.base_commit),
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
