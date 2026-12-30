"""Drive the detached worker against Loam records and a controlled service boundary."""

import asyncio
import json

import pytest
from loam.client import Refused
from loam.models import (
    Adapter,
    Answer,
    Change,
    Observation,
    Output,
    Project,
    Run,
    Sample,
    Submission,
    Usage,
)
from loam.storage import write

from clo import cli, worker
from clo.session import Session


@pytest.fixture
def search(tmp_path, monkeypatch):
    write(tmp_path, Project(name="demo", adapter="test"))
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *args, **kw: None)
    accepted = cli.start(
        tmp_path,
        dict(
            start=None,
            conditions=[],
            goal="test",
            scope="test",
            max_tries=1,
            donor=None,
            references=[],
            objective=None,
            rubric={"questions": [], "summaries": []},
            context="",
            samples=1,
            work_limits={},
            seconds=None,
            first_idea=None,
            inputs={},
            execution_inputs={},
            controls={},
        ),
    )
    s = worker.Search(tmp_path, accepted["id"])

    async def describe(adapter):
        return {}

    s.client.describe = describe

    async def equipment(project):
        return [
            {"effect": "read", "guidance": "compare"},
            {"effect": "edit", "guidance": "builder"},
            {"effect": "read", "server": {}},
        ]

    async def activity(project):
        return []

    async def observe(project, request):
        raise Refused([{"field": "subjects", "message": "unknown subject"}])

    async def change(project, request):
        at = cli.now()
        common = dict(adapter=Adapter(name="test"), accepted_at=at, started_at=at)
        done = dict(**common, ended_at=at, outcome="completed")
        write(
            tmp_path,
            Change(
                **done,
                id="c",
                submission=Submission(**request["source"]),
                artifact="changes/c/artifact/graph",
                usage=[Usage(role="builder", input_tokens=23)],
            ),
        )
        artifact = tmp_path / "changes/c/artifact/graph"
        artifact.parent.mkdir()
        artifact.write_text("graph")
        write(
            tmp_path,
            Run(
                **done,
                id="r",
                change="c",
                origin="construction",
                requested=1,
                limitation="fixed",
                outputs=[
                    Output(id="image", sample="s", path="changes/c/runs/r/outputs/example.png")
                ],
                samples=[Sample(id="s", number=1, outcome="completed")],
            ),
        )
        return {"id": "c"}

    async def reasoning(root, report, role, context):
        assert context["guidance"] == ["compare"]
        if role == "proposer":
            return dict(
                instruction="edit",
                reason="prior opinion",
                add_questions=[{"id": "bad"}],
                observe=[dict(subjects=[], rubric={})],
            )
        assert "prior opinion" not in json.dumps(context)
        assert context["requested_intervention"] == "edit"
        return dict(
            lesson="done",
            judgments=[
                dict(
                    condition=0,
                    result="met",
                    rationale="usable",
                    files=["changes/c/artifact/graph"],
                )
            ],
        )

    monkeypatch.setattr(worker, "reason", reasoning)
    s.client.equipment = equipment
    s.client.change = change
    s.client.activity = activity
    s.client.observe = observe
    return s


@pytest.mark.asyncio
async def test_stop_during_scoring_keeps_completed_try_and_usage(search):
    async def activity(project):
        write(
            search.root,
            Observation(
                id="o", accepted_at=cli.now(), adapter=Adapter(name="test"), source_run="r"
            ),
        )
        (search.path / "stop").touch()
        return [{"id": "o", "phase": "scoring"}]

    stopped = []

    async def stop(project, id):
        stopped.append(id)

    search.client.activity = activity
    search.client.stop = stop
    await search.run()
    report = cli.read(search.path)
    assert stopped == ["c"]
    assert report["stop_reason"] == "operator"
    assert report["alternatives"] == ["c"]
    assert report["tries"][0]["outcome"] == "completed"
    assert report["tries"][0]["observations"] == ["o"]
    assert report["usage"]["loam"]["c"][0]["input_tokens"] == 23
    assert "fixed" in report["limitations"]


@pytest.mark.asyncio
async def test_slow_read_expires_without_commissioning_work(search):
    async def equipment(project):
        search.m["seconds"] = 0
        await asyncio.Event().wait()

    search.client.equipment = equipment
    await asyncio.wait_for(search.run(), timeout=2)
    report = cli.read(search.path)
    assert report["stop_reason"] == "budget"
    assert not report["tries"]


@pytest.mark.asyncio
async def test_refused_optional_question_allows_independent_supported_interpretation(search):
    search.m["conditions"] = [dict(type="interpretive", text="Usable?")]
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "target", report["explanation"]
    assert any("unknown subject" in text for text in report["limitations"])
    assert any("rubric extension" in text for text in report["limitations"])


@pytest.mark.asyncio
async def test_programming_error_never_retries_or_invokes_paid_fallback(monkeypatch, tmp_path):
    from clo import reasoning

    attempts = []

    async def broken(*args):
        attempts.append(args)
        raise TypeError("bug")

    monkeypatch.setenv("CLO_INTEGRATION_FALLBACK", "1")
    monkeypatch.setattr(reasoning, "_attempt", broken)
    with pytest.raises(TypeError):
        await reasoning.reason(tmp_path, {"id": "test"}, "proposer", {})
    assert len(attempts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("proposal", "parent"), [({}, "prior"), ({"basis": None}, None)])
async def test_scratch_mandate_can_revisit_root_or_continue_after_a_try(
    search, monkeypatch, proposal, parent
):
    async def prescribe(*args):
        return dict(proposal, instruction="change", reason="next")

    requested = []

    async def submit(project, request):
        requested.append(request["parent"])
        raise Refused([{"field": "source", "message": "unsupported"}])

    monkeypatch.setattr(worker, "reason", prescribe)
    search.basis = "prior"
    search.client.change = submit
    await search.run()
    assert requested == [parent]
    assert cli.read(search.path)["tries"][0]["basis"] == parent


@pytest.mark.asyncio
async def test_worker_bug_reports_sanitized_diagnostic_without_leaking_input(search):
    async def broken(project):
        raise RuntimeError("private input")

    search.client.equipment = broken
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "failure"
    (diagnostic,) = (search.root / ".optimus" / "diagnostics").glob("*.json")
    assert diagnostic.stem in report["explanation"]
    assert "private input" not in json.dumps(report) + diagnostic.read_text()


@pytest.mark.asyncio
async def test_reference_observation_reassesses_only_the_earlier_try(search, monkeypatch):
    search.m["max_tries"] = 2
    reference = {"location": "project", "path": "reference.png"}
    search.m["inputs"] = {"example": reference}
    (search.root / reference["path"]).write_bytes(b"image")
    original = []
    submitted = []
    first = search.client.change

    async def describe(adapter):
        return {
            "methods": [
                dict(
                    name="visible",
                    description="Visibility",
                    scope="output",
                    parameters=[
                        dict(name="text", type="text", required=True),
                        dict(name="reference", type="reference", required=False),
                    ],
                    outputs=[dict(id="answer", type="boolean", method="judge")],
                )
            ]
        }

    async def change(project, request):
        submitted.append(request)
        if len(submitted) == 1:
            return await first(project, request)
        raise Refused([{"field": "source", "message": "outside scope"}])

    async def reasoning(root, report, role, context):
        session = Session(root, role, context)
        if role == "interpreter":
            if context.get("reconsidering"):
                assert session.prompt["evidence"][0]["answers"]["a1"]["value"] is False
                assert session.prompt["rubric"]["questions"][0]["text"] == "Same kite?"
                return session.decode({"lesson": "Different."})
            return session.decode({"lesson": "Uncertain."})
        if context["tries"]:
            original.append(cli.read(search.path)["tries"][0]["assessments"][0])
            params = dict(text="Same kite?", reference=session.prompt["inputs"]["example"])
            selected = session.prompt["tries"][0]["runs"][0]["outputs"][0]["output"]
            choice = dict(
                method="visible",
                output="answer",
                summaries=[dict(operation="fraction")],
                subjects=[selected],
            )
            with pytest.raises(ValueError):
                session.stage(dict(choice, parameters=dict(params, reference="unknown")))
            session.stage(dict(choice, parameters=params))
        return session.decode(dict(action="try", basis="scratch", change="Edit", why="Compare"))

    async def observe(project, request):
        at = cli.now()
        (q,) = request["rubric"]["questions"]
        assert q["parameters"]["reference"] == reference
        assert request["subjects"] == [{"kind": "output", "id": "image"}]
        write(
            search.root,
            Observation(
                id="later",
                subjects=request["subjects"],
                rubric=request["rubric"],
                adapter=Adapter(name="demo"),
                accepted_at=at,
                started_at=at,
                ended_at=at,
                outcome="completed",
                answers=[
                    Answer(
                        id="answer",
                        question=q["id"],
                        subject=request["subjects"][0],
                        at=at,
                        value=False,
                    )
                ],
            ),
        )
        return {"id": "later"}

    search.client.describe = describe
    search.client.change = change
    search.client.observe = observe
    monkeypatch.setattr(worker, "reason", reasoning)
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "budget", report["explanation"]
    earlier, later = report["tries"]
    before, after = earlier["assessments"]
    assert before == original[0]
    assert earlier["observations"] == ["later"]
    assert before["evidence"] == []
    (item,) = after["evidence"]
    assert item["answer_ids"] == ["answer"] and item["value"] == 0
    assert item["question"]["parameters"]["reference"] == reference
    assert item["summary"]["predicate"] == {"op": "eq", "value": True}
    assert item["available"] == item["total"] == 1
    assert earlier["rubric"] == later["rubric"] == submitted[1]["rubric"] == search.m["rubric"]
