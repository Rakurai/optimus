"""Starting a run never deletes or overwrites an output claim it does not own (#105 R2, R5).

A location already holding bytes is a claim. Optimus refuses it before any execution, with a reason
that names the location. Only what a killed attempt of this very run left behind (a registered
worktree for that attempt) is discarded on restart; that cleanup is covered by
``tests/test_interrupted_run.py``.

Every test runs the real loop on the scripted loopback conversation with synthetic data.
"""

from __future__ import annotations

from pathlib import Path

from clo.core.git_ops import add_and_commit
from clo.models.experiment import RunStatus
from tests.git_record_support import Plugin, branch_commits, experiment_branch, seed_plugin, steps
from tests.git_record_support import leave_killed_attempt, run_optimization

RUN = "claimed"
EARLIER = b"\x00earlier claim\xff"


def _seed_claim(plugin: Plugin, *parts: str) -> Path:
    leaf = plugin.repo / "clo" / "output" / RUN / Path(*parts)
    leaf.parent.mkdir(parents=True, exist_ok=True)
    leaf.write_bytes(EARLIER)
    return leaf


class TestAnExistingBaselineClaimIsRefusedBeforeAnyExecution:
    def test_the_claim_survives_and_nothing_is_executed_or_recorded(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        claim = _seed_claim(plugin, "baseline", "result.bin")

        result = run_optimization(plugin, RUN, {"exp-001": [steps(5)]})

        assert result.status == RunStatus.aborted
        assert "baseline" in (result.stop_reason or "")
        assert "claimed" in (result.stop_reason or "")
        assert claim.read_bytes() == EARLIER
        assert plugin.evaluated_dirs() == []
        assert not (plugin.repo / ".clo-worktrees").exists() or not list(
            (plugin.repo / ".clo-worktrees").iterdir()
        )
        assert experiment_branch(RUN) not in _branches(plugin)


class TestAnExistingCandidateClaimIsRefusedBeforeItsExecution:
    def test_a_new_run_refuses_a_claimed_first_experiment_and_keeps_the_claim(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        claim = _seed_claim(plugin, "exp-001", "attempt-1", "result.bin")
        before = len(plugin.evaluated_dirs())

        result = run_optimization(plugin, RUN, {"exp-001": [steps(5)]})

        assert result.status == RunStatus.aborted
        assert "exp-001" in (result.stop_reason or "")
        assert "claimed" in (result.stop_reason or "")
        assert claim.read_bytes() == EARLIER
        assert len(plugin.evaluated_dirs()) == before + 1  # the baseline only
        assert len(branch_commits(plugin, experiment_branch(RUN))) == 2

    def test_a_continued_run_refuses_a_claimed_next_experiment_and_keeps_every_earlier_claim(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, RUN, {"exp-001": [steps(7)]})
        (plugin.repo / "clo" / "policy.yaml").write_text(
            (plugin.repo / "clo" / "policy.yaml").read_text().replace("1", "2", 1)
        )
        add_and_commit("allow more", cwd=plugin.repo)
        earlier = {
            p: p.read_bytes() for p in (plugin.repo / "clo" / "output" / RUN).rglob("*") if p.is_file()
        }
        claim = _seed_claim(plugin, "exp-002", "attempt-1", "result.bin")
        evaluated = len(plugin.evaluated_dirs())

        result = run_optimization(plugin, RUN, {"exp-002": [steps(5)]})

        assert result.status == RunStatus.aborted
        assert "exp-002" in (result.stop_reason or "")
        assert claim.read_bytes() == EARLIER
        assert {p: p.read_bytes() for p in earlier} == earlier
        assert len(plugin.evaluated_dirs()) == evaluated

    def test_an_owned_killed_attempt_is_still_discarded_while_a_foreign_claim_is_not(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, RUN, {"exp-001": [steps(7)]})
        (plugin.repo / "clo" / "policy.yaml").write_text(
            (plugin.repo / "clo" / "policy.yaml").read_text().replace("1", "3", 1)
        )
        add_and_commit("allow more", cwd=plugin.repo)
        leave_killed_attempt(plugin, RUN, "exp-002")
        foreign = _seed_claim(plugin, "exp-003", "result.bin")

        result = run_optimization(plugin, RUN, {"exp-002": [steps(5)], "exp-003": [steps(4)]})

        assert foreign.read_bytes() == EARLIER
        assert result.status == RunStatus.aborted
        assert "exp-003" in (result.stop_reason or "")
        assert [e.experiment_id for e in result.experiments] == ["exp-001", "exp-002"]


def _branches(plugin: Plugin) -> list[str]:
    from clo.core.git_ops import list_branches

    return list_branches("*", cwd=plugin.repo)
