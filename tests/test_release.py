"""The release seam: what each turn carries, what it never carries, and who may build one."""

from __future__ import annotations

from pathlib import Path

from clo.core.release import (
    DIFF_LIMIT,
    FEEDBACK_LIMIT,
    EvaluationFeedback,
    OpeningFeedback,
    PriorExperiment,
    SurfaceItem,
    release,
)

SRC = Path(__file__).parent.parent / "src" / "clo"
SENTINEL = "DETAILS-SENTINEL-4f9a"


def _opening() -> OpeningFeedback:
    return OpeningFeedback(
        primary_metric="f1",
        direction="maximize",
        surface=[
            SurfaceItem(
                id="prompt.main", kind="prompt", path="prompts/main.md", description="Main prompt"
            )
        ],
        prior_experiments=[
            PriorExperiment(
                hypothesis="shorter prompt",
                outcome="success",
                metrics={"f1": 0.5},
                constraints={"latency_ok": "failed"},
                lesson="brevity helps",
                failure="check_burnout at check",
                diff="DIFF-TEXT",
                feedback="FEEDBACK-TEXT",
            )
        ],
        prompt_fragment="FRAGMENT-TEXT",
    )


def test_an_instruction_replaces_the_experiment_request() -> None:
    experiment = release(OpeningFeedback(primary_metric="f1", direction="maximize")).text
    change = release(
        OpeningFeedback(primary_metric="f1", direction="maximize", instruction="Lower CFG to 5")
    ).text

    assert "Lower CFG to 5" in change
    assert "Propose one change" in experiment and "Propose one change" not in change
    assert "Lower CFG to 5" not in experiment


def test_a_long_diff_and_feedback_are_bounded() -> None:
    long = "x" * (DIFF_LIMIT * 3)
    opening = release(
        OpeningFeedback(
            primary_metric="f1",
            direction="maximize",
            prior_experiments=[PriorExperiment(hypothesis="h", outcome="measured", diff=long)],
        )
    ).text
    evaluation = release(
        EvaluationFeedback(metrics={"f1": 1.0}, feedback="y" * (FEEDBACK_LIMIT * 3))
    ).text

    assert long not in opening and "x" * DIFF_LIMIT in opening
    assert "y" * (FEEDBACK_LIMIT * 3) not in evaluation and "y" * FEEDBACK_LIMIT in evaluation


