"""Drive the detached worker against Loam records and a controlled service boundary."""

import asyncio
import json

import pytest
from loam.client import Refused
from loam.models import Adapter, Change, Observation, Project, Run, Sample, Submission, Usage
from loam.storage import write

from clo import cli, worker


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

    async def equipment(project):
        return []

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
                samples=[Sample(id="s", number=1, outcome="completed")],
            ),
        )
        return {"id": "c"}

    async def reasoning(root, report, role, context):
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


def test_proposal_preserves_explicit_scratch_and_omission():
    from clo.reasoning import parse_reply

    fields = {"instruction": "edit", "reason": "help", "add_questions": ["invalid"]}
    reply = parse_reply("proposer", json.dumps(fields))
    assert "basis" not in reply
    assert reply["rejected_options"] == ["add_questions"]
    assert parse_reply("proposer", json.dumps(dict(fields, basis=None)))["basis"] is None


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
    monkeypatch.setattr(search, "source", lambda cid: {"id": cid})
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
