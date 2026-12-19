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

    operation_id  iteration_id  parent{commit}  requested  actual{files, diff}  inputs
    reviewed_settings  reviewed_seed  outcome  attempts[{attempt_id, outcome, reported_settings,
    reported_seed, submissions[{replica, reference, state}],
    seeds[{replica, location, value}], outputs[{slot, replica, file}], files[{path, sha256,
    status}]}]

Recovery, retry and an unchanged repeat (spelling provisional like the rest)::

    clo direct recover --iteration ID -o json
    clo direct retry --iteration ID --attempt ATTEMPT --review FILE --grant FILE -o json
    clo direct review --base REV --unchanged -o json

``--structural`` selects the structural mode of a review. The review then shows the platform's
additional paths in ``scope.structural_paths``, beside ``scope.allowed_paths``, and the operator's
grant lists every path it allows, structural ones included, in ``allowed_paths``. An ordinary
review shows no structural path.

Acceptance of a retained successful attempt (spelling provisional like the rest)::

    clo direct accept --iteration ID --attempt ATTEMPT --expected-main COMMIT
        --acceptance first|advance -o json
    clo direct receipt --iteration ID --attempt ATTEMPT -o json

Both answer with the receipt ``{commit, parent, tree, iteration_id, attempt_id}``, ``accept`` for
the advance it made or the one already made for that identity, ``receipt`` for an existing one only
(a refusal ``RECEIPT_NOT_FOUND`` otherwise). The tree is always the iteration's own
``candidate_tree``; the command takes none.

``recover`` answers with the iteration document, as does ``retry``. ``--unchanged`` reviews the
base as it is, with no request and no edit.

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
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from clo.core import git_ops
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

    def rejections(self) -> list[dict[str, object]]:
        """Submissions the platform refused at the door: no job exists for them."""
        return self._entries("reject")

    def lookups(self) -> list[dict[str, object]]:
        """Receipt lookups the platform answered or refused, whatever Optimus recorded."""
        return self._entries("lookup")

    def journal(self, project: Path, iteration_id: str) -> Path:
        """The platform's own journal in an attempt's claimed leaf (the first attempt)."""
        leaf = project / "clo" / "output" / iteration_id / f"{iteration_id}-attempt-001"
        return leaf / ".reference-journal.json"

    def validations(self) -> int:
        return len(self._entries("validate"))

    def edits(self) -> list[dict[str, object]]:
        """Times the platform's editor really ran, whatever Optimus recorded."""
        return self._entries("edit")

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
        self.env: dict[str, str] = {}
        """Added to every process this client starts, for a knob that outlives one command."""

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
            **self.env,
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
        structural: bool = False,
        fault: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> Completed:
        request_file = self.scratch.root / "request.json"
        request_file.write_text(json.dumps(request))
        return self(
            "direct", "review", "--base", base or self.project.base,
            "--request", str(request_file), *(["--structural"] if structural else []),
            "-o", "json", fault=fault, extra_env=extra_env,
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

    def review_unchanged(
        self, *, base: str | None = None, extra_env: dict[str, str] | None = None
    ) -> Completed:
        return self(
            "direct", "review", "--base", base or self.project.base, "--unchanged", "-o", "json",
            extra_env=extra_env,
        )  # fmt: skip

    def recover(
        self, iteration_id: str, *, fault: str = "", extra_env: dict[str, str] | None = None
    ) -> Completed:
        return self(
            "direct", "recover", "--iteration", iteration_id, "-o", "json",
            fault=fault, extra_env=extra_env,
        )  # fmt: skip

    def retry(
        self,
        iteration_id: str,
        attempt_id: str,
        review: dict[str, object],
        grant: dict[str, object],
        *,
        fault: str = "",
    ) -> Completed:
        review_file = self.scratch.root / "review.json"
        grant_file = self.scratch.root / "grant.json"
        review_file.write_text(json.dumps(review))
        grant_file.write_text(json.dumps(grant))
        return self(
            "direct", "retry", "--iteration", iteration_id, "--attempt", attempt_id,
            "--review", str(review_file), "--grant", str(grant_file), "-o", "json", fault=fault,
        )  # fmt: skip

    def show(self, iteration_id: str) -> Completed:
        return self("direct", "show", "--iteration", iteration_id, "-o", "json")

    def accept(
        self,
        iteration_id: str,
        attempt_id: str,
        expected_main: str,
        acceptance: str = "advance",
    ) -> Completed:
        return self(
            "direct", "accept", "--iteration", iteration_id, "--attempt", attempt_id,
            "--expected-main", expected_main, "--acceptance", acceptance, "-o", "json",
        )  # fmt: skip

    def receipt(self, iteration_id: str, attempt_id: str) -> Completed:
        return self(
            "direct", "receipt", "--iteration", iteration_id, "--attempt", attempt_id, "-o", "json"
        )


def grant_for(review: dict[str, object]) -> dict[str, object]:
    """What an operator who reviewed ``review`` would authorize: exactly that, nothing wider."""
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
        "allowed_paths": [*scope["allowed_paths"], *scope.get("structural_paths", [])],
        "targets": review["targets"],
        "inputs": {item["slot"]: item["sha256"] for item in inputs},
        "resources": {"replicas": work["replicas"], "outputs": work["outputs"]},
        "budget": {"submissions": work["submissions"]},
    }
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


def clone_project(project: ReferenceProject, target: Path) -> ReferenceProject:
    """A fresh clone that holds no media and only the history a remote would transfer.

    ``--no-local`` makes Git transfer only the objects the refs reach, as a remote would, so the
    clone holds the tree only if the history carries it. Iteration history stays on remote-tracking
    refs, as for a real clone. Ignored inputs are not copied.
    """
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(
        ["git", "clone", "--quiet", "--no-local", str(project.root), str(target)],
        check=True,
        capture_output=True,
        env=env,
    )
    git(target, "config", "user.name", "Reference")
    git(target, "config", "user.email", "reference@example.invalid")
    assert not (target / "inputs").exists(), "the clone must hold no media"
    return ReferenceProject(root=target, base=project.base, tip=project.tip)


def rewrite_record(root: Path, iteration: str, **changes: object) -> None:
    """Commit a tampered copy of the iteration's record on top of its branch, as a forged or
    damaged history would present it."""
    branch = f"clo/directed/{iteration}"
    tip = git(root, "rev-parse", f"refs/heads/{branch}")
    document = json.loads(git(root, "show", f"{tip}:iteration.json"))
    document.update(changes)
    git_ops.commit_record(
        branch=branch,
        files={"iteration.json": (json.dumps(document, indent=2) + "\n").encode()},
        message="rewritten by the test",
        tip=tip,
        cwd=root,
    )


def tree_after(root: Path, base: str, edits: dict[str, bytes | None]) -> str:
    """The Git tree id of ``base`` with each ``edits`` path set to its bytes (a regular file) or
    removed (``None``), worked out with plain Git in a throwaway clone.

    This is the expected answer, independent of Optimus: nothing is written to ``root``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
        }
        work = Path(tmp) / "clone"
        subprocess.run(
            ["git", "clone", "--quiet", "--no-checkout", str(root), str(work)],
            check=True,
            capture_output=True,
            env=env,
        )

        def plumb(*args: str, data: bytes | None = None) -> str:
            done = subprocess.run(
                ["git", "-C", str(work), *args], env=env, input=data, capture_output=True, check=True
            )
            return done.stdout.decode().strip()

        plumb("read-tree", base)
        for name, content in sorted(edits.items()):
            if content is None:
                plumb("update-index", "--force-remove", name)
            else:
                blob = plumb("hash-object", "-w", "--stdin", data=content)
                plumb("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
        return plumb("write-tree")


@dataclass
class World:
    """One project, scratch storage and the installed CLI, with the common authorized review."""

    project: ReferenceProject
    scratch: Scratch
    cli: Cli

    @property
    def root(self) -> Path:
        return self.project.root

    def authorized(self, request: dict[str, object]) -> tuple[dict, dict]:
        review = self.cli.review(request).json()
        return review, grant_for(review)

    def jobs(self) -> int:
        return len(self.scratch.submissions())

    def only_iteration(self) -> str:
        """The identity of the one iteration the project retains, found with ``direct list``."""
        listed = json.loads(self.cli("direct", "list", "-o", "json").stdout)
        [found] = listed
        return str(found["iteration_id"])
