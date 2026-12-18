"""Controls for the directed-execution proofs: they pass on the product as it is.

They show the harness is trustworthy before any directed behavior exists: the project is a real,
reproducible Git history with an older base, the installed CLI runs in a credential-free process,
and the platform's ledger counts a real submission, including one whose acknowledgement is lost.
Without them a test that expects zero submissions would pass against a harness that cannot see one.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.directed_support import CLO, Repo, blob, expected_render, make_project
from tests.reference_platform.project import INPUT_BYTES, REQUEST, build, git


def test_project_is_reproducible_real_git_with_an_older_base(tmp_path: Path) -> None:
    first = build(tmp_path / "first")
    second = build(tmp_path / "second")

    assert (first.base, first.tip) == (second.base, second.tip)
    assert git(first.root, "merge-base", "--is-ancestor", first.base, first.tip) == ""
    assert '"steps": 20' in git(first.root, "show", f"{first.base}:workflow/pipeline.json")
    assert '"steps": 30' in git(first.root, "show", f"{first.tip}:workflow/pipeline.json")
    assert git(first.root, "check-ignore", "inputs/source.txt") == "inputs/source.txt"


def test_installed_cli_keeps_existing_commands() -> None:
    done = subprocess.run([str(CLO), "--help"], capture_output=True, text=True, check=True)

    for command in ("evaluate", "optimize", "history", "show", "apply"):
        assert command in done.stdout


def test_ledger_counts_one_submission_from_the_installed_cli(tmp_path: Path) -> None:
    project, scratch, cli = make_project(tmp_path)
    before = Repo.capture(project.root)

    done = cli("evaluate", "-o", "json")

    assert done.code == 0, done.stderr
    assert len(scratch.submissions()) == 1
    assert before.undisturbed_by(Repo.capture(project.root))


def test_ledger_still_counts_a_job_whose_acknowledgement_is_lost(tmp_path: Path) -> None:
    _, scratch, cli = make_project(tmp_path)

    done = cli("evaluate", "-o", "json", fault="die_after_submit")

    assert done.code != 0
    assert len(scratch.submissions()) == 1


def test_reference_platform_edit_and_render_match_the_oracles_the_proofs_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clo.models.evaluation import ExecutionConfig
    from clo.models.manifest import Manifest
    from tests.reference_platform.refplatform import ReferenceAdapter

    project, scratch, _ = make_project(tmp_path)
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.delenv("REFERENCE_FAULT", raising=False)
    candidate = tmp_path / "candidate"
    git(project.root, "worktree", "add", "--quiet", "--detach", str(candidate), project.base)
    manifest = Manifest.model_validate_json((candidate / "clo" / "manifest.json").read_text())
    adapter = ReferenceAdapter()

    adapter.apply_request(REQUEST, candidate, manifest)

    edit = git(candidate, "diff", "-U0", "--", "workflow/pipeline.json")
    assert '-      "strength": 0.0' in edit.splitlines()
    assert '+      "strength": 0.2' in edit.splitlines()
    base_bytes = blob(project.root, project.base, "workflow/pipeline.json")
    changed = (candidate / "workflow/pipeline.json").read_bytes()
    assert changed == base_bytes.replace(b'"strength": 0.0', b'"strength": 0.2')
    config = ExecutionConfig(
        policy_path=candidate / "clo" / "policy.yaml",
        trace_dir=candidate / "clo" / "traces",
        project_dir=project.root,
        experiment_id="iteration-x",
        attempt_id="attempt-x",
        output_dir=project.root / "clo" / "output" / "iteration-x" / "attempt-x",
    )
    receipt = adapter.execute(candidate, project.root, manifest, config)
    [out] = [f for f in receipt["files"] if f.endswith("out.txt")]
    expected = expected_render(base_bytes, {b'"strength": 0.0': b'"strength": 0.2'}, INPUT_BYTES)
    assert (project.root / out).read_bytes() == expected
    assert [e["durable_at_submit"] for e in scratch.submissions()] == [False]
