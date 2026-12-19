"""The conversation driver against the loopback stub gateway: turns, tools, environment,
turn limit, cancellation and the SDK containment."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import subprocess
import os
from pathlib import Path

import pytest

from clo.core import conversation
from clo.core.audit import AuditLog
from clo.core.conversation import Conversation, TurnFailed, open_conversation
from clo.core.endpoint import choose_endpoint
from clo.core.git_ops import create_worktree
from clo.core.release import CheckFeedback, EvaluationFeedback, OpeningFeedback, release
from clo.models.conversation import CheckObjection
from clo.models.policy import OptimizerConfig
from tests.git_record_support import Plugin, seed_plugin, steps
from tests.scripted_run import DEFAULT_HYPOTHESIS, DEFAULT_LESSON, SYNTHETIC_KEY, scripted_run

SRC = Path(__file__).parent.parent / "src" / "clo"
TURNS = 3
REQUEST_BOUND = 4


def _opening() -> object:
    return release(OpeningFeedback(primary_metric="score", direction="maximize"))


def _check() -> object:
    return release(
        CheckFeedback(objections=[CheckObjection(severity="high", message="fix it")])
    )


def _evaluation() -> object:
    return release(EvaluationFeedback(metrics={"score": 1.0}))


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


def test_a_three_turn_conversation_returns_each_reply_and_audits_each_turn(
    tmp_path: Path,
) -> None:
    plugin = seed_plugin(tmp_path / "p")
    config = tmp_path / "cfg"
    optimizer = OptimizerConfig(config_dir=config)

    with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
        replies = asyncio.run(_converse(plugin, optimizer, [_opening(), _check(), _evaluation()]))

    assert [run_turn.kind for run_turn in run.turns] == ["opening", "check", "evaluation"]
    assert [r.hypothesis for r in replies[:2]] == [DEFAULT_HYPOTHESIS] * 2  # type: ignore[attr-defined]
    assert replies[2].lesson == DEFAULT_LESSON  # type: ignore[attr-defined]
    log = plugin.repo / "clo" / "output" / "run-driver" / "audit.jsonl"
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == TURNS
    assert {r["outcome"] for r in records} == {"completed"}
    assert list(config.iterdir()) == []


def test_the_tools_are_exactly_the_file_tools_and_structured_output(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")

    with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
        asyncio.run(_converse(plugin, OptimizerConfig(), [_opening()]))

    assert run.tool_names() == {"Read", "Write", "Edit", "Glob", "Grep", "StructuredOutput"}


def test_inherited_environment_hazards_do_not_reach_the_cli(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")

    with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
        asyncio.run(_converse(plugin, OptimizerConfig(), [_opening(), _check()]))

    assert run.gateway.requests
    for request in run.gateway.requests:
        key = request.headers.get("x-api-key") or request.headers.get("authorization", "")
        assert SYNTHETIC_KEY in key
        assert request.body.get("model") != "inherited-model"


def test_a_model_that_never_answers_fails_at_the_turn_limit(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")
    config = tmp_path / "cfg"
    optimizer = OptimizerConfig(turn_max_turns=2, config_dir=config)

    with scripted_run(plugin, {"exp-001": [steps(7)]}, never_structured=True) as run:
        with pytest.raises(TurnFailed) as caught:
            asyncio.run(_converse(plugin, optimizer, [_opening()]))

    assert 1 <= run.requests <= REQUEST_BOUND
    assert caught.value.subtype == "error_max_turns"
    assert not caught.value.is_error
    log = plugin.repo / "clo" / "output" / "run-driver" / "audit.jsonl"
    assert json.loads(log.read_text().splitlines()[0])["outcome"] == "failed"
    assert list(config.iterdir()) == []


def test_a_response_cut_at_the_token_limit_ends_the_turn_at_once(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")
    optimizer = OptimizerConfig(max_response_tokens=1234)

    with scripted_run(plugin, {"exp-001": [steps(7)]}, cut_at_limit=True) as run:
        with pytest.raises(TurnFailed) as caught:
            asyncio.run(_converse(plugin, optimizer, [_opening()]))

    assert (caught.value.subtype, caught.value.halt_kind) == ("response_too_long", None)
    limits = [r.body["max_tokens"] for r in run.gateway.requests if r.body.get("tools")]
    assert set(limits) == {1234} and len(limits) <= 2


def test_cancelling_a_turn_removes_the_scratch_directory_and_the_child(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")
    config = tmp_path / "cfg"
    optimizer = OptimizerConfig(turn_max_turns=500, config_dir=config)
    before = set(_children())

    async def scenario(run: object) -> None:
        task = asyncio.ensure_future(_converse(plugin, optimizer, [_opening()]))
        for _ in range(600):
            if run.requests:  # type: ignore[attr-defined]
                break
            await asyncio.sleep(0.1)
        assert run.requests  # type: ignore[attr-defined]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with scripted_run(plugin, {"exp-001": [steps(7)]}, never_structured=True) as run:
        asyncio.run(scenario(run))

    assert list(config.iterdir()) == []
    assert set(_children()) - before == set()
    log = plugin.repo / "clo" / "output" / "run-driver" / "audit.jsonl"
    assert json.loads(log.read_text().splitlines()[0])["outcome"] == "cancelled"


def test_send_accepts_only_released() -> None:
    from clo.core.release import Released

    hints = inspect.get_annotations(Conversation.send, eval_str=True)
    assert hints["turn"] is Released
    source = inspect.getsource(Conversation)
    assert "query(" in source and source.count(".query(") == 1


def test_only_the_conversation_module_imports_the_sdk() -> None:
    importers = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )
            if any(n.split(".")[0] == "claude_agent_sdk" for n in names):
                importers.append(path.relative_to(SRC).as_posix())
    assert importers == [Path(conversation.__file__).relative_to(SRC).as_posix()]
