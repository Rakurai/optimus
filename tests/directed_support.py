"""Harness for the directed-execution proofs: the installed ``clo`` in its own process, the
reference platform and a real Git project.

The command spelling (``clo direct review|run|show``) and the JSON field names below are
provisional: no external contract is settled. They are spelled only in this module and in the
assertions' field names, so settling them changes this file and the field names a test reads.

Review document (``clo direct review --base REV --request FILE -o json``)::

    base{requested, commit}  project_head  request  difference{files[{path, change,
    before_sha256, after_sha256}], diff}  protected[{path, sha256}]  inputs[{slot, path,
    sha256}]  settings  seed  scope{allowed_paths}  blockers[{code, message}]  expected_work
    candidate_digest

Grant (written by the operator, never by the proposal)::

    candidate_digest  base_commit  expected_head  allowed_paths  inputs{slot: sha256}
    resources{replicas, outputs}  budget{submissions}

Run (``clo direct run --review FILE --grant FILE --operation ID -o json``) and show
(``clo direct show --iteration ID -o json``) answer with the iteration document::

    operation_id  iteration_id  parent{commit}  requested  actual{files, diff}  inputs  settings
    seed  outcome  attempts[{attempt_id, outcome, submissions[{replica, reference, state}],
    files[{path, sha256, status}]}]
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from tests.reference_platform.project import ReferenceProject, build, git

PLATFORM_DIR = Path(__file__).parent / "reference_platform"
CLO = Path(sys.executable).parent / "clo"

REFUSALS = {
    "base_changed": "BASE_CHANGED",
    "head_moved": "HEAD_MOVED",
    "candidate_changed": "CANDIDATE_CHANGED",
    "input_replaced": "INPUT_CHANGED",
    "grant_widened": "GRANT_WIDENED",
    "resource_blocked": "RESOURCE_BLOCKED",
    "candidate_blocked": "CANDIDATE_BLOCKED",
}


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

    def error_code(self) -> str:
        assert self.code == 1, f"exit {self.code}: {self.stderr}"
        return str(json.loads(self.stderr)["code"])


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

    def submissions(self) -> list[dict[str, object]]:
        """Jobs the platform really took, whatever Optimus recorded."""
        if not self.ledger.exists():
            return []
        entries = [json.loads(line) for line in self.ledger.read_text().splitlines()]
        return [e for e in entries if e["kind"] == "submit"]

    def validations(self) -> int:
        if not self.ledger.exists():
            return 0
        entries = [json.loads(line) for line in self.ledger.read_text().splitlines()]
        return sum(1 for e in entries if e["kind"] == "validate")

    def discard_temporary_storage(self, project: Path) -> None:
        shutil.rmtree(self.tmp)
        shutil.rmtree(project / ".clo-worktrees", ignore_errors=True)


class Cli:
    """The installed ``clo`` console script, one new process per call, with no optimizer
    credential and no ambient variable beyond what a person's shell needs to find it."""

    def __init__(self, project: ReferenceProject, scratch: Scratch) -> None:
        self.project = project
        self.scratch = scratch

    def __call__(self, *args: str, fault: str = "") -> Completed:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.scratch.root / "home"),
            "TMPDIR": str(self.scratch.tmp),
            "PYTHONPATH": str(PLATFORM_DIR),
            "REFERENCE_LEDGER": str(self.scratch.ledger),
            "GIT_CONFIG_GLOBAL": os.devnull,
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
        self, request: dict[str, object], *, base: str | None = None, fault: str = ""
    ) -> Completed:
        request_file = self.scratch.root / "request.json"
        request_file.write_text(json.dumps(request))
        return self(
            "direct", "review", "--base", base or self.project.base,
            "--request", str(request_file), "-o", "json", fault=fault,
        )  # fmt: skip

    def run(
        self, review: dict[str, object], grant: dict[str, object], operation: str, *, fault: str = ""
    ) -> Completed:
        review_file = self.scratch.root / f"review-{operation}.json"
        grant_file = self.scratch.root / f"grant-{operation}.json"
        review_file.write_text(json.dumps(review))
        grant_file.write_text(json.dumps(grant))
        return self(
            "direct", "run", "--review", str(review_file), "--grant", str(grant_file),
            "--operation", operation, "-o", "json", fault=fault,
        )  # fmt: skip

    def show(self, iteration_id: str) -> Completed:
        return self("direct", "show", "--iteration", iteration_id, "-o", "json")


def grant_for(review: dict[str, object]) -> dict[str, object]:
    """What an operator who reviewed ``review`` would authorize: exactly that, nothing wider."""
    scope = review["scope"]
    assert isinstance(scope, dict)
    inputs = review["inputs"]
    assert isinstance(inputs, list)
    base = review["base"]
    assert isinstance(base, dict)
    return {
        "candidate_digest": review["candidate_digest"],
        "base_commit": base["commit"],
        "expected_head": review["project_head"],
        "allowed_paths": list(scope["allowed_paths"]),
        "inputs": {item["slot"]: item["sha256"] for item in inputs},
        "resources": {"replicas": 1, "outputs": 1},
        "budget": {"submissions": 1},
    }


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
        refs = dict(line.split(" ") for line in listing.splitlines())
        return cls(
            head=git(root, "rev-parse", "HEAD"),
            refs=refs,
            status=git(root, "status", "--porcelain=v1", "--ignored=no"),
            worktrees=git(root, "worktree", "list", "--porcelain").count("worktree "),
        )

    def undisturbed_by(self, later: Repo) -> bool:
        """Head, files and every ref that existed are as they were; new refs are allowed."""
        kept = all(later.refs.get(name) == sha for name, sha in self.refs.items())
        return kept and later.head == self.head and later.status == self.status


def reviewed(cli: Cli, request: dict[str, object], *, fault: str = "") -> dict[str, object]:
    return cli.review(request, fault=fault).json()


def _leave_alone(*_: object) -> None:
    return None


@dataclass
class Case:
    """One way a reviewed execution becomes unauthorized between review and dispatch."""

    refusal: str
    review_fault: str = ""
    run_fault: str = ""
    edit_grant: Callable[[dict[str, object], ReferenceProject], None] = _leave_alone
    edit_review: Callable[[dict[str, object]], None] = _leave_alone
    before_run: Callable[[ReferenceProject], None] = _leave_alone


def make_project(tmp_path: Path) -> tuple[ReferenceProject, Scratch, Cli]:
    project = build(tmp_path / "project")
    scratch = Scratch(tmp_path / "scratch")
    return project, scratch, Cli(project, scratch)


def blob(root: Path, rev: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True, check=True
    ).stdout


def expected_render(base_pipeline: bytes, changes: dict[bytes, bytes], source: bytes) -> bytes:
    """What the reference platform renders: a digest of the executed pipeline bytes, the input
    bytes and the seed, so only the reviewed base plus the exact edit produces these bytes."""
    pipeline = base_pipeline
    for old, new in changes.items():
        assert old in pipeline
        pipeline = pipeline.replace(old, new)
    seed = repr({"policy": "fixed", "value": 1234}).encode()
    return f"render {sha256(pipeline + source + seed)}\n".encode()
