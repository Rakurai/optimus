"""Follow one measurement into Git and back (#122 revision 1; R1-R4).

Every scenario is produced by the real ``optimize`` on the scripted conversation and read back
through ``clo`` in a real ``file://`` clone, whose only run refs are remote-tracking, and through
Git itself. Expected scores, metric vectors and statuses are written in each scenario's script;
expected commit ids and diffs come from Git, never from ``clo``.

Scenario ``run-hist`` (``tests/constraint_support.py``): the baseline scores 0.5 with latency 9.
A (0.7, latency 5, ``safety`` passed) is eligible. B (0.9, latency 3, ``safety`` failed) is
measured and ineligible. C (0.6, latency 6, ``safety`` passed) starts from A, not from B, and is a
regression. Each adds or changes different files. Scenario ``run-base`` has only the baseline
eligible and a baseline score of zero.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import commit_baseline, commit_experiment
from tests.constraint_support import observing, seed_constrained, state, state_text
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    Edit,
    Plugin,
    both,
    delete,
    fresh_clone,
    git,
    legacy_branch,
    seed_plugin,
    steps,
    working_tree_bytes,
    write,
)
from tests.scripted_run import append_policy, optimize_cli, scripted_run

RUN = "run-hist"
BASE_RUN = "run-base"
PARTIAL_RUN = "run-0-partial"
EVIDENCE_A = f"clo/output/{RUN}/exp-001/attempt-001/result.bin"
EVIDENCE_C = f"clo/output/{RUN}/exp-003/attempt-001/render.png"

BASELINE_STATE = state_text(0.5, metrics={"latency": 9.0}, safety="passed")
A_STATE = state_text(0.7, EVIDENCE_A, metrics={"latency": 5.0}, safety="passed")
C_STATE = state_text(0.6, EVIDENCE_C, metrics={"latency": 6.0}, safety="passed")
A_VECTOR = {"score": 0.7, "latency": 5.0}
B_VECTOR = {"score": 0.9, "latency": 3.0}
C_VECTOR = {"score": 0.6, "latency": 6.0}
BASELINE_VECTOR = {"score": 0.5, "latency": 9.0}

EDIT_A = both(
    state(0.7, EVIDENCE_A, metrics={"latency": 5.0}, safety="passed"),
    write("surfaces/a.yaml", "a: 1\n"),
)
EDIT_B = both(
    state(0.9, metrics={"latency": 3.0}, safety="failed"), write("surfaces/b.yaml", "b: 1\n")
)
EDIT_C = both(
    state(0.6, EVIDENCE_C, metrics={"latency": 6.0}, safety="passed"),
    steps(7),
    write("surfaces/c.yaml", "c: 1\n"),
)
EDIT_D = both(
    state(0.65, metrics={"latency": 5.5}, safety="passed"), write("surfaces/d.yaml", "d: 1\n")
)


def _sha(repo: Path, ref: str, trailer: str) -> str:
    """The commit on ``ref`` whose message carries ``trailer``, found by Git alone."""
    return git("log", "--format=%H", "-1", "--fixed-strings", f"--grep={trailer}", ref, cwd=repo)


def _experiment(repo: Path, ref: str, experiment_id: str) -> str:
    return _sha(repo, ref, f"CLO-Experiment: {experiment_id}")


def _baseline(repo: Path, ref: str) -> str:
    return _sha(repo, ref, "CLO-Baseline: measured")


_runner = CliRunner(mix_stderr=False)


def _cli(root: Path, command: str, *args: str) -> Result:
    return _runner.invoke(app, [command, "--plugin-dir", str(root), *args])


def _json(done: Result) -> object:
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


def _show(root: Path, experiment_id: str, run: str = RUN) -> dict[str, object]:
    data = _json(_cli(root, "show", experiment_id, "--run", run, "-o", "json"))
    assert isinstance(data, dict)
    return data


def _show_text(root: Path, experiment_id: str, run: str = RUN) -> str:
    done = _cli(root, "show", experiment_id, "--run", run)
    assert done.exit_code == 0, done.stderr
    return done.stdout


def _runs(root: Path) -> list[dict[str, object]]:
    data = _json(_cli(root, "runs", "-o", "json"))
    assert isinstance(data, list)
    return data


def _listed_paths(text: str) -> list[str]:
    """The paths a text ``show`` lists under ``Changed paths:``, one indented line each."""
    lines = text.splitlines()
    start = lines.index("Changed paths:") + 1
    listed: list[str] = []
    for line in lines[start:]:
        if not line.startswith("  "):
            break
        listed.append(line.strip())
    return listed


def _line(text: str, label: str) -> str:
    (found,) = [ln for ln in text.splitlines() if ln.startswith(f"{label}:")]
    return found


@dataclass
class History:
    plugin: Plugin
    read_clone: Path
    apply_clone: Path
    a: str = ""
    b: str = ""
    c: str = ""
    baseline: str = ""


@pytest.fixture(scope="class")
def history(tmp_path_factory: pytest.TempPathFactory) -> History:
    """Run A, B and C once; clone the result twice before any test continues the run."""
    root = tmp_path_factory.mktemp("history")
    plugin = seed_constrained(root, BASELINE_STATE, max_iterations=3)
    script = {"exp-001": [EDIT_A], "exp-002": [EDIT_B], "exp-003": [EDIT_C]}
    with scripted_run(
        plugin,
        script,
        hypotheses={f"exp-00{i}": [f"hypothesis {n}"] for i, n in enumerate("ABC", 1)},
        lessons={f"exp-00{i}": f"lesson {n}" for i, n in enumerate("ABC", 1)},
    ):
        done = optimize_cli(plugin, "--run-id", RUN, "--output", "json")
    assert done.exit_code == 0, done.stderr
    legacy_branch(plugin, PARTIAL_RUN, "0.9")
    branch = f"clo/experiments/{RUN}"
    return History(
        plugin,
        fresh_clone(plugin, root / "read"),
        fresh_clone(plugin, root / "apply"),
        a=_experiment(plugin.repo, branch, "exp-001"),
        b=_experiment(plugin.repo, branch, "exp-002"),
        c=_experiment(plugin.repo, branch, "exp-003"),
        baseline=_baseline(plugin.repo, branch),
    )


def _remote(run: str = RUN) -> str:
    return f"origin/clo/experiments/{run}"


class TestAFreshCloneShowsWhatEachMeasurementWasComparedWith:
    """R2, R3, R4: C is read against A, the revision it started from, not against B."""

    def test_history_keeps_every_measured_result_in_order_including_the_ineligible_one(
        self, history: History
    ) -> None:
        listed = _json(_cli(history.read_clone, "history", "--run", RUN, "-o", "json"))

        assert isinstance(listed, list)
        assert [r["experiment_id"] for r in listed] == ["exp-001", "exp-002", "exp-003"]
        assert {r["outcome"] for r in listed} == {"measured"}
        assert [r["eligible"] for r in listed] == [True, False, True]
        assert listed[1]["constraints"] == {"safety": "failed"}
        assert listed[1]["primary_after"] == 0.9
        text = _cli(history.read_clone, "history", "--run", RUN).stdout
        (b_line,) = [ln for ln in text.splitlines() if "exp-002" in ln]
        assert "safety=failed" in b_line

    def test_c_names_a_as_its_comparison_while_git_ancestry_still_runs_through_b(
        self, history: History
    ) -> None:
        shown = _show(history.read_clone, "exp-003")

        assert shown["commit_sha"] == history.c
        assert shown["measured_parent"] == history.a
        assert len(str(shown["measured_parent"])) == 40
        git("merge-base", "--is-ancestor", history.b, history.c, cwd=history.read_clone)
        assert git("rev-parse", f"{history.c}^", cwd=history.read_clone) == history.b

    def test_c_carries_both_scores_both_complete_vectors_constraints_and_its_own_words(
        self, history: History
    ) -> None:
        shown = _show(history.read_clone, "exp-003")

        assert (shown["run_id"], shown["experiment_id"], shown["outcome"]) == (
            RUN,
            "exp-003",
            "measured",
        )
        assert (shown["primary_metric"], shown["primary_before"], shown["primary_after"]) == (
            "score",
            0.7,
            0.6,
        )
        assert shown["metrics_before"] == A_VECTOR
        assert shown["metrics_after"] == C_VECTOR
        assert shown["constraints"] == {"safety": "passed"}
        assert shown["eligible"] is True
        assert (shown["hypothesis"], shown["lesson"]) == ("hypothesis C", "lesson C")

    def test_c_lists_the_changed_paths_and_exact_hunks_of_git_diff_a_to_c(
        self, history: History
    ) -> None:
        clone = history.read_clone
        shown = _show(clone, "exp-003")

        paths = git("diff", "--name-only", history.a, history.c, cwd=clone).splitlines()
        assert paths == ["surfaces/c.yaml", "surfaces/sampler.yaml", "surfaces/state.yaml"]
        assert shown["changed_paths"] == paths
        diff = git("diff", history.a, history.c, cwd=clone)
        assert str(shown["diff"]).rstrip("\n") == diff
        assert "surfaces/b.yaml" not in str(shown["diff"])
        assert "surfaces/a.yaml" not in str(shown["diff"])

    def test_the_text_output_carries_the_same_comparison_vectors_paths_and_hunks(
        self, history: History
    ) -> None:
        clone = history.read_clone
        text = _show_text(clone, "exp-003")

        assert f"Measured parent: {history.a} (score 0.7)" in text
        assert re.search(r"^Primary: score 0\.7 → 0\.6$", text, re.MULTILINE)
        before, after = _line(text, "Metrics before"), _line(text, "Metrics after")
        assert re.search(r"\bscore=0\.7\b", before)
        assert re.search(r"\blatency=5(\.0)?\b", before)
        assert re.search(r"\bscore=0\.6\b", after)
        assert re.search(r"\blatency=6(\.0)?\b", after)
        assert _line(text, "Eligible") == "Eligible: yes"
        assert "safety=passed" in _line(text, "Constraints")
        assert _line(text, "Hypothesis") == "Hypothesis: hypothesis C"
        assert _line(text, "Lesson") == "Lesson: lesson C"
        assert _listed_paths(text) == git(
            "diff", "--name-only", history.a, history.c, cwd=clone
        ).splitlines()
        assert git("diff", history.a, history.c, cwd=clone) in text

    def test_b_stays_visible_with_what_was_measured_and_why_it_is_ineligible(
        self, history: History
    ) -> None:
        clone = history.read_clone
        shown = _show(clone, "exp-002")
        text = _show_text(clone, "exp-002")

        assert (shown["outcome"], shown["eligible"]) == ("measured", False)
        assert shown["constraints"] == {"safety": "failed"}
        assert (shown["primary_before"], shown["primary_after"]) == (0.7, 0.9)
        assert shown["metrics_before"] == A_VECTOR
        assert shown["metrics_after"] == B_VECTOR
        assert shown["measured_parent"] == history.a
        assert shown["changed_paths"] == ["surfaces/b.yaml", "surfaces/state.yaml"]
        assert shown["diff"] == git("diff", history.a, history.b, cwd=clone)
        assert _line(text, "Eligible") == "Eligible: no"
        assert "safety=failed" in _line(text, "Constraints")


class TestTheRunAndItsBaselineAreListedFromAFreshClone:
    """R3: find a run and its baseline, and a partial one without guessing."""

    def test_runs_lists_each_run_with_its_baseline_and_counts(self, history: History) -> None:
        listed = {r["run_id"]: r for r in _runs(history.read_clone)}

        assert sorted(listed) == [PARTIAL_RUN, RUN]
        run = listed[RUN]
        assert (run["measured"], run["abandoned"]) == (3, 0)
        baseline = run["baseline"]
        assert isinstance(baseline, dict)
        assert baseline["commit_sha"] == history.baseline
        assert (baseline["primary_metric"], baseline["primary_score"]) == ("score", 0.5)
        assert baseline["metrics"] == BASELINE_VECTOR
        assert baseline["constraints"] == {"safety": "passed"}
        assert baseline["eligible"] is True
        assert baseline["evidence_available"] is False

    def test_runs_text_names_the_run_and_whether_its_baseline_is_eligible(
        self, history: History
    ) -> None:
        done = _cli(history.read_clone, "runs")

        assert done.exit_code == 0, done.stderr
        (line,) = [ln for ln in done.stdout.splitlines() if RUN in ln]
        assert "0.5" in line
        assert re.search(r"\beligible\b", line)

    def test_a_run_without_a_baseline_record_has_no_baseline_and_none_is_guessed(
        self, history: History
    ) -> None:
        listed = {r["run_id"]: r for r in _runs(history.read_clone)}

        partial = listed[PARTIAL_RUN]
        assert partial["baseline"] is None
        assert partial["measured"] == 1
        text = _cli(history.read_clone, "runs").stdout
        (line,) = [ln for ln in text.splitlines() if PARTIAL_RUN in ln]
        assert "no baseline record" in line


class TestEvidenceIsLocatedWhenPresentAndUnavailableWhenAbsent:
    """R3: missing local media never invalidates a metric."""

    def test_the_checkout_that_ran_the_experiment_finds_the_media_it_recorded(
        self, history: History
    ) -> None:
        shown = _show(history.plugin.repo, "exp-001")
        text = _show_text(history.plugin.repo, "exp-001")

        assert shown["evidence_ref"] == EVIDENCE_A
        assert shown["evidence_available"] is True
        assert (history.plugin.repo / EVIDENCE_A).is_file()
        assert re.search(rf"^Evidence: {re.escape(EVIDENCE_A)} \(available\)$", text, re.MULTILINE)

    def test_a_fresh_clone_keeps_the_reference_and_the_score_without_the_media(
        self, history: History
    ) -> None:
        shown = _show(history.read_clone, "exp-001")
        text = _show_text(history.read_clone, "exp-001")

        assert shown["evidence_ref"] == EVIDENCE_A
        assert shown["evidence_available"] is False
        assert (shown["primary_after"], shown["eligible"]) == (0.7, True)
        assert re.search(
            rf"^Evidence: {re.escape(EVIDENCE_A)} \(unavailable\)$", text, re.MULTILINE
        )

    def test_a_reference_whose_media_was_never_written_is_unavailable_but_still_measured(
        self, history: History
    ) -> None:
        shown = _show(history.plugin.repo, "exp-003")

        assert shown["evidence_ref"] == EVIDENCE_C
        assert shown["evidence_available"] is False
        assert (shown["primary_after"], shown["eligible"]) == (0.6, True)

    def test_a_result_that_recorded_no_evidence_reports_none_and_unavailable(
        self, history: History
    ) -> None:
        shown = _show(history.read_clone, "exp-002")

        assert shown["evidence_ref"] is None
        assert shown["evidence_available"] is False


class TestApplyInstallsTheBestEligibleResultFromAFreshClone:
    """R1, R4: B scores highest but is ineligible, C is latest, A is the best eligible."""

    def test_apply_installs_a_and_nothing_of_b_or_c(self, history: History) -> None:
        clone = history.apply_clone
        outside = {
            rel: data
            for rel, data in working_tree_bytes(clone).items()
            if not rel.startswith("surfaces/")
        }

        applied = _json(_cli(clone, "apply", "-o", "json"))

        assert isinstance(applied, dict)
        assert (applied["applied"], applied["experiment"], applied["commit"]) == (
            True,
            "exp-001",
            history.a,
        )
        assert (applied["baseline_score"], applied["primary_after"]) == (0.5, 0.7)
        assert (clone / "surfaces" / "a.yaml").read_text() == "a: 1\n"
        assert (clone / "surfaces" / "state.yaml").read_text() == A_STATE
        assert not (clone / "surfaces" / "b.yaml").exists()
        assert not (clone / "surfaces" / "c.yaml").exists()
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 20\n"
        after = working_tree_bytes(clone)
        assert {r: d for r, d in after.items() if not r.startswith("surfaces/")} == outside


class TestContinuingTheRunStartsFromTheLatestEligibleMeasurement:
    """R1, R4: the next experiment follows C (not B, not the best A) and rewrites nothing."""

    def test_a_clone_continues_from_c_through_a_local_branch_made_from_the_remote_one(
        self, history: History, tmp_path: Path
    ) -> None:
        clone = Plugin(fresh_clone(history.plugin, tmp_path), history.plugin.evaluator_calls)
        branch = f"clo/experiments/{RUN}"
        git("branch", branch, _remote(), cwd=clone.repo)
        (clone.repo / "clo" / "policy.yaml").write_text(
            "objective:\n  primary_metric: score\n  direction: maximize\n"
            "stop_conditions:\n  max_iterations: 4\n"
        )
        add_and_commit("continue for one more experiment", cwd=clone.repo)
        seen: list[str] = []

        with scripted_run(clone, {"exp-004": [observing(seen, EDIT_D)]}):
            done = optimize_cli(clone, "--run-id", RUN, "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert seen == [C_STATE]
        shown = _show(clone.repo, "exp-004")
        assert shown["measured_parent"] == history.c
        assert shown["primary_before"] == 0.6
        assert git("rev-list", "--reverse", branch, cwd=clone.repo).splitlines()[:-1] == git(
            "rev-list", "--reverse", _remote(), cwd=clone.repo
        ).splitlines()

    def test_the_next_experiment_starts_from_c_and_records_c_as_its_comparison(
        self, history: History
    ) -> None:
        plugin = history.plugin
        branch = f"clo/experiments/{RUN}"
        before = git("rev-list", "--reverse", branch, cwd=plugin.repo).splitlines()
        (plugin.repo / "clo" / "policy.yaml").write_text(
            "objective:\n  primary_metric: score\n  direction: maximize\n"
            "stop_conditions:\n  max_iterations: 4\n"
        )
        add_and_commit("continue for one more experiment", cwd=plugin.repo)
        seen: list[str] = []

        with scripted_run(plugin, {"exp-004": [observing(seen, EDIT_D)]}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert seen == [C_STATE]
        shown = _show(plugin.repo, "exp-004")
        assert shown["measured_parent"] == history.c
        assert (shown["primary_before"], shown["primary_after"]) == (0.6, 0.65)
        assert shown["metrics_before"] == C_VECTOR
        assert shown["metrics_after"] == {"score": 0.65, "latency": 5.5}
        d = str(shown["commit_sha"])
        assert shown["changed_paths"] == ["surfaces/d.yaml", "surfaces/state.yaml"]
        assert shown["diff"] == git("diff", history.c, d, cwd=plugin.repo)
        after = git("rev-list", "--reverse", branch, cwd=plugin.repo).splitlines()
        assert after[: len(before)] == before


def _base_plugin(root: Path) -> Plugin:
    """Baseline 0.0 and eligible; B1 (0.4) and B2 (0.2) measured ineligible; then an unchanged
    candidate that Check abandons at once."""
    plugin = seed_constrained(
        root,
        state_text(0.0, metrics={"latency": 9.0}, safety="passed"),
        max_iterations=3,
    )
    append_policy(plugin, "  max_abandoned_iterations: 1\n  check_retry_cap: 0\n")
    return plugin


@pytest.fixture(scope="class")
def only_baseline(tmp_path_factory: pytest.TempPathFactory) -> History:
    root = tmp_path_factory.mktemp("only-baseline")
    plugin = _base_plugin(root)
    script: dict[str, list[Edit]] = {
        "exp-001": [both(state(0.4, metrics={"latency": 4.0}, safety="failed"),
                         write("surfaces/b.yaml", "b: 1\n"))],
        "exp-002": [state(0.2, metrics={"latency": 6.0}, safety="failed")],
        "exp-003": [lambda _wt: None],
    }
    with scripted_run(plugin, script):
        done = optimize_cli(plugin, "--run-id", BASE_RUN, "--output", "json")
    assert done.exit_code == 0, done.stderr
    return History(
        plugin,
        fresh_clone(plugin, root / "read"),
        fresh_clone(plugin, root / "apply"),
        baseline=_baseline(plugin.repo, f"clo/experiments/{BASE_RUN}"),
    )


class TestOnlyTheBaselineIsEligibleAndItsScoreIsZero:
    """R1, R4: ineligible results never become the comparison point; zero is a score."""

    def test_each_experiment_is_compared_with_the_zero_baseline_not_with_an_ineligible_one(
        self, only_baseline: History
    ) -> None:
        clone = only_baseline.read_clone
        first = _show(clone, "exp-001", BASE_RUN)
        second = _show(clone, "exp-002", BASE_RUN)

        for shown in (first, second):
            assert shown["measured_parent"] == only_baseline.baseline
            assert shown["primary_before"] == 0.0
            assert shown["metrics_before"] == {"score": 0.0, "latency": 9.0}
            assert shown["eligible"] is False
        assert (first["primary_after"], second["primary_after"]) == (0.4, 0.2)
        assert second["changed_paths"] == ["surfaces/state.yaml"]
        assert second["diff"] == git(
            "diff", only_baseline.baseline, str(second["commit_sha"]), cwd=clone
        )
        assert re.search(
            r"^Primary: score 0(\.0)? → 0\.2$", _show_text(clone, "exp-002", BASE_RUN), re.M
        )

    def test_apply_installs_nothing_and_the_runs_listing_keeps_the_zero_baseline(
        self, only_baseline: History
    ) -> None:
        clone = only_baseline.apply_clone
        before = working_tree_bytes(clone)

        applied = _json(_cli(clone, "apply", "-o", "json"))

        assert isinstance(applied, dict)
        assert (applied["applied"], applied["reason"]) == (False, "no_improvement")
        assert (applied["baseline_score"], applied["best_experiment"]) == (0.0, None)
        assert working_tree_bytes(clone) == before
        (run,) = _runs(clone)
        baseline = run["baseline"]
        assert isinstance(baseline, dict)
        assert (baseline["primary_score"], baseline["eligible"]) == (0.0, True)
        assert (run["measured"], run["abandoned"]) == (2, 1)

    def test_an_abandonment_without_candidate_edits_names_what_is_known_and_claims_no_change(
        self, only_baseline: History
    ) -> None:
        clone = only_baseline.read_clone
        shown = _show(clone, "exp-003", BASE_RUN)
        text = _show_text(clone, "exp-003", BASE_RUN)
        marker = _experiment(clone, _remote(BASE_RUN), "exp-003")
        message = git("log", "-1", "--format=%B", marker, cwd=clone)

        assert (shown["outcome"], shown["abandon_reason"], shown["abandon_stage"]) == (
            "abandoned",
            "check_burnout",
            "check",
        )
        assert shown["abandon_attempts"] == 1
        assert shown["measured_parent"] == only_baseline.baseline
        assert shown["primary_before"] == 0.0
        assert shown["changed_paths"] == []
        assert not shown.get("diff")
        for narrative in ("hypothesis", "lesson"):
            assert narrative not in shown
        for absent in ("Hypothesis", "Lesson", "Diff", "Changed paths"):
            assert absent not in text
        assert "Hypothesis:" not in message
        assert "Lesson:" not in message


@pytest.mark.parametrize("recorded", ["nan", "inf"])
def test_a_recorded_baseline_without_a_finite_primary_cannot_seed_a_continuation(
    tmp_path: Path, recorded: str
) -> None:
    plugin = seed_constrained(tmp_path, BASELINE_STATE, max_iterations=2)
    branch = f"clo/experiments/{BASE_RUN}"
    commit_baseline(
        run_id=BASE_RUN,
        primary_metric="score",
        metrics={"score": float(recorded)},
        start=git("rev-parse", "HEAD", cwd=plugin.repo),
        policy=b"objective:\n  primary_metric: score\n",
        branch=branch,
        cwd=plugin.repo,
    )
    before = git("rev-list", branch, cwd=plugin.repo)

    with scripted_run(plugin, {}):
        done = optimize_cli(plugin, "--run-id", BASE_RUN, "--output", "json")

    assert done.exit_code == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["status"] == "aborted"
    assert "without a usable primary score" in result["stop_reason"]
    assert result["total_experiments"] == 0
    assert git("rev-list", branch, cwd=plugin.repo) == before


class TestRepairsAreCountedOnAMeasuredExperiment:
    """R2: the counts are the ones that happened. Two Check rounds and one repair differ."""

    def test_the_record_and_both_outputs_carry_the_actual_check_and_repair_counts(
        self, tmp_path: Path
    ) -> None:
        stray = "plugin/stray.txt"
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        append_policy(plugin, "  check_retry_cap: 1\n")
        script = {
            "exp-001": [
                write(stray, "outside the surface\n"),
                both(steps(0), delete(stray)),
                both(steps(7), write(stray, "outside the surface\n")),
                delete(stray),
            ]
        }

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-count", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert run.kinds("exp-001") == ["opening", "check", "repair", "check", "evaluation"]
        clone = fresh_clone(plugin, tmp_path / "scratch")
        shown = _show(clone, "exp-001", "run-count")
        assert (shown["check_retries"], shown["repairs"]) == (2, 1)
        text = _show_text(clone, "exp-001", "run-count")
        assert _line(text, "Check retries") == "Check retries: 2"
        assert _line(text, "Repairs") == "Repairs: 1"


class TestAnAbsentNarrativeOrParentIsNeverInvented:
    """R2, R3: a record without a lesson, metrics or comparison revision shows only what exists."""

    def _record(self, repo: Path) -> None:
        branch = "clo/experiments/run-sparse"
        commit_baseline(
            run_id="run-sparse",
            primary_metric="score",
            metrics={"score": 0.5},
            start=git("rev-parse", "HEAD", cwd=repo),
            policy=b"objective:\n  primary_metric: score\n",
            branch=branch,
            cwd=repo,
        )
        commit_experiment(
            run_id="run-sparse",
            experiment_id="exp-001",
            hypothesis="a real hypothesis",
            primary_metric="score",
            primary_before=0.5,
            primary_after=0.6,
            branch=branch,
            cwd=repo,
        )

    def test_the_commit_text_and_json_omit_what_was_never_supplied(self, git_repo: Path) -> None:
        self._record(git_repo)
        message = git("log", "-1", "--format=%B", "clo/experiments/run-sparse", cwd=git_repo)
        shown = _show(git_repo, "exp-001", "run-sparse")
        text = _show_text(git_repo, "exp-001", "run-sparse")

        assert "Hypothesis:\na real hypothesis" in message
        assert "Lesson:" not in message
        assert "No metrics" not in message
        assert "lesson" not in shown
        assert shown["hypothesis"] == "a real hypothesis"
        assert not any(ln.startswith("Lesson:") for ln in text.splitlines())

    def test_without_a_recorded_comparison_revision_no_parent_and_no_diff_are_invented(
        self, git_repo: Path
    ) -> None:
        self._record(git_repo)
        shown = _show(git_repo, "exp-001", "run-sparse")
        text = _show_text(git_repo, "exp-001", "run-sparse")

        assert shown["measured_parent"] is None
        assert "diff" not in shown
        assert "changed_paths" not in shown
        assert "Measured parent: not recorded" in text
        assert "Diff:" not in text
