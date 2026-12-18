"""A search's domain-prepared candidates beyond the shared-path proof (#182, R2 and R4).

``tests/test_shared_domain.py`` pins that an exact change and a scripted search take the same
steps. These cover what only a search adds: the policy grant's own validation, a grant a platform
cannot be held to, a baseline that is not submitted, a known failure that keeps its partial output
and a search with no grant. The platform is the offline reference platform and its ledger counts
what was really submitted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from clo.core.git_ops import branch_exists, get_experiment_log
from clo.models.policy import Policy
from tests.directed_support import PLATFORM_DIR, Scratch, blob, sha256
from tests.git_record_support import Plugin, experiment_branch, git, interrupt, seed_plugin
from tests.reference_platform.project import INPUT_BYTES, ReferenceProject, build
from tests.reference_platform.refplatform import PIPELINE
from tests.scripted_run import append_policy, optimize_cli, scripted_run
from tests.test_shared_domain import RUN_ID, Search, controls

OBJECTIVE = "objective:\n  primary_metric: score\n"


def _policy(path: Path, stop: str, grant: str = "") -> Path:
    path.write_text(f"{OBJECTIVE}stop_conditions:\n  max_iterations: 1\n{stop}{grant}")
    return path


@pytest.fixture
def search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Search:
    project: ReferenceProject = build(tmp_path / "search-project")
    scratch = Scratch(tmp_path / "search-scratch")
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.syspath_prepend(str(PLATFORM_DIR))
    policy = _policy(tmp_path / "search-policy.yaml", "  max_abandoned_iterations: 1\n")
    return Search(project, Plugin(project.root, tmp_path / "unused"), scratch, policy)


class TestGrantPolicy:
    def test_an_explicit_zero_and_an_empty_target_list_are_limits_not_absence(self) -> None:
        policy = Policy.model_validate(
            {
                "objective": {"primary_metric": "score"},
                "grant": {"targets": [], "work": {"submissions": 0, "replicas": 1}},
            }
        )

        assert policy.grant is not None
        assert policy.grant.targets == []
        assert policy.grant.work is not None
        assert (policy.grant.work.submissions, policy.grant.work.outputs) == (0, None)

    @pytest.mark.parametrize(
        "grant",
        [
            {"work": {"replicas": -1}},
            {"work": {"replicas": True}},
            {"work": {"replicas": "2"}},
            {"work": {"replicas": 1.5}},
            {"work": {"workers": 2}},
            {"target": ["tint.strength"]},
        ],
        ids=["negative", "bool", "string", "fraction", "unknown_quantity", "unknown_field"],
    )
    def test_a_malformed_grant_is_refused_where_the_policy_is_read(self, grant: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            Policy.model_validate({"objective": {"primary_metric": "score"}, "grant": grant})


def test_a_grant_for_a_platform_that_cannot_prepare_is_refused_before_anything_runs(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path)
    append_policy(plugin, "grant:\n  targets: []\n")

    done = optimize_cli(plugin, "--run-id", RUN_ID, "--output", "json")

    assert done.exit_code == 1
    assert json.loads(done.stderr)["code"] == "GRANT_UNSUPPORTED"
    assert plugin.baseline_evaluations() == 0
    assert not branch_exists(experiment_branch(RUN_ID), cwd=plugin.repo)


def test_a_blocked_baseline_is_not_submitted_and_nothing_is_recorded(
    search: Search, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REFERENCE_FAULT", "resource_blocked")

    scripted, done = search.run(controls({"tint.strength": 0.2}))

    assert done.exit_code == 0, done.stderr
    result = json.loads(done.stdout)
    assert (result["status"], result["completion_reason"]) == ("aborted", "baseline_unusable")
    assert "render pool offline" in result["stop_reason"]
    assert search.scratch.validations() == 1
    assert search.scratch.submissions() == []
    assert scripted.turns == []
    assert not branch_exists(experiment_branch(RUN_ID), cwd=search.project.root)


def test_a_known_failure_keeps_its_partial_output_and_submits_nothing_more(
    search: Search, monkeypatch: pytest.MonkeyPatch
) -> None:
    _policy(search.policy, "  max_abandoned_iterations: 1\n  repair_attempts_cap: 1\n")
    monkeypatch.setenv("REFERENCE_FAULT", "fail_with_partial@2")

    scripted, done = search.run(controls({"tint.strength": 0.2}))

    assert done.exit_code == 0, done.stderr
    assert scripted.kinds("exp-001") == ["opening", "repair"]
    assert "no usable output" in scripted.turns_of("exp-001")[1].text
    (record,) = get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root)
    assert (record.outcome, record.abandon_reason) == ("abandoned", "repair_burnout")
    assert len(search.scratch.submissions()) == 2  # noqa: PLR2004
    assert len(search.scratch.evaluations()) == 1
    [partial] = search.leaf_files("out.txt")
    assert partial.read_bytes().startswith(b"partial ")


def test_without_a_grant_a_candidate_may_affect_any_target_the_platform_names(
    search: Search,
) -> None:
    _policy(search.policy, "")
    base_bytes = blob(search.project.root, search.project.base, PIPELINE)

    _, done = search.run(controls({"tint.strength": 0.2, "sampler.steps": 25}))

    assert done.exit_code == 0, done.stderr
    submitted = search.pipelines_submitted()
    assert submitted[0] == sha256(base_bytes)
    assert len(submitted) == 2  # noqa: PLR2004
    assert submitted[1] != submitted[0]


def _record(leaf: Path) -> dict[str, dict[str, object]]:
    document = json.loads((leaf / ".clo-attempt.json").read_text())
    assert isinstance(document, dict)
    return document


def test_each_execution_keeps_what_was_approved_and_how_it_ended_beside_its_output(
    search: Search,
) -> None:
    _, done = search.run(controls({"tint.strength": 0.2, "sampler.replicas": 2}))

    assert done.exit_code == 0, done.stderr
    output = search.project.root / "clo" / "output" / RUN_ID
    [baseline] = sorted((output / "baseline").glob("attempt-*"))
    [candidate] = sorted((output / "exp-001").glob("attempt-*"))
    first, second = _record(baseline), _record(candidate)
    for record in (first, second):
        assert record["approved"]["inputs"] == [
            {"slot": "source", "path": "inputs/source.txt", "sha256": sha256(INPUT_BYTES)}
        ]
        assert record["attempt"]["outcome"] == "succeeded"
        assert {f["status"] for f in record["attempt"]["files"]} == {"verified"}
    assert second["approved"]["base_commit"] != first["approved"]["base_commit"]
    assert second["approved"]["targets"] == ["sampler.replicas", "tint.strength"]
    assert [(s["replica"], s["location"], s["value"]) for s in second["attempt"]["seeds"]] == [
        (0, "sampler.seed", 1234),
        (1, "sampler.seed", 1234),
    ]
    assert [o["slot"] for o in second["attempt"]["outputs"]] == ["replica-0", "replica-1"]


def test_an_interrupt_after_a_settled_execution_keeps_its_output_and_a_continuation_takes_the_next_attempt(
    search: Search,
) -> None:
    edit = controls({"tint.strength": 0.2})
    with scripted_run(search.plugin, {"exp-001": [edit]}, after_evaluation=interrupt):
        interrupted = optimize_cli(
            search.plugin, "--run-id", RUN_ID, "--from", search.project.base,
            "--policy", str(search.policy), "--output", "json",
        )  # fmt: skip

    assert interrupted.exit_code == 130  # noqa: PLR2004
    assert len(search.scratch.submissions()) == 2  # noqa: PLR2004
    assert get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root) == []
    [first] = search.leaf_files("out.txt")
    output, record = first.read_bytes(), (first.parent / ".clo-attempt.json").read_bytes()
    assert output and record
    orphan = search.project.root / ".clo-worktrees" / f"wt-{RUN_ID}-exp-001"
    orphan.parent.mkdir(exist_ok=True)
    git("worktree", "add", "--detach", str(orphan), experiment_branch(RUN_ID), cwd=search.project.root)
    assert orphan.is_dir()

    with scripted_run(
        search.plugin, {"exp-001": [edit], "exp-002": [edit]}, stop_on=frozenset({"exp-002"})
    ):
        continued = optimize_cli(search.plugin, "--run-id", RUN_ID, "--output", "json")

    assert continued.exit_code == 0, continued.stderr
    assert not orphan.exists()
    assert str(orphan) not in git("worktree", "list", "--porcelain", cwd=search.project.root)
    assert [leaf.parent.name for leaf in search.leaf_files("out.txt")] == ["attempt-001", "attempt-002"]
    assert first.read_bytes() == output
    assert (first.parent / ".clo-attempt.json").read_bytes() == record
    assert len(search.scratch.submissions()) == 3  # noqa: PLR2004


def test_a_halted_execution_keeps_its_record_as_uncertain(
    search: Search, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REFERENCE_FAULT", "raise_after_submit@2")

    _, done = search.run(controls({"tint.strength": 0.2}))

    assert done.exit_code == 2  # noqa: PLR2004
    [leaf] = sorted((search.project.root / "clo" / "output" / RUN_ID / "exp-001").glob("attempt-*"))
    kept = _record(leaf)["attempt"]
    assert kept["outcome"] == "uncertain"
    assert kept["submissions"] == []
    assert "may have been accepted" in str(kept["detail"])
