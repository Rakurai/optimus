import asyncio
import io
import json
from pathlib import Path
from typing import Any

import pytest

from loam.models import Project

from clo import cli, mandate

SECRET = "private-goal-text"


class NoChanges:
    def __init__(self, root: Path) -> None:
        self.project = Project(name="demo", adapter="demo")

    def changes(self) -> list[Any]:
        return []


class DefaultLimits:
    async def describe(self, adapter: str) -> dict[str, Any]:
        return {}

    async def limits(self) -> dict[str, Any]:
        return {}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cli, "Reader", NoChanges)
    monkeypatch.setattr(mandate, "Reader", NoChanges)
    monkeypatch.setattr(mandate, "Client", DefaultLimits)
    return tmp_path


def run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    call: str,
    stdin: bytes,
) -> tuple[int, Any, str]:
    monkeypatch.setattr("sys.argv", ["clo", call])
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin)))
    with pytest.raises(SystemExit) as stop:
        cli.main()
    captured = capsys.readouterr()
    return int(str(stop.value.code)), json.loads(captured.out), captured.err


def test_invalid_start_is_refused_with_dotted_fields_and_starts_no_work(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    request = {
        "project": str(project),
        "mandate": {
            "references": "x",
            "goal": "",
            "conditions": [{"type": "mechanical", "summary_id": ["a"], "comparator": "lt"}],
        },
    }
    code, out, _ = run(monkeypatch, capsys, "start", json.dumps(request).encode())
    assert code == 1
    fields = {e["field"] for e in out["errors"]}
    assert {
        "start",
        "goal",
        "scope",
        "references",
        "conditions.0.summary_id",
        "conditions.0.threshold",
    } <= fields
    assert not (project / ".optimus").exists()


@pytest.mark.parametrize(
    ("call", "stdin"),
    [
        ("describe", b"not json"),
        ("describe", b"[]"),
        ("describe", json.dumps({"project": "relative/dir"}).encode()),
        ("nonsense", b"{}"),
    ],
)
def test_unusable_request_is_a_refusal_not_a_fault(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], call: str, stdin: bytes
) -> None:
    code, out, _ = run(monkeypatch, capsys, call, stdin)
    assert code == 1
    assert out["errors"]


def test_unexpected_fault_exits_2_and_keeps_inputs_out_of_output(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def explode() -> None:
        raise RuntimeError(SECRET)

    monkeypatch.setattr(cli, "describe", explode)
    request = {"project": str(project), "note": SECRET}
    code, out, err = run(monkeypatch, capsys, "describe", json.dumps(request).encode())
    assert code == 2
    assert SECRET not in json.dumps(out) + err
    saved = list((project / ".optimus" / "diagnostics").glob("*.json"))
    assert len(saved) == 1
    assert saved[0].stem in out["errors"][0]["message"]
    assert SECRET not in saved[0].read_text()
    assert json.loads(saved[0].read_text())["error"] == "RuntimeError"


def test_describe_advertises_only_optimus_limits(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    request = json.dumps({"project": str(project)}).encode()
    code, out, _ = run(monkeypatch, capsys, "describe", request)
    assert code == 0
    assert set(out["limits"]) == {"max_tries", "seconds"}


def test_minimal_mandate_is_accepted_with_defaults(project: Path) -> None:
    accepted = asyncio.run(
        mandate.validate(project, {"start": None, "goal": "Reduce time", "scope": "Model code"})
    )
    assert accepted["start"] is None
    advertised = cli.dispatch("describe", {"project": str(project)})["defaults"]
    assert {
        key: accepted[key] for key in ("samples", "max_tries", "seconds", "work_limits")
    } == advertised
    assert accepted["conditions"] == []


def test_unreadable_report_keeps_the_producer_example_accessible(project):
    base = project / ".optimus" / "explorations"
    example = Path(__file__).parents[1] / "docs/contracts/examples/report.json"
    report = json.loads(example.read_text())
    good, bad = base / report["id"], base / "broken"
    good.mkdir(parents=True)
    bad.mkdir()
    cli.save(good, report)
    (bad / "report.json").write_text("{")
    request = {"project": str(project)}
    loaded, broken = cli.dispatch("list", request)
    assert broken["id"] == "broken" and broken["error"]
    assert cli.dispatch("activity", request) == []
    with pytest.raises(cli.Refused):
        cli.dispatch("read", dict(request, id=broken["id"]))
    reopened = cli.dispatch("read", dict(request, id=loaded["id"]))
    scalar, answers, cited = reopened["last_assessment"]["evidence"]
    assert scalar["value"] == 128
    assert answers["value"][0] is False and answers["missing"] == 1
    assert cited["question"] is None and cited["files"]


@pytest.mark.asyncio
async def test_required_binary_judgment_reference_refused_before_start(tmp_path, monkeypatch):
    from loam.storage import write

    monkeypatch.setattr(mandate, "Client", DefaultLimits)
    write(tmp_path, Project(name="demo", adapter="demo"))
    (tmp_path / "clip.png").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    reference = {"location": "project", "path": "clip.png"}
    request = dict(
        start=None,
        goal="Compare",
        scope="Frame",
        execution_inputs={"source": reference},
        rubric=dict(
            questions=[
                dict(
                    id="q",
                    method="judge",
                    text="Match?",
                    type="boolean",
                    parameters={"reference": reference},
                )
            ],
            summaries=[dict(id="s", question="q", operation="fraction")],
        ),
        conditions=[dict(type="mechanical", summary_id="s", comparator="eq", threshold=1)],
    )
    with pytest.raises(mandate.Refused) as refusal:
        await mandate.validate(tmp_path, request)
    assert [e["field"] for e in refusal.value.errors] == ["rubric.questions.0.parameters.reference"]
    accepted = await mandate.validate(tmp_path, dict(request, conditions=[]))
    assert accepted["execution_inputs"] == {"source": reference}
