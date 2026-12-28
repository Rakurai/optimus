"""``clo start`` creates an empty project's repository; the first change on it then works."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.cli.app import app
from clo.models.manifest import Manifest, SecretsConfig
from tests.git_record_support import (
    MANIFEST,
    git,
)

PLATFORM = "tests.test_project_start:BootstrapAdapter"
NEEDS_A_KEY = "tests.test_project_start:NeedsAKeyAdapter"
BAD_NAME = "tests.test_project_start:BadNameAdapter"
PLAIN = "clo.adapters.cli_subprocess:CLISubprocessAdapter"
runner = CliRunner(mix_stderr=False)


class BootstrapAdapter(CLISubprocessAdapter):
    def bootstrap(self, project_name: str) -> Manifest:
        return Manifest.model_validate(
            {**MANIFEST, "id": project_name, "name": project_name, "platform": PLATFORM}
        )


class NeedsAKeyAdapter(CLISubprocessAdapter):
    def bootstrap(self, project_name: str) -> Manifest:
        return Manifest.model_validate(
            {
                **MANIFEST,
                "id": project_name,
                "name": project_name,
                "platform": NEEDS_A_KEY,
                "secrets": {"required": ["POSTER_PLATFORM_KEY"]},
            }
        )


class BadNameAdapter(CLISubprocessAdapter):
    def bootstrap(self, project_name: str) -> Manifest:
        """A manifest that skips validation, as an adapter that builds one by hand could."""
        return Manifest.model_construct(
            id=project_name,
            name=project_name,
            platform=BAD_NAME,
            secrets=SecretsConfig.model_construct(required=["NOT-A-NAME"]),
        )


def start(root: Path, platform: str = PLATFORM) -> object:
    return runner.invoke(
        app,
        ["start", "--platform", platform, "--project", "poster", "-d", str(root), "-o", "json"],
    )


def test_start_commits_only_the_manifest_on_main_and_excludes_run_directories(
    tmp_path: Path,
) -> None:
    done = start(tmp_path)

    assert done.exit_code == 0, done.stderr  # type: ignore[attr-defined]
    commit = json.loads(done.stdout)["commit"]  # type: ignore[attr-defined]
    assert git("symbolic-ref", "HEAD", cwd=tmp_path) == "refs/heads/main"
    assert git("rev-list", "--all", cwd=tmp_path).split() == [commit]
    assert git("ls-tree", "-r", "--name-only", commit, cwd=tmp_path) == "clo/manifest.json"
    assert "CLO-" not in git("log", "-1", "--format=%B", commit, cwd=tmp_path)
    manifest = Manifest.model_validate_json((tmp_path / "clo" / "manifest.json").read_text())
    assert (manifest.id, manifest.platform) == ("poster", PLATFORM)
    exclude = (tmp_path / ".git" / "info" / "exclude").read_text()
    assert "clo/output/" in exclude and ".clo-worktrees/" in exclude
    (tmp_path / "clo" / "output").mkdir()
    (tmp_path / "clo" / "output" / "x").write_text("x")
    assert git("status", "--porcelain", cwd=tmp_path) == ""


@pytest.mark.parametrize("existing", [".git", "clo", "plain"])
def test_start_refuses_before_writing(tmp_path: Path, existing: str) -> None:
    if existing != "plain":
        (tmp_path / existing).mkdir()
    before = sorted(p.name for p in tmp_path.iterdir())

    done = start(tmp_path, PLAIN if existing == "plain" else PLATFORM)

    assert done.exit_code == 1  # type: ignore[attr-defined]
    assert json.loads(done.stderr)["code"] == "START_REFUSED"  # type: ignore[attr-defined]
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_a_start_that_git_rejects_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setenv("GIT_AUTHOR_NAME", "")
        done = start(tmp_path)
    assert json.loads(done.stderr)["code"] == "GIT_FAILED"  # type: ignore[attr-defined]
    assert list(tmp_path.iterdir()) == []

    assert start(tmp_path).exit_code == 0  # type: ignore[attr-defined]


def test_start_commits_a_manifest_whose_required_names_are_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("POSTER_PLATFORM_KEY", raising=False)

    done = start(tmp_path, NEEDS_A_KEY)

    assert done.exit_code == 0, done.stderr  # type: ignore[attr-defined]
    manifest = Manifest.model_validate_json((tmp_path / "clo" / "manifest.json").read_text())
    assert manifest.secrets.required == ["POSTER_PLATFORM_KEY"]


def test_start_refuses_an_invalid_required_name_and_writes_nothing(tmp_path: Path) -> None:
    done = start(tmp_path, BAD_NAME)

    assert done.exit_code == 1  # type: ignore[attr-defined]
    assert json.loads(done.stderr)["code"] == "START_REFUSED"  # type: ignore[attr-defined]
    assert list(tmp_path.iterdir()) == []
