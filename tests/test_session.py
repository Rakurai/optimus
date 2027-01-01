"""Exercise the SDK boundary offline using real project records."""

import json

import pytest
from claude_agent_sdk import ResultMessage
from loam.models import Project
from loam.storage import write

from clo import reasoning
from clo.session import Session


def context(tmp_path):
    write(tmp_path, Project(name="demo", adapter="demo"))
    return dict(
        mandate=dict(
            start=None,
            goal="reduce",
            scope="size",
            context="",
            objective=None,
            controls={},
            inputs={},
            execution_inputs={},
            samples=1,
            max_tries=2,
            rubric=dict(questions=[], summaries=[]),
            conditions=[],
        ),
        guidance=[],
        baseline=[],
        first_idea_pending=None,
        tries=[],
        references=[],
        basis=None,
    )


@pytest.mark.asyncio
async def test_sdk_stop_needs_no_change_and_ignores_free_text(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    report = {"id": "private-id"}

    class StandIn:
        def __init__(self, options):
            assert options.output_format["type"] == "json_schema"
            assert options.output_format["schema"]["properties"]["basis"]["enum"] == ["scratch"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def query(self, prompt):
            assert "private-id" not in prompt

        async def receive_response(self):
            yield ResultMessage(
                subtype="success",
                duration_ms=0,
                duration_api_ms=0,
                is_error=False,
                num_turns=1,
                session_id="trial",
                usage={"output_tokens": 11},
                result="not the answer",
                structured_output={"action": "stop", "why": "Exhausted scope."},
            )

    monkeypatch.setattr(reasoning, "ClaudeSDKClient", StandIn)
    reply = await reasoning.reason(tmp_path, report, "proposer", ctx)
    assert reply == {"stop_reason": "Exhausted scope."}
    assert report["usage"]["reasoning"][0]["output_tokens"] == 11
    agents = tmp_path / ".optimus/agents"
    entry = json.loads((agents / "index.jsonl").read_text())
    assert entry["session"] == "trial" and entry["exploration"] == report["id"]
    assert (agents / entry["file"]).read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "expected", "attempts"),
    [(TimeoutError, reasoning.ReasoningError, 2), (TypeError, TypeError, 1)],
)
async def test_request_failure_retries_once_but_programming_error_does_not(
    tmp_path, monkeypatch, fault, expected, attempts
):
    report = {"id": "failed"}

    def failed_request(options):
        raise fault("failed")

    monkeypatch.setattr(reasoning, "ClaudeSDKClient", failed_request)
    with pytest.raises(expected):
        await reasoning.reason(tmp_path, report, "proposer", context(tmp_path))
    assert len(report["usage"]["reasoning"]) == attempts


@pytest.mark.asyncio
async def test_optional_questions_are_staged_per_attempt_and_stop_drops_them(tmp_path):
    ctx = context(tmp_path)
    ctx["methods"] = [
        dict(
            name="size",
            description="Dimensions",
            scope="output",
            parameters=[],
            outputs=[
                dict(id=k, type="integer", method="measure", measurement=k, unit="px")
                for k in ("width", "height")
            ],
        )
    ]
    proposal = Session(tmp_path, "proposer", ctx)
    for output in ("width", "height"):
        await proposal.stage(
            dict(method="size", output=output, summaries=[dict(operation="range")])
        )
    await proposal.stage(dict(method="size", output="width", summaries=[dict(operation="range")]))
    await proposal.stage(
        dict(
            method="size",
            output="width",
            summaries=[dict(operation="range"), dict(operation="median"), dict(operation="median")],
        )
    )
    assert proposal.decode({"action": "stop", "why": "Enough."}) == {"stop_reason": "Enough."}
    attempt = {"action": "try", "basis": "scratch", "change": "Edit", "why": "Check"}
    staged = proposal.decode(attempt)
    questions = staged["add_questions"]
    assert sorted(q["measurement"] for q in questions) == ["height", "width"]
    assert all(q["unit"] == "px" and q["scope"] == "output" for q in questions)
    measurements = {q["id"]: q["measurement"] for q in questions}
    assert sorted(
        (measurements[s["question"]], s["operation"]) for s in staged["add_summaries"]
    ) == [("height", "range"), ("width", "median"), ("width", "range")]
    assert "add_questions" not in Session(tmp_path, "proposer", ctx).decode(attempt)


@pytest.mark.asyncio
async def test_citations_and_earlier_subjects_round_trip_to_owned_ids(tmp_path):
    from loam.models import (
        Adapter,
        Change,
        Submission,
        Sample,
        Run,
        Output,
        Observation,
        Answer,
        Subject,
        Method,
    )

    ctx = context(tmp_path)
    ids = ["opaque-" + x for x in ("change", "run", "sample", "output", "observation", "answer")]
    cid, rid, sid, oid, obs, aid = ids
    at = "2026-01-01T00:00:00Z"
    done = dict(
        accepted_at=at,
        started_at=at,
        ended_at=at,
        outcome="completed",
        adapter=Adapter(name="demo"),
    )
    write(tmp_path, Change(id=cid, submission=Submission(kind="instruction"), **done))
    path = f"changes/{cid}/runs/{rid}/outputs/image.png"
    write(
        tmp_path,
        Run(
            id=rid,
            change=cid,
            origin="construction",
            requested=1,
            samples=[Sample(id=sid, number=1, outcome="completed")],
            outputs=[Output(id=oid, sample=sid, path=path)],
            **done,
        ),
    )
    (tmp_path / path).parent.mkdir()
    (tmp_path / path).write_bytes(b"image")
    sub = Subject(kind="output", id=oid)
    answer = Answer(id=aid, at=at, question="test", subject=sub, value=False, method=Method())
    write(tmp_path, Observation(id=obs, subjects=[sub], answers=[answer], **done))
    ctx.update(
        tries=[
            dict(
                number=2,
                change=cid,
                basis=None,
                outcome="completed",
                runs=[rid],
                observations=[obs],
                diagnostics=[],
            )
        ],
        actual=cid,
        requested_intervention="change",
        run=rid,
        evidence=[dict(question={"id": "test"}, contributing_ids=[aid], value=False, missing=0)],
    )
    ctx["methods"] = [
        dict(
            name="visible",
            description="Visibility",
            scope="output",
            parameters=[dict(name="text", type="text", required=True)],
            outputs=[dict(id="answer", type="boolean", method="judge")],
        )
    ]
    proposal = Session(tmp_path, "proposer", ctx)
    trial = proposal.prompt["tries"][0]
    output = trial["runs"][0]["outputs"][0]["output"]
    choice = dict(
        method="visible", output="answer", parameters={"text": "Visible?"}, subjects=[output]
    )
    feedback = await proposal.stage(dict(choice, summaries=[dict(operation="fraction")]))
    await proposal.stage(
        dict(
            choice,
            summaries=[
                dict(operation="fraction", predicate=dict(op="eq", value=True)),
                dict(operation="fraction", predicate=dict(op="eq", value=False)),
            ],
        )
    )
    repeated = await proposal.stage(dict(choice, summaries=[dict(operation="fraction")]))
    for reply in (feedback, repeated):
        assert output in reply
    action = proposal.decode(dict(action="try", basis=trial["change"], change="new", why="compare"))
    assert action["basis"] == cid
    assert "add_questions" not in action
    (observation,) = action["observe"]
    assert observation["subjects"] == [{"kind": "output", "id": oid}]
    (question,) = observation["rubric"]["questions"]
    summaries = observation["rubric"]["summaries"]
    assert all(isinstance(s["predicate"]["value"], bool) for s in summaries)
    assert sorted(
        (s["question"], s["operation"], s["predicate"]["op"], s["predicate"]["value"])
        for s in summaries
    ) == [(question["id"], "fraction", "eq", False), (question["id"], "fraction", "eq", True)]
    assert "judgments" not in Session(tmp_path, "interpreter", ctx).schema()["properties"]
    ctx["mandate"]["conditions"] = [dict(type="mechanical"), dict(type="interpretive")]
    interpreter = Session(tmp_path, "interpreter", ctx)
    assert all(key not in json.dumps(interpreter.prompt) for key in ids)
    judgment = dict(condition=1, result="met", why="shown", cite=interpreter.prompt["citations"])
    result = interpreter.decode(dict(lesson="useful", judgments=[judgment]))["judgments"][0]
    assert result["files"] == [path] and result["answer_ids"] == [aid]
    with pytest.raises(ValueError):
        interpreter.decode(dict(lesson="uncited", judgments=[dict(judgment, cite=["unknown"])]))


@pytest.mark.asyncio
async def test_escaped_files_and_directories_do_not_hide_valid_evidence(tmp_path, monkeypatch):
    from loam.models import Adapter, Change, Output, Run, Sample, Submission

    from clo.evidence import scope_files

    root = tmp_path / "project"
    ctx = context(root)
    outside = tmp_path / "outside"
    outside.write_text("private")
    graph = root / "changes/c/artifact/graph"
    graph.parent.mkdir(parents=True)
    graph.write_text("graph")
    graph.with_name("linked").symlink_to(outside)
    graph.with_name("duplicate").symlink_to(graph)
    outputs = root / "comfy/output"
    outputs.mkdir(parents=True)
    (outputs / "directory").mkdir()
    (outputs / "link").symlink_to(outside)
    (outputs / "valid").write_bytes(b"result")
    (outputs / "redirect").symlink_to(graph)
    common = dict(adapter=Adapter(name="demo"), accepted_at="2026-01-01T00:00:00Z")
    write(
        root,
        Change(
            id="c",
            artifact="changes/c/artifact",
            submission=Submission(kind="instruction"),
            **common,
        ),
    )
    write(
        root,
        Run(
            id="r",
            change="c",
            origin="construction",
            requested=1,
            samples=[Sample(id="s", number=1, outcome="completed")],
            outputs=[
                Output(id=name, sample="s", path=f"comfy/output/{name}")
                for name in ("directory", "link", "redirect", "valid")
            ],
            **common,
        ),
    )
    ctx["references"] = ["c"]
    ctx["mandate"]["start"] = "c"
    proposal = Session(root, "proposer", ctx)
    expected = {"comfy/output/valid", "changes/c/artifact/graph"}
    assert set(proposal.files.values()) == expected
    (label,) = proposal.prompt["references"][0]["outputs"]
    assert proposal.files[label] == "comfy/output/valid"
    assert set(scope_files(proposal.reader, "r")) == expected

    # A previously granted label cannot follow a replacement artifact to another change.
    monkeypatch.setattr("clo.session.create_sdk_mcp_server", lambda name, tools: tools)
    (read,) = proposal.servers()["optimus"]
    (graph_label,) = proposal.prompt["references"][0]["artifact"]
    assert (await read.handler({"label": graph_label}))["content"][0]["text"] == "graph"
    other = root / "changes/other/artifact"
    other.parent.mkdir()
    graph.parent.rename(other)
    graph.parent.symlink_to(other)
    assert (await read.handler({"label": graph_label}))["is_error"]
    assert scope_files(proposal.reader, "r") == ["comfy/output/valid"]
    assert list(Session(root, "proposer", ctx).files.values()) == ["comfy/output/valid"]


@pytest.mark.asyncio
async def test_mixed_movie_and_still_labels_only_allow_still_reads_and_citations(
    tmp_path, monkeypatch
):
    from loam.models import Adapter, Change, Output, Run, Sample, Submission
    from PIL import Image

    from clo.evidence import scope_files

    ctx = context(tmp_path)
    common = dict(adapter=Adapter(name="demo"), accepted_at="2026-01-01T00:00:00Z")
    write(tmp_path, Change(id="c", submission=Submission(kind="instruction"), **common))
    Image.new("RGB", (1, 1)).save(tmp_path / "still.dat", format="PNG")
    (tmp_path / "movie.png").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (tmp_path / "movie.txt").write_text("Misleading prefix")
    write(
        tmp_path,
        Run(
            id="r",
            change="c",
            origin="construction",
            requested=1,
            samples=[Sample(id="s", number=1, outcome="completed")],
            outputs=[
                Output(id="a", sample="s", path="still.dat"),
                Output(id="b", sample="s", path="movie.png"),
                Output(id="c", sample="s", path="movie.txt", media_type="video/mp4"),
            ],
            **common,
        ),
    )
    ctx.update(
        references=["c"],
        actual="c",
        requested_intervention="edit",
        run="r",
        evidence=[],
        methods=[
            dict(
                name="judge",
                description="Compare",
                scope="output",
                parameters=[dict(name="reference", type="reference", required=True)],
                outputs=[dict(id="answer", type="boolean", method="judge")],
            )
        ],
    )
    monkeypatch.setattr("clo.session.create_sdk_mcp_server", lambda name, tools: tools)
    proposal = Session(tmp_path, "proposer", ctx)
    labels = {proposal.files[k]: k for k in proposal.prompt["references"][0]["outputs"]}
    still = labels["still.dat"]
    read = next(tool for tool in proposal.servers()["optimus"] if tool.name == "read_file")
    assert (await read.handler({"label": still}))["content"][0]["mimeType"] == "image/png"
    await proposal.stage(dict(method="judge", output="answer", parameters={"reference": still}))
    for label in (labels["movie.png"], labels["movie.txt"]):
        assert (await read.handler({"label": label}))["is_error"]
        with pytest.raises(ValueError):
            await proposal.stage(
                dict(method="judge", output="answer", parameters={"reference": label})
            )
    interpreter = Session(tmp_path, "interpreter", ctx)
    assert [interpreter.files[k] for k in interpreter.prompt["citations"]] == ["still.dat"]
    assert scope_files(interpreter.reader, "r") == ["still.dat"]


def _change(tmp_path, cid, diff):
    from loam.models import Adapter, Change, FileDelta, Submission

    at = "2026-01-01T00:00:00Z"
    write(
        tmp_path,
        Change(
            id=cid,
            submission=Submission(kind="instruction"),
            accepted_at=at,
            started_at=at,
            ended_at=at,
            outcome="completed",
            adapter=Adapter(name="demo"),
            diff=[FileDelta(path="graph.json", action="modify", patch=p) for p in diff],
        ),
    )


def test_proposer_is_oriented_on_its_basis_and_independent_lesson(tmp_path):
    ctx = context(tmp_path)
    _change(tmp_path, "opaque-one", ["node 9 steps 8 to 4"])
    _change(tmp_path, "opaque-two", [])
    ctx["tries"] = [
        dict(
            number=number,
            change=cid,
            basis=None,
            prescription=f"intervention {number}",
            reason=f"claim {number}",
            lesson=f"lesson {number}",
            assessments=[],
            outcome="completed",
            runs=[],
            observations=[],
            diagnostics=[],
        )
        for number, cid in ((1, "opaque-one"), (2, "opaque-two"))
    ]
    ctx["basis"] = "opaque-one"
    prompt = Session(tmp_path, "proposer", ctx).prompt
    assert prompt["orientation"] == dict(
        basis="t1",
        produced_by="intervention 1",
        independent_lesson="lesson 1",
        tries_left=0,
        unknown=[],
    )
    assert "node 9 steps 8 to 4" in json.dumps(prompt["basis"])
    assert prompt["tries"][0]["prescription"] == "intervention 1"
    ctx["basis"] = "opaque-two"
    ctx["tries"][1]["lesson"] = None
    unknown = Session(tmp_path, "proposer", ctx).prompt["orientation"]["unknown"]
    assert len(unknown) == 2 and "no change" in unknown[0]
    ctx["basis"] = None
    scratch = Session(tmp_path, "proposer", ctx).prompt["orientation"]
    assert scratch["basis"] == "scratch" and scratch["independent_lesson"] is None


def test_interpreter_is_told_what_cannot_be_established(tmp_path):
    ctx = context(tmp_path)
    _change(tmp_path, "opaque-one", [])
    ctx.update(actual="opaque-one", requested_intervention="edit", run=None, evidence=[])
    ctx["mandate"]["conditions"] = [dict(type="interpretive")]
    interpreter = Session(tmp_path, "interpreter", ctx)
    assert interpreter.prompt["citations"] == []
    limits = " ".join(interpreter.prompt["limits"])
    assert "No file or answer is citable" in limits and "diff is empty" in limits
    assert "citing only the listed" in reasoning._system_prompt(interpreter)


def test_proposer_guidance_separates_quality_from_requested_coverage(tmp_path):
    prompt = reasoning._system_prompt(Session(tmp_path, "proposer", context(tmp_path)))
    assert "Quality and coverage differ" in prompt
    assert "explicitly asks to compare" in prompt
