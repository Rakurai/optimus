"""Published caller examples for clients implementing a stand-in CLI."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from clo.models import caller

FIXTURES = Path(__file__).parents[1] / "docs/fixtures/caller"


@pytest.mark.parametrize(
    ("pattern", "model"),
    [
        ("form-*", caller.Form),
        ("status*", caller.Project),
        ("history", caller.History),
        ("iteration-*", caller.Iteration),
        ("exploration-*", caller.Exploration),
        ("integration", caller.Exploration),
        ("error-*", caller.Error),
        ("request-change", caller.ChangeRequest),
        ("request-optimize", caller.OptimizeRequest),
        ("request-integrate", caller.OptimizeRequest),
    ],
)
def test_caller_examples(pattern: str, model: type[BaseModel]) -> None:
    paths = list(FIXTURES.glob(f"{pattern}.json"))
    assert paths
    for path in paths:
        model.model_validate_json(path.read_bytes())


def test_more_samples_preserve_the_first_run() -> None:
    original = caller.Iteration.model_validate_json(
        (FIXTURES / "iteration-finished.json").read_bytes()
    )
    more = caller.Iteration.model_validate_json((FIXTURES / "iteration-more.json").read_bytes())
    assert more.id == original.id
    assert more.runs[:1] == original.runs
    assert more.runs[0].answers[2].value is False
    assert more.runs[0].answers[3].unavailable == "Mask"
    assert more.runs[1].summaries[0].value == 2048
    assert more.combined == [
        caller.Reduction(summary_id="median", value=1024, total=3, available=3, missing=0)
    ]


def test_apply_start_retains_the_trials() -> None:
    ended = caller.Exploration.model_validate_json(
        (FIXTURES / "exploration-ended.json").read_bytes()
    )
    applied = caller.Exploration.model_validate_json(
        (FIXTURES / "exploration-applied.json").read_bytes()
    )
    assert ended.choices == ["i1", "i2"]
    assert applied.selected == ended.start == "i1"
    assert applied.tries == ended.tries
    assert applied.target == ended.target == "met"
    assert not applied.actions
