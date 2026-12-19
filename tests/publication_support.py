"""Harness for the publication proofs: a real local Git project with Main checked out, candidate
trees built from the base's tree, and retained directed iterations that carry their identities.

Nothing here executes a platform. A candidate tree is the base's tree with some files replaced, the
retained iteration records the change that tree makes, and the attempt's outcome is chosen by the
test, so the guard is exercised on the facts the directed record already owns.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from clo.core import git_ops
from clo.models.directed import (
    Attempt,
    BaseRevision,
    Budget,
    Difference,
    FileChange,
    Grant,
    Iteration,
    Resources,
)
from clo.models.domain import Outcome

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Publication",
    "GIT_AUTHOR_EMAIL": "publication@example.invalid",
    "GIT_COMMITTER_NAME": "Publication",
    "GIT_COMMITTER_EMAIL": "publication@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(root: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        env={**os.environ, **_IDENTITY, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.rstrip("\n")


def _blob(root: Path, rev: str, path: str) -> str | None:
    done = subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True, text=True, check=False
    )
    return done.stdout if done.returncode == 0 else None


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def candidate_digest(
    base: str, request: dict[str, object], files: list[FileChange], tree: str
) -> str:
    """The identity a grant authorizes for a candidate: the starting commit, the request, each
    change's path, kind and resulting digest, and the tree. The producer's own verification
    recomputes it, so a retained iteration built here is one ``reopen`` accepts."""
    payload = {
        "base": base,
        "request": request,
        "files": [[f.path, f.change, f.after_sha256] for f in files],
        "tree": tree,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Project:
    """A project whose ``main`` is checked out. ``marker`` is the commit a new project starts with:
    it is a version of the files, not an accepted result."""

    root: Path
    marker: str

    def main(self) -> str:
        return git(self.root, "rev-parse", "refs/heads/main")

    def tree_of(self, rev: str) -> str:
        return git(self.root, "rev-parse", f"{rev}^{{tree}}")

    def parents(self, rev: str) -> list[str]:
        return git(self.root, "rev-list", "--parents", "-n1", rev).split()[1:]

    def file(self, rel: str) -> str:
        return (self.root / rel).read_text()

    def status(self) -> str:
        return git(self.root, "status", "--porcelain=v1", "--ignored=matching")

    def refs(self) -> dict[str, str]:
        listing = git(self.root, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ") for line in listing.splitlines())


def make_project(root: Path) -> Project:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("*.log\n")
    (root / "app.txt").write_text("app v0\n")
    (root / "keep.txt").write_text("keep v0\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Start the project")
    return Project(root, git(root, "rev-parse", "HEAD"))


def candidate_tree(
    project: Project, base: str, changes: dict[str, str | None]
) -> tuple[str, list[FileChange]]:
    """The tree of ``base`` with ``changes`` applied (``None`` deletes), kept reachable, with the
    file changes the retained iteration records for it."""
    index = project.root / ".git" / "candidate-index"
    env = {"GIT_INDEX_FILE": str(index)}
    git(project.root, "read-tree", base, env=env)
    recorded: list[FileChange] = []
    for path, text in sorted(changes.items()):
        before_text = _blob(project.root, base, path)
        existed = before_text is not None
        if text is None:
            git(project.root, "update-index", "--force-remove", path, env=env)
        else:
            blob = subprocess.run(
                ["git", "-C", str(project.root), "hash-object", "-w", "--stdin"],
                input=text,
                capture_output=True,
                text=True,
                check=True,
                env={**os.environ, **_IDENTITY},
            ).stdout.strip()
            git(project.root, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
        kind = "deleted" if text is None else ("modified" if existed else "added")
        recorded.append(
            FileChange(
                path=path,
                change=kind,
                before_sha256=sha256(before_text) if before_text is not None else None,
                after_sha256=sha256(text) if text is not None else None,
            )
        )
    tree = git(project.root, "write-tree", env=env)
    index.unlink()
    return tree, recorded


@dataclass(frozen=True)
class Execution:
    """One selected execution: the identities its retained iteration carries and the tree it
    retained, built on ``base``."""

    iteration_id: str
    attempt_id: str
    tree: str
    base: str


def retain_execution(
    project: Project,
    name: str,
    *,
    base: str,
    changes: dict[str, str | None],
    outcome: Outcome = "succeeded",
) -> Execution:
    """Retain a directed iteration named ``name`` whose one attempt ended as ``outcome`` and
    return the tree of the change it made to ``base``."""
    tree, files = candidate_tree(project, base, changes)
    iteration_id = "iter-" + hashlib.sha256(name.encode()).hexdigest()[:16]
    attempt_id = f"{iteration_id}-attempt-001"
    record = Iteration(
        operation_id=name,
        candidate_tree=tree,
        iteration_id=iteration_id,
        parent=BaseRevision(requested=base, commit=base),
        requested={"set": changes},
        actual=Difference(files=files, diff=""),
        inputs=[],
        reviewed_settings={},
        reviewed_seed={},
        grant=Grant(
            candidate_digest=candidate_digest(base, {"set": changes}, files, tree),
            base_commit=base,
            expected_head=base,
            allowed_paths=sorted(changes),
            targets=[],
            inputs={},
            resources=Resources(replicas=1, outputs=1),
            budget=Budget(submissions=1),
        ),
        request_digest=sha256(name),
        attempts=[
            Attempt(
                attempt_id=attempt_id,
                outcome=outcome,
                reported_settings=None,
                reported_seed=None,
                submissions=[],
                seeds=[],
                outputs=[],
                files=[],
                detail=None,
            )
        ],
    )
    git_ops.commit_record(
        branch=f"clo/directed/{iteration_id}",
        files={"iteration.json": (record.model_dump_json(indent=2) + "\n").encode()},
        message=f"clo-directed: {iteration_id} {outcome}",
        tip=None,
        trees={"candidate": tree},
        cwd=project.root,
    )
    return Execution(iteration_id, attempt_id, tree, base)
