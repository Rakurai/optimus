"""The conversation driver against the loopback stub gateway: turns, tools, environment,
turn limit, cancellation and the SDK containment."""

from __future__ import annotations

import asyncio
import subprocess
import os
from pathlib import Path

import pytest

from clo.core.audit import AuditLog
from clo.core.conversation import TurnFailed, open_conversation
from clo.core.endpoint import choose_endpoint
from clo.core.git_ops import create_worktree
from clo.core.release import CheckFeedback, OpeningFeedback, release
from clo.models.conversation import CheckObjection
from clo.models.policy import OptimizerConfig
from tests.git_record_support import Plugin, seed_plugin, steps
from tests.scripted_run import scripted_run

SRC = Path(__file__).parent.parent / "src" / "clo"
REQUEST_BOUND = 4


def _opening() -> object:
    return release(OpeningFeedback(primary_metric="score", direction="maximize"))


def _check() -> object:
    return release(
        CheckFeedback(objections=[CheckObjection(severity="high", message="fix it")])
    )


def _worktree(plugin: Plugin) -> Path:
    return create_worktree(plugin.repo, "HEAD", "wt-run-driver-exp-001")


def _children() -> list[str]:
    done = subprocess.run(
        ["pgrep", "-P", str(os.getpid())], capture_output=True, text=True, check=False
    )
    return done.stdout.split()


async def _converse(
    plugin: Plugin, optimizer: OptimizerConfig, turns: list[object]
) -> list[object]:
    endpoint = choose_endpoint(optimizer)
    audit = AuditLog(plugin.repo, "run-driver")
    replies: list[object] = []
    async with open_conversation(
        _worktree(plugin),
        endpoint=endpoint,
        optimizer=optimizer,
        audit=audit,
        experiment_id="exp-001",
    ) as talk:
        for turn in turns:
            replies.append(await talk.send(turn))  # type: ignore[arg-type]
    return replies


def test_a_response_cut_at_the_token_limit_ends_the_turn_at_once(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")
    optimizer = OptimizerConfig(max_response_tokens=1234)

    with scripted_run(plugin, {"exp-001": [steps(7)]}, cut_at_limit=True) as run:
        with pytest.raises(TurnFailed) as caught:
            asyncio.run(_converse(plugin, optimizer, [_opening()]))

    assert (caught.value.subtype, caught.value.halt_kind) == ("response_too_long", None)
    limits = [r.body["max_tokens"] for r in run.gateway.requests if r.body.get("tools")]
    assert set(limits) == {1234} and len(limits) <= 2


