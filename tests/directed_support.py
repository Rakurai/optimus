"""Harness for the directed-execution proofs: the installed ``clo`` in its own process, the
reference platform and a real Git project.

The command spelling (``clo direct review|run|show``) and the JSON field names are provisional:
no external contract is settled. They are spelled in this module and in the field names the
tests read, so settling them changes those places only.

Review document (``clo direct review --base REV --request FILE -o json``)::

    base{requested, commit}  project_head  request  difference{files[{path, change,
    before_sha256, after_sha256}], diff}  protected[{path, sha256}]  inputs[{slot, path,
    sha256}]  settings  seed  scope{allowed_paths}  targets  blockers[{code, message}]
    expected_work  candidate_digest

``targets`` names the domain effects the actual change has: each setting whose value differs from
the base's, ``seed`` when the seed policy differs and ``inputs.<slot>`` when a binding differs.

Grant (written by the operator, never by the proposal)::

    candidate_digest  base_commit  expected_head  allowed_paths  targets  inputs{slot: sha256}
    resources{replicas, outputs}  budget{submissions}

Run (``clo direct run --review FILE --grant FILE --operation ID -o json``) and show
(``clo direct show --iteration ID -o json``) answer with the iteration document::

    operation_id  iteration_id  parent{commit}  requested  actual{files, diff}  inputs  settings
    seed  outcome  attempts[{attempt_id, outcome, submissions[{replica, reference, state}],
    seeds[{replica, location, value}], outputs[{slot, replica, file}], files[{path, sha256,
    status}]}]

``seeds`` are the values the platform realized, one per replica and seed location, whatever the
policy asked for. ``outputs`` has one entry per expected slot; a slot with no file has
``file: null``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from tests.reference_platform.project import ReferenceProject, build, git

PLATFORM_DIR = Path(__file__).parent / "reference_platform"
CLO = Path(sys.executable).parent / "clo"


@dataclass(frozen=True)
class Completed:
    code: int
    stdout: str
    stderr: str

    def json(self) -> dict[str, object]:
        assert self.code == 0, f"exit {self.code}: {self.stderr}"
        document = json.loads(self.stdout)
        assert isinstance(document, dict)
        return document

    def refusal(self) -> dict[str, object]:
        """The ``CLIError`` of a refused command: exit 1 with a JSON object on stderr."""
        assert self.code == 1, f"exit {self.code}: {self.stderr}"
        error = json.loads(self.stderr)
        assert isinstance(error, dict) and isinstance(error["code"], str)
        return error


@dataclass
class Scratch:
    """Everything a process may keep outside the project: ``HOME``, ``TMPDIR`` and the ledger."""

    root: Path
    ledger: Path = field(init=False)
    tmp: Path = field(init=False)

    def __post_init__(self) -> None:
        self.ledger = self.root / "ledger.jsonl"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir(parents=True, exist_ok=True)
        (self.root / "home").mkdir(exist_ok=True)

    def ledger_entries(self) -> list[dict[str, object]]:
        """Everything the platform logged, validations, jobs and evaluations, in order."""
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]

    def _entries(self, kind: str) -> list[dict[str, object]]:
        return [e for e in self.ledger_entries() if e["kind"] == kind]

    def evaluations(self) -> list[dict[str, object]]:
        """Scores the platform was asked for."""
        return self._entries("evaluate")

    def submissions(self) -> list[dict[str, object]]:
        """Jobs the platform really took, whatever Optimus recorded."""
        return self._entries("submit")

    def validations(self) -> int:
        return len(self._entries("validate"))

    def discard_temporary_storage(self, project: Path) -> None:
        """Remove ``TMPDIR`` and every linked worktree, wherever Optimus put it."""
        shutil.rmtree(self.tmp)
        listing = git(project, "worktree", "list", "--porcelain")
        for line in listing.splitlines():
            if line.startswith("worktree ") and Path(line[9:]) != project:
                git(project, "worktree", "remove", "--force", line[9:])


class Cli:
    """The installed ``clo`` console script, one new process per call, with no optimizer
    credential and no ambient variable beyond what a person's shell needs to find it."""

    def __init__(self, project: ReferenceProject, scratch: Scratch) -> None:
        self.project = project
        self.scratch = scratch

    def __call__(
        self, *args: str, fault: str = "", extra_env: dict[str, str] | None = None
    ) -> Completed:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.scratch.root / "home"),
            "TMPDIR": str(self.scratch.tmp),
            "PYTHONPATH": str(PLATFORM_DIR),
            "REFERENCE_LEDGER": str(self.scratch.ledger),
            "GIT_CONFIG_GLOBAL": os.devnull,
            **(extra_env or {}),
        }
        if fault:
            env["REFERENCE_FAULT"] = fault
        done = subprocess.run(
            [str(CLO), *args, "--plugin-dir", str(self.project.root)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            cwd=self.scratch.root,
        )
        return Completed(done.returncode, done.stdout, done.stderr)

    def review(
        self,
        request: dict[str, object],
        *,
        base: str | None = None,
        fault: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> Completed:
        request_file = self.scratch.root / "request.json"
        request_file.write_text(json.dumps(request))
        return self(
            "direct", "review", "--base", base or self.project.base,
            "--request", str(request_file), "-o", "json", fault=fault, extra_env=extra_env,
        )  # fmt: skip

    def run(
        self,
        review: dict[str, object],
        grant: dict[str, object],
        operation: str,
        *,
        fault: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> Completed:
        review_file = self.scratch.root / "review.json"
        grant_file = self.scratch.root / "grant.json"
        review_file.write_text(json.dumps(review))
        grant_file.write_text(json.dumps(grant))
        return self(
            "direct", "run", "--review", str(review_file), "--grant", str(grant_file),
            "--operation", operation, "-o", "json", fault=fault, extra_env=extra_env,
        )  # fmt: skip

    def show(self, iteration_id: str) -> Completed:
        return self("direct", "show", "--iteration", iteration_id, "-o", "json")


def grant_for(review: dict[str, object]) -> dict[str, object]:
    """What an operator who reviewed ``review`` would authorize: exactly that, nothing wider.

    The ``targets`` guard goes when every review carries ``targets``."""
    scope = review["scope"]
    assert isinstance(scope, dict)
    inputs = review["inputs"]
    assert isinstance(inputs, list)
    base = review["base"]
    assert isinstance(base, dict)
    work = review["expected_work"]
    assert isinstance(work, dict)
    grant: dict[str, object] = {
        "candidate_digest": review["candidate_digest"],
        "base_commit": base["commit"],
        "expected_head": review["project_head"],
        "allowed_paths": list(scope["allowed_paths"]),
        "inputs": {item["slot"]: item["sha256"] for item in inputs},
        "resources": {"replicas": work["replicas"], "outputs": work["outputs"]},
        "budget": {"submissions": work["submissions"]},
    }
    if "targets" in review:
        grant["targets"] = review["targets"]
    return grant


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Repo:
    """What a command may not disturb: the checked-out branch, its files and every existing ref."""

    head: str
    refs: dict[str, str]
    status: str
    worktrees: int

    @classmethod
    def capture(cls, root: Path) -> Repo:
        listing = git(root, "for-each-ref", "--format=%(refname) %(objectname)")
        return cls(
            head=git(root, "rev-parse", "HEAD"),
            refs=dict(line.split(" ") for line in listing.splitlines()),
            status=git(root, "status", "--porcelain=v1", "--ignored=no"),
            worktrees=git(root, "worktree", "list", "--porcelain").count("worktree "),
        )

    def undisturbed_by(self, later: Repo) -> bool:
        """Head, files, worktrees and every ref that existed are as they were; new refs may exist."""
        kept = all(later.refs.get(name) == sha for name, sha in self.refs.items())
        return kept and (later.head, later.status) == (self.head, self.status) and (
            later.worktrees == self.worktrees
        )


def make_project(tmp_path: Path) -> tuple[ReferenceProject, Scratch, Cli]:
    project = build(tmp_path / "project")
    scratch = Scratch(tmp_path / "scratch")
    return project, scratch, Cli(project, scratch)


def blob(root: Path, rev: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True, check=True
    ).stdout
