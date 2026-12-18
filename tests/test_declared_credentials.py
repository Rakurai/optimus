"""A name the policy reserves for the optimizer never reaches the platform (#183, R3).

A plugin that declares the policy's ``optimizer.api_key_env`` under ``secrets.scaffold`` is
refused as a declaration conflict before any value is read and before the platform is loaded,
edited or asked to prepare, whether the caller reviews the change or runs it. Every value is
synthetic and the project is a real temporary Git repository.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from clo.core.directed import review, run
from clo.core.secrets import DeclarationError
from clo.models.domain import Blocker
from tests.directed_support import grant_for, make_project
from tests.reference_platform.project import REQUEST, ReferenceProject, git
from tests.reference_platform.refplatform import ReferenceAdapter

RESERVED = "CLO_SYNTHETIC_OPT"
VALUE = "synthetic-optimizer-value"


class Platform:
    """Every call the platform received, in order, and every adapter the caller loaded."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.scaffold_values: list[dict[str, str]] = []
        self.loads = 0

    def load(self, _manifest: object) -> ReferenceAdapter:
        self.loads += 1
        seen = self

        class Recording(ReferenceAdapter):
            def apply_request(self, request: dict[str, object], candidate_dir: Path) -> list[Blocker]:
                seen.calls.append("apply_request")
                return super().apply_request(request, candidate_dir)

            def prepare(self, candidate_dir: Path, context: object) -> object:  # type: ignore[override]
                seen.calls.append("prepare")
                seen.scaffold_values.append(dict(context.env))  # type: ignore[attr-defined]
                return super().prepare(candidate_dir, context)  # type: ignore[arg-type]

            def run(self, *args: object) -> object:  # type: ignore[override]
                seen.calls.append("run")
                return super().run(*args)  # type: ignore[arg-type]

        return Recording()


def _commit_beside_head(project: ReferenceProject, edit: Callable[[Path], None]) -> str:
    """A commit on a side branch, leaving the checked-out branch and its head as they were."""
    root = project.root
    git(root, "checkout", "--quiet", "-b", "side", project.tip)
    edit(root)
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "declare names")
    commit = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "--quiet", "main")
    return commit


def _declare(
    scaffold: list[str], *, optional: list[str] | None = None, policy: str | None
) -> Callable[[Path], None]:
    def edit(root: Path) -> None:
        manifest_path = root / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["secrets"]["scaffold"] = scaffold
        manifest["secrets"]["optional"] = [*manifest["secrets"]["optional"], *(optional or [])]
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        policy_path = root / "clo" / "policy.yaml"
        if policy is None:
            policy_path.unlink()
        else:
            policy_path.write_text(policy)

    return edit


RESERVING_POLICY = f"objective:\n  primary_metric: score\noptimizer:\n  api_key_env: {RESERVED}\n"
PLAIN_POLICY = "objective:\n  primary_metric: score\n"


@pytest.fixture
def conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ReferenceProject, str]:
    project, scratch, _cli = make_project(tmp_path / "conflict")
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.setenv(RESERVED, VALUE)
    base = _commit_beside_head(project, _declare([RESERVED], policy=RESERVING_POLICY))
    return project, base


def test_reviewing_a_plugin_that_declares_the_optimizer_credential_is_refused_untouched(
    conflict: tuple[ReferenceProject, str],
) -> None:
    project, base = conflict
    platform = Platform()

    with pytest.raises(DeclarationError) as refused:
        review(project.root, base, REQUEST, platform.load)

    assert refused.value.code == "DECLARATION_CONFLICT"
    assert RESERVED in str(refused.value)
    assert VALUE not in str(refused.value)
    assert (platform.loads, platform.calls) == (0, [])


def test_running_a_plugin_that_declares_the_optimizer_credential_is_refused_unsubmitted(
    conflict: tuple[ReferenceProject, str],
) -> None:
    project, base = conflict
    clean = Platform()
    reviewed = review(project.root, project.tip, REQUEST, clean.load).model_dump(mode="json")
    grant = grant_for(reviewed)
    reviewed["base"]["commit"] = grant["base_commit"] = base
    platform = Platform()

    with pytest.raises(DeclarationError) as refused:
        run(project.root, reviewed, grant, "op-reserved", platform.load)

    assert refused.value.code == "DECLARATION_CONFLICT"
    assert VALUE not in str(refused.value)
    assert (platform.loads, platform.calls) == (0, [])


def test_the_cli_refuses_the_conflict_as_a_typed_error_without_echoing_the_value(
    tmp_path: Path,
) -> None:
    project, scratch, cli = make_project(tmp_path / "cli")
    base = _commit_beside_head(project, _declare([RESERVED], policy=RESERVING_POLICY))

    done = cli.review(REQUEST, base=base, extra_env={RESERVED: VALUE})

    assert done.refusal()["code"] == "DECLARATION_CONFLICT"
    assert VALUE not in done.stdout + done.stderr
    assert scratch.ledger_entries() == []


@pytest.mark.parametrize("policy", [PLAIN_POLICY, None], ids=["policy_without_optimizer", "no_policy"])
@pytest.mark.parametrize("value", [VALUE, None], ids=["set", "unset"])
def test_a_declared_scaffold_name_reaches_preparation_when_set_and_may_be_shared_with_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str | None, value: str | None
) -> None:
    project, scratch, _cli = make_project(tmp_path / "positive")
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.delenv(RESERVED, raising=False)
    shared = "CLO_SYNTHETIC_SHARED"
    if value is None:
        monkeypatch.delenv(shared, raising=False)
    else:
        monkeypatch.setenv(shared, value)
    base = _commit_beside_head(project, _declare([shared], optional=[shared], policy=policy))
    platform = Platform()

    review(project.root, base, REQUEST, platform.load)

    assert platform.scaffold_values == [{} if value is None else {shared: value}]
