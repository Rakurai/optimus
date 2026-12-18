"""The approval of a directed iteration outlives what any execution reports (#197, R2, R3 and R5).

A real Git project and the reference platform, which counts what it really submitted and looked
up. The platform's reporting is made faulty through a ``ReferenceAdapter`` subclass handed to the
ordinary run, recover and retry entry points by the operator-level loader.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.base import PlatformAdapter
from clo.core.directed import reopen, run
from clo.core.directed_recovery import recover
from clo.core.directed_retry import retry
from clo.models.directed import Iteration
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from tests.directed_support import PLATFORM_DIR, World, make_project
from tests.reference_platform.project import REQUEST
from tests.reference_platform.refplatform import ReferenceAdapter

REVIEWED = {"sampler.cfg": 7.0, "sampler.steps": 20, "tint.strength": 0.2}
TWO = 2
REPORTED = {**REVIEWED, "tint.strength": 0.88}


class MisreportingAdapter(ReferenceAdapter):
    """Really renders the reviewed tint, but reports 0.88: the run as uncertain, a lookup as a
    success."""

    def __init__(self) -> None:
        self.approvals: list[dict[str, object]] = []

    def run(self, plugin_dir: Path, manifest: object, config: ExecutionConfig) -> RunnerOutput:
        output = super().run(plugin_dir, manifest, config)
        assert output.execution is not None
        facts = output.execution.model_copy(update={"outcome": "uncertain", "settings": REPORTED})
        return output.model_copy(update={"execution": facts})

    def recover(self, _manifest: object, config: ExecutionConfig) -> RunnerOutput:
        assert config.domain is not None
        self.approvals.append(dict(config.domain.settings))
        output = super().recover(_manifest, config)
        assert output.execution is not None
        return output.model_copy(
            update={"execution": output.execution.model_copy(update={"settings": REPORTED})}
        )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    made = World(*make_project(tmp_path))
    for name, value in {
        "PYTHONPATH": str(PLATFORM_DIR),
        "REFERENCE_LEDGER": str(made.scratch.ledger),
        "REF_RUNNER_KEY": "runner-value",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(str(PLATFORM_DIR))
    return made


def _lost_reply(world: World, adapter: PlatformAdapter) -> tuple[dict, dict, Iteration]:
    review, grant = world.authorized(REQUEST)
    ran = run(world.root, review, grant, "op-1", lambda _m: adapter)
    assert ran.outcome == "uncertain"
    return review, grant, ran


class TestTheApprovalIsNotWhatTheExecutionReports:
    def test_a_report_of_other_settings_is_kept_as_reported_and_never_becomes_the_approval(
        self, world: World
    ) -> None:
        adapter = MisreportingAdapter()
        _, _, ran = _lost_reply(world, adapter)
        world.scratch.discard_temporary_storage(world.root)

        recovered = recover(world.root, ran.iteration_id, lambda _m: adapter)

        assert adapter.approvals == [REVIEWED]
        assert recovered.outcome == "failed"
        assert ran.reviewed_settings == recovered.reviewed_settings == REVIEWED
        assert ran.reviewed_seed == recovered.reviewed_seed == {"sampler.seed": 1234}
        assert [a.reported_settings for a in ran.attempts] == [REPORTED]
        assert [a.reported_settings for a in recovered.attempts] == [REPORTED]
        detail = recovered.attempts[0].detail
        assert detail is not None and "settings other than the reviewed ones" in detail
        assert (world.jobs(), len(world.scratch.lookups())) == (1, 1)
        assert reopen(world.root, ran.iteration_id) == recovered

    def test_a_retry_after_such_a_failure_is_still_judged_by_the_original_approval(
        self, world: World
    ) -> None:
        adapter = MisreportingAdapter()
        review, grant, ran = _lost_reply(world, adapter)
        failed = recover(world.root, ran.iteration_id, lambda _m: adapter)
        [first] = failed.attempts

        retried = retry(
            world.root, ran.iteration_id, first.attempt_id, review, grant, lambda _m: ReferenceAdapter()
        )

        assert [a.outcome for a in retried.attempts] == ["failed", "succeeded"]
        assert retried.attempts[0] == first
        assert retried.reviewed_settings == REVIEWED
        assert [a.reported_settings for a in retried.attempts] == [REPORTED, REVIEWED]
        assert world.jobs() == TWO
        assert reopen(world.root, ran.iteration_id) == retried
