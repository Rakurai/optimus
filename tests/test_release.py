"""The release seam: what each turn carries, what it never carries, and who may build one."""

from __future__ import annotations

import re
from pathlib import Path

from clo.core.release import (
    CheckFeedback,
    EvaluationFeedback,
    OpeningFeedback,
    PriorExperiment,
    RepairFeedback,
    SurfaceItem,
    release,
)
from clo.models.abandon_envelope import ProposerCheckObjection
from clo.models.evaluation import EvaluationResult

SRC = Path(__file__).parent.parent / "src" / "clo"
SENTINEL = "DETAILS-SENTINEL-4f9a"


def _opening() -> OpeningFeedback:
    return OpeningFeedback(
        primary_metric="f1",
        direction="maximize",
        constraint_names=["latency_ok"],
        surface=[
            SurfaceItem(
                id="prompt.main", kind="prompt", path="prompts/main.md", description="Main prompt"
            )
        ],
        parent_metrics={"f1": 0.42},
        parent_constraints={"latency_ok": "passed"},
        prior_experiments=[
            PriorExperiment(
                hypothesis="shorter prompt",
                outcome="success",
                metrics={"f1": 0.5},
                constraints={"latency_ok": "failed"},
                lesson="brevity helps",
            )
        ],
        prompt_fragment="FRAGMENT-TEXT",
    )


def test_opening_renders_its_marker_and_all_its_data() -> None:
    released = release(_opening())

    assert released.kind == "opening"
    assert released.text.startswith("CLO-TURN: opening\n")
    for expected in (
        "f1",
        "maximize",
        "latency_ok",
        "prompt.main",
        "prompts/main.md",
        "Main prompt",
        "0.42",
        "passed",
        "shorter prompt",
        "success",
        "0.5",
        "failed",
        "brevity helps",
        "FRAGMENT-TEXT",
        "relative to your working directory",
    ):
        assert expected in released.text


def test_opening_without_history_says_so() -> None:
    released = release(OpeningFeedback(primary_metric="f1", direction="minimize"))

    assert "None yet." in released.text


def test_check_renders_its_marker_and_objections() -> None:
    released = release(
        CheckFeedback(
            objections=[
                ProposerCheckObjection(severity="high", message="frozen key changed"),
                ProposerCheckObjection(severity="low", message="trailing space"),
            ]
        )
    )

    assert released.kind == "check"
    assert released.text.startswith("CLO-TURN: check\n")
    assert "[high] frozen key changed" in released.text
    assert "[low] trailing space" in released.text


def test_repair_renders_its_marker_and_the_runner_failure() -> None:
    released = release(RepairFeedback(runner_failure="exit 3: missing {field} key"))

    assert released.kind == "repair"
    assert released.text.startswith("CLO-TURN: repair\n")
    assert "exit 3: missing {field} key" in released.text


def test_evaluation_renders_its_marker_numbers_statuses_and_evidence() -> None:
    released = release(
        EvaluationFeedback(
            metrics={"f1": 0.61},
            constraints={"latency_ok": "unverified"},
            evidence_ref="ev-7",
        )
    )

    assert released.kind == "evaluation"
    assert released.text.startswith("CLO-TURN: evaluation\n")
    for expected in ("f1: 0.61", "latency_ok: unverified", "ev-7"):
        assert expected in released.text


def test_details_never_reach_the_turn() -> None:
    result = EvaluationResult(
        aggregate_metrics={"f1": 0.61},
        constraints={"latency_ok": "passed"},
        evidence_ref="ev-7",
        details={"per_case": [{"case_id": SENTINEL}], "note": SENTINEL},
    )
    feedback = EvaluationFeedback(
        metrics=result.aggregate_metrics,
        constraints=result.constraints,
        evidence_ref=result.evidence_ref,
    )

    assert SENTINEL not in release(feedback).text
    assert "details" not in EvaluationFeedback.model_fields


def test_released_is_constructed_only_in_the_release_module() -> None:
    builders = [
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if re.search(r"(?<![\w.])Released\(", path.read_text())
    ]

    assert builders == ["core/release.py"]
