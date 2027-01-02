"""Drive the detached worker against Loam records and a controlled service boundary."""

import asyncio
import json
from pathlib import Path
from threading import Event

import pytest
from claude_agent_sdk import ResultMessage
from jsonschema import Draft202012Validator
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
from loam.reader import Reader
from loam.storage import write

from clo import cli, reasoning, worker
from clo.evidence import evidence, scope_files
from clo.mandate import extend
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
    with monkeypatch.context() as startup:
        startup.setattr(cli, "running", lambda path: True)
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

    output = "comfy/output/managed/example.png"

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
        (tmp_path / output).parent.mkdir(parents=True)
        (tmp_path / output).write_bytes(b"result")
        write(
            tmp_path,
            Run(
                **done,
                id="r",
                change="c",
                origin="construction",
                requested=1,
                limitation="fixed",
                outputs=[Output(id="image", sample="s", path=output)],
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
                    files=[output],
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
@pytest.mark.parametrize("marker", ["node_info,read_guide,*,install", None, "install"])
async def test_only_proposer_gets_advertised_project_reads(search, monkeypatch, marker):
    search.m["conditions"] = [dict(type="interpretive", text="Usable?")]
    env = {"COMFY_OPT_RESOURCE_TOOLS": marker} if marker else {}
    server = {"command": "project-lookup", "env": env}
    other = {"command": "other", "env": {"COMFY_OPT_RESOURCE_TOOLS": "inspect_template"}}

    async def equipment(project):
        return [
            {"effect": "read", "guidance": "compare"},
            {"effect": "edit", "name": "comfyui", "server": other},
            {"effect": "read", "name": "other", "server": other},
            {"effect": "read", "name": "comfyui", "server": server},
        ]

    seen = {}
    reply = worker.reason

    async def capture(root, report, role, context):
        assignment = Session(root, role, context)
        seen[role] = reasoning._options(root, "offline", assignment), assignment.prompt
        return await reply(root, report, role, context)

    (search.root / ".optimus/agents").mkdir(exist_ok=True)
    monkeypatch.setattr(worker, "reason", capture)
    search.client.equipment = equipment
    await search.run()
    assert set(seen) == {"proposer", "interpreter"}
    for role, (options, prompt) in seen.items():
        enabled = role == "proposer" and marker == "node_info,read_guide,*,install"
        assert options.mcp_servers.get("comfyui") == (server if enabled else None)
        external = {t for t in options.allowed_tools if not t.startswith("mcp__optimus__")}
        assert external == (
            {"mcp__comfyui__node_info", "mcp__comfyui__read_guide"} if enabled else set()
        )
        assert ("node_info" in options.system_prompt) == enabled
        assert ("read_guide" in options.system_prompt) == enabled
        assert "inspect_template" not in options.system_prompt
        assert "project-lookup" not in json.dumps(prompt)


@pytest.mark.asyncio
async def test_moved_project_keeps_alternative_and_only_its_recorded_output(
    search, tmp_path_factory
):
    search.m["conditions"] = [dict(type="interpretive", text="Usable?")]
    await search.run()
    moved = search.root.rename(tmp_path_factory.mktemp("moved") / "project")
    manual = "comfy/output/managed/manual.png"
    (moved / manual).write_bytes(b"manual")

    report = cli.dispatch("read", {"project": str(moved), "id": search.path.name})
    assert report["alternatives"] == ["c"]
    reader = Reader(moved)
    (run,) = reader.runs(report["alternatives"][0])
    (citation,) = report["last_assessment"]["evidence"]
    assert citation["files"] == [run.outputs[0].path]
    eligible = scope_files(reader, run.id)
    assert run.outputs[0].path in eligible
    assert manual not in eligible


@pytest.mark.asyncio
async def test_stop_keeps_sample_and_scoring_usage_published_after_acknowledgement(search):
    stopped = []
    final = None
    live = [{"id": "r", "phase": "running"}]
    sibling = {"id": "other", "phase": "running"}

    async def activity(project):
        nonlocal final
        if not stopped:
            final = Reader(search.root).run("r")
            write(
                search.root,
                final.model_copy(
                    update={"ended_at": None, "outcome": None, "samples": [], "outputs": []}
                ),
            )
            (search.path / "stop").touch()
        elif live and live[0]["id"] == "r":
            write(search.root, final)
            live[:] = [{"id": "o", "phase": "scoring"}]
            write(
                search.root,
                Observation(
                    id="o", accepted_at=cli.now(), adapter=Adapter(name="test"), source_run="r"
                ),
            )
        elif live:
            at = cli.now()
            obs = Reader(search.root).observation("o")
            write(
                search.root,
                obs.model_copy(
                    update={
                        "started_at": at,
                        "ended_at": at,
                        "outcome": "stopped",
                        "usage": [Usage(role="judge", input_tokens=7)],
                    }
                ),
            )
            live.clear()
        return [*live, sibling]

    async def stop(project, id):
        stopped.append(id)
        return {"signaled": ["r"]}

    search.poll = 0
    search.client.activity = activity
    search.client.stop = stop
    await asyncio.wait_for(search.run(), timeout=5)
    report = cli.read(search.path)
    assert stopped == ["c"]
    assert report["stop_reason"] == "operator"
    assert report["interruptions"] == []
    assert report["alternatives"] == ["c"]
    assert report["tries"][0]["outcome"] == "completed"
    assert report["tries"][0]["observations"] == ["o"]
    assert report["usage"]["loam"]["c"][0]["input_tokens"] == 23
    assert report["usage"]["loam"]["o"][0]["input_tokens"] == 7
    assert report["tries"][0]["usage"]["o"][0]["input_tokens"] == 7
    assert "fixed" in report["limitations"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("damaged", "tokens"),
    [
        ("changes/c/change.json", 17),
        ("changes/c/runs/r/run.json", 17),
        ("observations/o.json", 11),
    ],
)
async def test_stop_keeps_last_readable_try_when_owned_evidence_disappears(search, damaged, tokens):
    write(
        search.root,
        Observation(
            id="o",
            accepted_at=cli.now(),
            adapter=Adapter(name="test"),
            source_run="r",
            usage=[Usage(role="judge", input_tokens=11)],
        ),
    )
    stopped = False

    async def activity(project):
        if stopped:
            return []
        if cli.read(search.path)["active"] == ["o"]:
            (search.path / "stop").touch()
        return [{"id": "o", "phase": "scoring"}]

    async def stop(project, id):
        nonlocal stopped
        stopped = True
        observation = Reader(search.root).observation("o")
        (search.root / damaged).write_text("{")
        if damaged != "observations/o.json":
            write(
                search.root,
                observation.model_copy(
                    update={
                        "started_at": cli.now(),
                        "ended_at": cli.now(),
                        "outcome": "stopped",
                        "usage": [Usage(role="judge", input_tokens=17)],
                    }
                ),
            )
        return {"signaled": ["o"]}

    search.poll = 0
    search.client.activity = activity
    search.client.stop = stop
    await asyncio.wait_for(search.run(), timeout=5)
    report = cli.read(search.path)
    (trial,) = report["tries"]
    assert trial["runs"] == ["r"] and trial["observations"] == ["o"]
    assert trial["usage"]["o"][0]["input_tokens"] == tokens
    assert report["usage"]["loam"]["o"][0]["input_tokens"] == tokens
    assert report["alternatives"] == ["c"]
    assert report["interruptions"]


@pytest.mark.asyncio
async def test_unsettled_stop_is_reported_unconfirmed_and_keeps_evidence(search):
    async def activity(project):
        (search.path / "stop").touch()
        return [{"id": "o", "phase": "scoring"}]

    async def stop(project, id):
        return {"signaled": ["o"]}

    search.client.activity = activity
    search.client.stop = stop
    search.settle_seconds = 0.05
    await asyncio.wait_for(search.run(), timeout=5)
    report = cli.read(search.path)
    assert report["stop_reason"] == "operator"
    assert report["interruptions"]
    assert report["alternatives"] == ["c"]
    assert report["usage"]["loam"]["c"][0]["input_tokens"] == 23


@pytest.mark.asyncio
@pytest.mark.parametrize("signal_lost", [False, True])
async def test_stop_keeps_evidence_and_reports_diagnostic_when_cleanup_refresh_crashes(
    search, monkeypatch, signal_lost
):
    def broken_read(reader, change):
        raise RuntimeError("private input")

    async def activity(project):
        # Let the first sample reach the published report before requesting Stop.
        if cli.read(search.path)["alternatives"]:
            (search.path / "stop").touch()
        return [{"id": "c", "phase": "scoring"}]

    async def stop(project, id):
        monkeypatch.setattr(Reader, "change", broken_read)
        if signal_lost:
            raise OSError("unreachable")
        return {"signaled": ["c"]}

    search.client.activity = activity
    search.client.stop = stop
    search.poll = 0
    await asyncio.wait_for(search.run(), timeout=5)
    report = cli.read(search.path)
    assert report["stop_reason"] == "operator"
    assert report["ended_at"] and report["active"] == []
    assert report["alternatives"] == ["c"]
    assert report["usage"]["loam"]["c"][0]["input_tokens"] == 23
    (diagnostic,) = (search.root / ".optimus" / "diagnostics").glob("*.json")
    assert diagnostic.stem in json.dumps(report["interruptions"])
    assert "private input" not in json.dumps(report) + diagnostic.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("published", [True, False])
async def test_stop_of_baseline_checks_only_run_publication_while_scoring_continues(
    search, published
):
    search.m["conditions"] = [{"relative": True}]
    at = cli.now()
    stopped = []

    async def execute(project, request):
        write(
            search.root,
            Run(
                id="b",
                change="start",
                origin="execute",
                adapter=Adapter(name="test"),
                accepted_at=at,
                started_at=at,
                requested=1,
            ),
        )
        write(
            search.root,
            Observation(id="ob", accepted_at=at, adapter=Adapter(name="test"), source_run="b"),
        )
        return {"id": "b"}

    async def activity(project):
        if not stopped:
            (search.path / "stop").touch()
            return [{"id": "b", "phase": "running"}, {"id": "ob", "phase": "scoring"}]
        if published:
            run = Reader(search.root).run("b")
            write(search.root, run.model_copy(update={"ended_at": cli.now(), "outcome": "stopped"}))
        return [{"id": "ob", "phase": "scoring"}]

    async def stop(project, id):
        stopped.append(id)
        return {"signaled": ["b"]}

    search.poll = 0
    search.client.execute = execute
    search.client.activity = activity
    search.client.stop = stop
    await asyncio.wait_for(search.run(), timeout=5)
    report = cli.read(search.path)
    assert stopped == ["b"]
    assert report["stop_reason"] == "operator"
    if published:
        assert not report["interruptions"]
    else:
        assert report["interruptions"]
    assert report["baseline"]["observations"] == ["ob"]
    assert not report["tries"]


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_file", ["change.json", "example.png"])
async def test_stop_during_history_or_media_read_keeps_try_without_late_assessment(
    search, monkeypatch, blocked_file
):
    search.m["conditions"] = [dict(type="interpretive", text="Usable?")]
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    original = Path.open
    stopped = []

    async def stop(project, id):
        stopped.append(id)
        return {"signaled": []}

    search.client.stop = stop

    def open_file(path, mode="r", *args, **kwargs):
        if path.name == blocked_file and mode.startswith("r") and not stopped:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(timeout=5)
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    task = asyncio.create_task(search.run())
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        (search.path / "stop").touch()
        await asyncio.wait_for(task, timeout=3)
        report = cli.read(search.path)
        assert report["stop_reason"] == "operator"
        assert report["alternatives"] == ["c"]
        assert report["last_assessment"] is None
        assert stopped == (["c"] if blocked_file == "change.json" else [])
        assert not report["interruptions"]
    finally:
        release.set()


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
    assert any("add_questions.0.measurement" in text for text in report["limitations"])
    assert report["tries"][0]["rubric"] == search.m["rubric"]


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
                (answer,) = session.prompt["evidence"][0]["answers"].values()
                assert answer["value"] is False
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
                await session.stage(dict(choice, parameters=dict(params, reference="unknown")))
            await session.stage(dict(choice, parameters=params))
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
    assert item["summary"]["operation"] == "fraction"
    assert item["summary"]["predicate"] == {"op": "eq", "value": True}
    assert item["available"] == item["total"] == 1
    assert earlier["rubric"] == later["rubric"] == submitted[1]["rubric"] == search.m["rubric"]


def stage_completed_changes(search):
    """Each submitted change completes with its own run and one output image<n>."""
    requests = []

    async def change(project, request):
        requests.append(request)
        n = len(requests)
        at = cli.now()
        common = dict(adapter=Adapter(name="test"), accepted_at=at, started_at=at, ended_at=at)
        done = dict(**common, outcome="completed")
        write(search.root, Change(**done, id=f"c{n}", submission=Submission(**request["source"])))
        write(
            search.root,
            Run(
                **done,
                id=f"r{n}",
                change=f"c{n}",
                origin="construction",
                requested=1,
                outputs=[Output(id=f"image{n}", sample=f"s{n}", path=f"outputs/{n}.png")],
                samples=[Sample(id=f"s{n}", number=1, outcome="completed")],
            ),
        )
        return {"id": f"c{n}"}

    search.client.change = change
    return requests


def stage_observation(search, values):
    """One independent Observe, answering each output by id, and the condition it can meet."""
    rubric = {
        "questions": [
            dict(
                id="retrospective-question",
                text="Same kite?",
                scope="output",
                type="boolean",
                method="judge",
            )
        ],
        "summaries": [
            dict(
                id="s1",
                question="retrospective-question",
                operation="fraction",
                predicate=dict(op="eq", value=True),
            )
        ],
    }
    search.m["conditions"] = [dict(type="interpretive", text="Does the kite match?")]

    async def observe(project, request):
        at = cli.now()
        answers = [
            Answer(
                id=f"a-{s['id']}",
                question="retrospective-question",
                subject=s,
                at=at,
                value=values[s["id"]],
            )
            for s in request["subjects"]
        ]
        write(
            search.root,
            Observation(
                id="later",
                subjects=request["subjects"],
                rubric=request["rubric"],
                adapter=Adapter(name="test"),
                accepted_at=at,
                started_at=at,
                ended_at=at,
                outcome="completed",
                answers=answers,
            ),
        )
        return {"id": "later"}

    search.client.observe = observe
    return rubric


def interpret(context):
    if not context.get("reconsidering"):
        return {"lesson": "Uncertain.", "judgments": []}
    (item,) = context["evidence"]
    judgment = dict(
        condition=0,
        result="met" if item["value"] else "unmet",
        rationale="Based on the new answer.",
        answer_ids=item["answer_ids"],
    )
    return {"lesson": f"lesson {context['reconsidering']}", "judgments": [judgment]}


def outputs(*numbers):
    return [dict(kind="output", id=f"image{n}") for n in numbers]


@pytest.mark.asyncio
async def test_one_observe_reconsiders_every_touched_try_before_stopping_for_attainment(
    search, monkeypatch
):
    search.m["max_tries"] = 3
    stage_completed_changes(search)
    rubric = stage_observation(search, {"image1": True, "image2": False})

    briefings = []

    async def reasoning(root, report, role, context):
        if role == "interpreter":
            if context.get("reconsidering"):
                session = Session(root, role, context)
                briefings.append(
                    [
                        [session.ids[a["answer"]] for o in t["observations"] for a in o["answers"]]
                        for t in session.prompt["tries"]
                    ]
                )
            return interpret(context)
        tries = len(context["tries"])
        observe = [dict(subjects=outputs(1, 2), rubric=rubric)] if tries == 2 else []
        return dict(instruction="edit", reason="r", observe=observe)

    monkeypatch.setattr(worker, "reason", reasoning)
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "target"
    assert briefings == [[["a-image1"], []], [["a-image1"], ["a-image2"]]]
    one, two = report["tries"]
    assert [a["verdict"] for a in one["assessments"]] == ["inconclusive", "met"]
    assert [a["verdict"] for a in two["assessments"]] == ["inconclusive", "unmet"]
    assert report["attainment"] == {"try_number": 1, "assessment": one["assessments"][1]}
    assert report["last_assessment"] == two["assessments"][1]
    assert report["verdict"] == "met"
    assert one["observations"] == two["observations"] == ["later"]
    assert one["rubric"] == two["rubric"] == search.m["rubric"]
    both = dict(add_questions=rubric["questions"], add_summaries=rubric["summaries"])
    for t, value in ((one, 1), (two, 0)):
        (item,) = evidence(search.root, extend(t["rubric"], both), t["runs"][0], ["later"])
        assert t["lesson"] == t["assessments"][0]["lesson"] == "Uncertain."
        cited, citation = t["assessments"][1]["evidence"]
        assert citation["answer_ids"] == item["answer_ids"]
        assert item["value"] == cited["value"] == value
        assert item["available"] == item["total"] == 1


@pytest.mark.asyncio
async def test_unattained_reconsideration_continues_with_labelled_retrospective(
    search, monkeypatch
):
    search.m["max_tries"] = 3
    stage_completed_changes(search)
    # The starting run and first try share a question. Only the try is reassessed.
    start = await search.client.change(search.project, {"source": {"kind": "instruction"}})
    search.basis = search.m["start"] = start["id"]
    rubric = stage_observation(search, {"image1": True, "image2": False})
    prompts = []
    following = []

    async def reasoning(root, report, role, context):
        session = Session(root, role, context)
        if role == "interpreter":
            if context.get("previous_observations"):
                trial = session.prompt["tries"][0]
                following.append(
                    [
                        [session.ids[a["answer"]] for o in group for a in o["answers"]]
                        for group in (trial["observations"], session.prompt["earlier"])
                    ]
                )
            return interpret(context)
        prompts.append(session.prompt)
        if len(context["tries"]) == 2:
            return {"stop_reason": "enough"}
        observe = [dict(subjects=outputs(1, 2), rubric=rubric)] if context["tries"] else []
        return dict(instruction="edit", reason="r", observe=observe)

    monkeypatch.setattr(worker, "reason", reasoning)
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "strategic" and report["attainment"] is None
    assert [a["verdict"] for a in report["tries"][0]["assessments"]] == ["inconclusive", "unmet"]
    assert following == [[["a-image2"], ["a-image1"]]]
    first, second = prompts[1]["tries"][0], prompts[2]["tries"][0]
    assert "retrospective" not in first
    assert second["lesson"] == "lesson 1"
    (item,) = second["retrospective"]
    assert item["text"] == "Same kite?"
    assert item["question"] == second["observations"][0]["answers"][0]["question"]
    assert "retrospective-question" not in json.dumps(second)
    assert (item["value"], item["available"], item["total"]) == (0, 1, 1)
    assert "later" not in json.dumps(second["retrospective"])
    assert "a-image2" not in json.dumps(second["retrospective"])


@pytest.mark.asyncio
async def test_intervention_carries_only_operator_context_and_keeps_first_idea_until_success(
    search, monkeypatch
):
    m = search.m
    m.update(
        max_tries=3,
        goal="width goal",
        scope="width 120 then 152",
        context="Operator note.",
        first_idea="Set width 120.",
        controls={"steps": 4},
        work_limits={"seconds": 9},
    )
    search.first = m["first_idea"]
    submitted = []
    first = search.client.change
    pending = []
    prompts = {}

    async def change(project, request):
        submitted.append(request)
        if len(submitted) == 1:
            raise Refused([{"field": "source", "message": "declined"}])
        return await first(project, request)

    async def reasoning(root, report, role, context):
        session = Session(root, role, context)
        prompts[role, len(context["tries"])] = session.prompt
        if role == "interpreter":
            return {"lesson": "lesson", "judgments": []}
        pending.append(context["first_idea_pending"])
        if len(context["tries"]) == 2:
            return {"stop_reason": "enough"}
        return dict(instruction="Set width 120.", reason="r")

    search.client.change = change
    monkeypatch.setattr(worker, "reason", reasoning)
    await search.run()
    assert pending == ["Set width 120.", "Set width 120.", None]
    for request in submitted:
        assert request["context"] == "Operator note."
        assert "152" not in json.dumps(request)
        assert request["controls"] == {"steps": 4} and request["limits"] == {"seconds": 9}
    assert [r["source"]["instruction"] for r in submitted] == ["Set width 120."] * 2
    assert prompts["interpreter", 2]["actual"]["no_recorded_change"] is True
    assert prompts["proposer", 2]["tries"][1]["no_recorded_change"] is True


@pytest.mark.asyncio
async def test_proposer_corrects_a_failed_try_label_before_commissioning_builder(
    search, monkeypatch
):
    search.m["max_tries"] = 2
    at = cli.now()
    write(
        search.root,
        Change(
            id="failed",
            adapter=Adapter(name="test"),
            accepted_at=at,
            started_at=at,
            ended_at=at,
            outcome="failed",
            submission=Submission(kind="instruction", instruction="Increase width"),
        ),
    )
    search.report["tries"].append(
        dict(
            number=1,
            basis=None,
            change="failed",
            prescription="Increase width",
            reason="Allow more detail",
            outcome="failed",
            lesson="Use a smaller increase",
            assessments=[],
            diagnostics=[],
            runs=[],
            observations=[],
        )
    )
    submitted = stage_completed_changes(search)
    edit = "Use a smaller increase than t1 and set the width to 768."
    why = "Compare the measured width."

    async def describe(adapter):
        width = dict(id="width", type="integer", method="measure", measurement="width", unit="px")
        size = dict(name="size", description="Size", scope="output", parameters=[], outputs=[width])
        return {"methods": [size]}

    class Client:
        def __init__(self, options):
            self.validator = Draft202012Validator(options.output_format["schema"])
            self.servers = options.mcp_servers

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def query(self, prompt):
            pass

        async def receive_response(self):
            answer = {"lesson": "No clear difference."}
            if not self.validator.is_valid(answer):
                add = next(t for t in self.servers["optimus"] if t.name == "add_questions")
                await add.handler({"method": "size", "output": "width"})
                answer = {"action": "try", "basis": "scratch", "change": edit, "why": why}
                for invalid in ("", "   ", "t1", "  t1\n"):
                    assert not self.validator.is_valid(dict(answer, change=invalid))
                assert not self.validator.is_valid(dict(answer, basis="t1"))
                self.validator.validate({"action": "stop", "why": "No further intervention"})
            self.validator.validate(answer)
            yield ResultMessage(
                subtype="success",
                duration_ms=0,
                duration_api_ms=0,
                is_error=False,
                num_turns=3,
                session_id="offline",
                result="",
                structured_output=answer,
            )

    search.client.describe = describe
    monkeypatch.setattr("clo.session.create_sdk_mcp_server", lambda name, tools: tools)
    monkeypatch.setattr(reasoning, "ClaudeSDKClient", Client)
    monkeypatch.setattr(worker, "reason", reasoning.reason)
    await search.run()
    report = cli.read(search.path)
    assert report["stop_reason"] == "budget", report["explanation"]
    (request,) = submitted
    assert request["source"] == {"kind": "instruction", "instruction": edit}
    assert [q["measurement"] for q in request["rubric"]["questions"]] == ["width"]
    assert report["tries"][-1]["reason"] == why
