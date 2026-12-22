"""Earlier answers reach the plugin so identical outputs are not measured twice (R2, N3).

A plugin that declares ``reuse`` receives, for each available answer recorded at the revision
whose output carries a digest and a context, an ``EarlierAnswer`` naming where it came from. Optimus
records the context as the plugin gave it, so the plugin decides whether a context still matches.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from clo.models.plugin import DomainDescription, EarlierAnswer, Identity, Measurement
from tests.plugin_support import (
    MEASUREMENTS,
    ReusingPlugin,
    document,
    make_project,
    ref,
    rubric_text,
    run,
    vlm_question,
)

DIGEST = f"sha256:{hashlib.sha256(b'identical').hexdigest()}"


class Reuser(ReusingPlugin):
    computed_answers = {"q-seen": True}


class DoesNotDeclareReuse(Reuser):
    description = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        measurements=[Measurement(measurement_id=m, label=m) for m in MEASUREMENTS],
    )


class DistinctImages(Reuser):
    distinct = True


def _project(tmp_path: Path, plugin: type) -> Path:
    return make_project(
        tmp_path, ref(plugin), files={"clo/rubric.json": rubric_text([vlm_question("q-seen")])}
    )


def _earlier(execution_id: str, sample: int, answer: bool = True) -> EarlierAnswer:
    return EarlierAnswer(
        content_digest=DIGEST,
        question_id="q-seen",
        measurement_context="ctx-a",
        answer=answer,
        source_identity=f"{execution_id}/sample-{sample}/output-{sample}-1",
    )


def test_an_identical_output_reuses_the_earlier_answer_and_names_its_source(tmp_path: Path) -> None:
    project = _project(tmp_path, Reuser)
    first = document(run(project))
    assert Reuser.seen["computed"] == [("output-1-1", "q-seen")]
    assert "reused_from" not in first["observations"][0]
    del Reuser.seen["computed"]

    second = document(run(project, {"count": 2}))

    expected = [_earlier(first["execution_id"], 1)]
    assert Reuser.seen["execute"].earlier_answers == expected
    assert Reuser.seen["observe"].request.earlier_answers == expected
    assert [r.earlier_answers for r in Reuser.seen["analyze"][1:]] == [expected, expected]
    assert "computed" not in Reuser.seen
    reused = [o for o in second["observations"] if o["question_id"] == "q-seen"]
    assert [o["subject"]["output_id"] for o in reused] == ["output-2-1", "output-3-1"]
    assert [(o["value"], o["reused_from"]) for o in reused] == [(True, expected[0].source_identity)] * 2
    assert [o["output"]["content_digest"] for o in reused] == [DIGEST, DIGEST]


def test_every_earlier_output_of_identical_bytes_keeps_its_own_answer_entry(tmp_path: Path) -> None:
    project = _project(tmp_path, Reuser)
    first = document(run(project))
    second = document(run(project, {"count": 2}))

    third = document(run(project))

    assert Reuser.seen["execute"].earlier_answers == [
        _earlier(first["execution_id"], 1),
        _earlier(second["execution_id"], 2),
        _earlier(second["execution_id"], 3),
    ]
    (answer,) = [o for o in third["observations"] if o["question_id"] == "q-seen"]
    assert answer["subject"]["output_id"] == "output-4-1"
    assert answer["reused_from"] == f"{first['execution_id']}/sample-1/output-1-1"


def test_an_earlier_answer_keeps_the_context_it_was_recorded_under(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path, Reuser)
    first = document(run(project))
    del Reuser.seen["computed"]
    monkeypatch.setattr(Reuser, "context", "ctx-b")

    second = document(run(project))

    assert Reuser.seen["execute"].earlier_answers == [_earlier(first["execution_id"], 1)]
    assert Reuser.seen["computed"] == [("output-2-1", "q-seen")]
    (answer,) = [o for o in second["observations"] if o["question_id"] == "q-seen"]
    assert answer["value"] is True
    assert "reused_from" not in answer
    assert answer["output"]["measurement_context"] == "ctx-b"


def test_a_plugin_that_does_not_declare_reuse_receives_no_earlier_answers(tmp_path: Path) -> None:
    project = _project(tmp_path, DoesNotDeclareReuse)
    document(run(project))

    document(run(project))

    assert DoesNotDeclareReuse.seen["execute"].earlier_answers == []
    assert DoesNotDeclareReuse.seen["observe"].request.earlier_answers == []
    assert DoesNotDeclareReuse.seen["analyze"][-1].earlier_answers == []
    assert len(DoesNotDeclareReuse.seen["computed"]) == 2


def test_analyze_receives_only_the_earlier_answers_for_its_outputs_digest(tmp_path: Path) -> None:
    project = _project(tmp_path, DistinctImages)
    first = document(run(project, {"count": 2}))

    document(run(project))

    assert len(DistinctImages.seen["execute"].earlier_answers) == 2
    assert [a.source_identity for a in DistinctImages.seen["execute"].earlier_answers] == [
        f"{first['execution_id']}/sample-1/output-1-1",
        f"{first['execution_id']}/sample-2/output-2-1",
    ]
    assert DistinctImages.seen["analyze"][-1].earlier_answers == []
