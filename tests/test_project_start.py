"""Start an empty project with its registered platform before any workflow (#216 revision 1; R1-R4).

The platform is installed the way a consumer's is: a ``clo.platforms`` entry point in a
``.dist-info`` on the new process's path. Every command is the installed ``clo`` in its own process
and every claim about history is read back with Git.

The command spelling ``clo direct start --platform NAME --project NAME`` and the JSON field names
``commit``, ``platform`` and ``project`` are provisional: the revision names no command beyond
``clo direct``. They are spelled in ``start`` and ``STARTED_FIELDS`` only.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from clo.core import publication
from clo.models.manifest import Manifest
from tests.directed_support import PLATFORM_DIR, Cli, Completed, Scratch
from tests.reference_platform.project import ReferenceProject
from tests.reference_platform.refplatform import REGISTERED_NAME

STARTED_FIELDS = ("commit", "platform", "project")
IDENTITY = {
    "GIT_AUTHOR_NAME": "Person",
    "GIT_AUTHOR_EMAIL": "person@example.invalid",
    "GIT_COMMITTER_NAME": "Person",
    "GIT_COMMITTER_EMAIL": "person@example.invalid",
}
PLAIN = "plain"
"""A registered platform that offers no ``bootstrap``."""

Start = Callable[..., Completed]


def git(root: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        capture_output=True,
        text=True,
        check=False,
    )
    assert not check or done.returncode == 0, done.stderr
    return done.stdout.rstrip("\n")


def install_platforms(site: Path) -> None:
    """What installing a distribution leaves on ``sys.path``: only its metadata, the modules
    being the reference platform's and Optimus's own."""
    info = site / "reference_platforms-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: reference-platforms\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        "[clo.platforms]\n"
        f"{REGISTERED_NAME} = refplatform:ReferenceAdapter\n"
        f"{PLAIN} = clo.adapters.cli_subprocess:CLISubprocessAdapter\n"
    )


@pytest.fixture
def scratch(tmp_path: Path) -> Scratch:
    install_platforms(tmp_path / "site")
    return Scratch(tmp_path / "scratch")


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def start(scratch: Scratch, empty: Path) -> Start:
    cli = Cli(ReferenceProject(root=empty, base="", tip=""), scratch)
    path = f"{scratch.root.parent / 'site'}{os.pathsep}{PLATFORM_DIR}"

    def run(
        platform: str = REGISTERED_NAME,
        project: str = "poster-art",
        *,
        fault: str = "",
        output: str = "json",
    ) -> Completed:
        return cli(
            "direct", "start", "--platform", platform, "--project", project, "-o", output,
            fault=fault, extra_env={"PYTHONPATH": path, **IDENTITY},
        )  # fmt: skip

    return run


def reopen(empty: Path, scratch: Scratch) -> Completed:
    """A different process reads the project the way an existing directed command does."""
    return Cli(ReferenceProject(root=empty, base="", tip=""), scratch)("direct", "list", "-o", "json")


def test_start_leaves_one_marker_at_main_that_a_new_process_reopens(
    start: Start, empty: Path, scratch: Scratch
) -> None:
    started = start().json()

    assert set(STARTED_FIELDS) <= started.keys()
    assert (started["platform"], started["project"]) == (REGISTERED_NAME, "poster-art")
    commit = started["commit"]
    assert git(empty, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert git(empty, "rev-parse", "refs/heads/main") == commit
    assert git(empty, "rev-list", "--all").split() == [commit]
    assert git(empty, "status", "--porcelain=v1", "--ignored=matching") == ""
    assert git(empty, "ls-tree", "-r", "--name-only", commit) == "clo/manifest.json"
    assert "CLO-Publication-" not in git(empty, "log", "-1", "--format=%B", commit)
    manifest = Manifest.model_validate_json((empty / "clo" / "manifest.json").read_text())
    assert (manifest.id, manifest.name, manifest.platform) == ("poster-art", "poster-art", "reference")
    assert manifest.secrets.optional == ["REF_RUNNER_KEY"]
    assert sorted(p.name for p in (empty / "clo").iterdir()) == ["manifest.json"]
    assert scratch.ledger_entries() == []

    listed = reopen(empty, scratch)
    assert listed.code == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    assert git(empty, "rev-parse", "refs/heads/main") == commit


def test_the_starting_marker_is_not_an_accepted_result(start: Start, empty: Path) -> None:
    commit = str(start().json()["commit"])
    tree = git(empty, "rev-parse", f"{commit}^{{tree}}")

    publication.preflight(empty, base=commit, tree=tree, acceptance="first")
    with pytest.raises(publication.PublicationError) as refused:
        publication.preflight(empty, base=commit, tree=tree, acceptance="advance")

    assert refused.value.code == "NOT_ESTABLISHED"


def test_text_output_names_the_starting_commit_platform_and_project(
    start: Start, empty: Path
) -> None:
    done = start(output="text")

    assert done.code == 0, done.stderr
    commit = git(empty, "rev-parse", "refs/heads/main")
    assert commit in done.stdout
    assert REGISTERED_NAME in done.stdout
    assert "poster-art" in done.stdout


@pytest.mark.parametrize(
    ("platform", "project", "fault"),
    [
        pytest.param("not-installed", "poster-art", "", id="unknown-platform"),
        pytest.param(PLAIN, "poster-art", "", id="platform-without-bootstrap"),
        pytest.param(
            REGISTERED_NAME, "poster-art", "bootstrap_foreign_platform", id="declares-another-platform"
        ),
        pytest.param(REGISTERED_NAME, "", "", id="blank-project-name"),
    ],
)
def test_a_start_that_cannot_proceed_leaves_no_marker(
    start: Start, empty: Path, platform: str, project: str, fault: str
) -> None:
    refused = start(platform, project, fault=fault).refusal()

    assert refused["message"]
    assert git(empty, "rev-parse", "--verify", "-q", "refs/heads/main", check=False) == ""
    assert not (empty / "clo").exists()


def test_starting_again_changes_nothing_that_exists(
    start: Start, empty: Path, scratch: Scratch
) -> None:
    commit = start().json()["commit"]
    (empty / "notes.txt").write_text("unrelated work\n")
    (empty / "clo" / "manifest.json").write_text("{}\n")
    before = git(empty, "for-each-ref", "--format=%(refname) %(objectname)")

    start("reference", "another-project").refusal()

    assert git(empty, "for-each-ref", "--format=%(refname) %(objectname)") == before
    assert git(empty, "rev-parse", "refs/heads/main") == commit
    assert (empty / "notes.txt").read_text() == "unrelated work\n"
    assert (empty / "clo" / "manifest.json").read_text() == "{}\n"
    assert json.loads(git(empty, "show", f"{commit}:clo/manifest.json"))["id"] == "poster-art"
    assert scratch.ledger_entries() == []
