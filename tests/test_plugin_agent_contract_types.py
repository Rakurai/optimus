"""The same run crosses both published interfaces."""

from collections.abc import Sequence
from pathlib import Path

from clo.models import caller, plugin

FIXTURES = Path(__file__).parents[1] / "docs/fixtures"


class MeasuringPlugin:
    def describe(self) -> plugin.DomainDescription:
        return plugin.DomainDescription(
            identity=plugin.Identity(plugin="example", revision="local"),
            artifact="entry.py",
            surface=["entry.py"],
            execution="agent",
            row_kinds=[],
        )

    def guidance(self, role: plugin.Role, context: plugin.GuidanceContext) -> str:
        return ""

    def check(self, diff: str, context: plugin.CheckContext) -> Sequence[plugin.Objection]:
        return []

    def observe(self, request: plugin.ObservationRequest) -> Sequence[plugin.Observation]:
        return []


def test_agent_plugin_can_measure_without_executing() -> None:
    domain: plugin.DomainPlugin = MeasuringPlugin()
    assert isinstance(domain, plugin.DomainPlugin)
    assert not isinstance(domain, plugin.HookExecution)


def test_observe_receives_the_report_and_measurable_questions() -> None:
    observation = plugin.ObservationRequest.model_validate_json(
        (FIXTURES / "plugin/observation-request.json").read_bytes()
    )
    assert [q.question_id for q in observation.questions] == ["width"]
    card = caller.Iteration.model_validate_json(
        (FIXTURES / "caller/iteration-more.json").read_bytes()
    )
    images = card.inputs["images"]
    assert isinstance(images, list) and len(images) == 2
    assert observation.request.inputs["images"] == [Path(image) for image in images]
    run = card.runs[0]
    assert run.id == observation.request.execution_id
    assert run.requested == observation.request.count == 2
    assert run.realized == observation.result.realized == 1
    assert run.file_count == len(observation.result.outputs) == 2
    assert run.samples[0].files == [o.path for o in observation.result.outputs]
    assert run.samples[1].error == observation.result.failures[0].message
    assert run.samples[0].settings == observation.result.samples[0].settings
    assert run.answers[2] == caller.Answer(question="light", file="portrait.png", value=False)
    assert isinstance(run.answers[3], caller.UnavailableAnswer)
    assert card.combined == [
        caller.Reduction(summary_id="median", value=1024, total=3, available=3, missing=0)
    ]
