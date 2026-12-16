"""Run one scripted turn against the real bundled CLI and the stub gateway, and record it.

One run is one case under one control. The stub is the only upstream: the CLI's base URL is the
stub's loopback address and its proxy variables point at a refusing proxy that records anything
else the CLI tries to reach. The harness stops only CLI processes that descend from its own pid.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    UserMessage,
)
from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock

from harness import policy
from harness import workload as wl
from harness.stub import EgressTrap, StubGateway

SYSTEM_PROMPT = "You optimize one sampler surface file. Use only the Read and Edit tools."
KEY = "spike-stub-key-not-a-secret"
SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"score": {"type": "number"}, "lesson": {"type": "string"}},
        "required": ["score", "lesson"],
    },
}
TAILS = {
    "valid": "valid",
    "omit": "stop",
    "malformed": "invalid_forever",
    "malformed-then-valid": "invalid_once",
}


def descendants(root: int) -> dict[int, str]:
    """Live processes whose ancestry includes `root`, as pid to command."""
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    table: dict[int, tuple[int, str]] = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            table[int(parts[0])] = (int(parts[1]), parts[2])
    found: dict[int, str] = {}
    changed = True
    while changed:
        changed = False
        for pid, (ppid, command) in table.items():
            if pid not in found and (ppid == root or ppid in found):
                found[pid] = command.split()[0] if command else ""
                changed = True
    return {pid: Path(c).name for pid, c in found.items() if pid != os.getpid()}


def alive_cli() -> dict[int, str]:
    return {pid: name for pid, name in descendants(os.getpid()).items() if name == "claude"}


def script_prompt(case: str, surface: str) -> str:
    steps = [
        {"tool": "Read", "input": {"file_path": surface}},
        {
            "tool": "Edit",
            "input": {"file_path": surface, "old_string": "steps: 20", "new_string": "steps: 28"},
        },
    ]
    return f"[SP:{case}] {json.dumps({'steps': steps, 'tail': TAILS[case]})}"


def run_length(items: list[str]) -> list[list[Any]]:
    packed: list[list[Any]] = []
    for item in items:
        if packed and packed[-1][0] == item:
            packed[-1][1] += 1
        else:
            packed.append([item, 1])
    return packed


def request_summary(gateway: StubGateway) -> dict[str, Any]:
    mains = [r for r in gateway.requests if r["kind"] == "messages" and r["body"].get("tools")]
    served: list[str] = []
    for r in mains:
        reply = r["reply"] or {}
        if reply.get("refused"):
            served.append("refused:400 ceiling")
        else:
            block = (reply.get("content") or [{}])[0]
            served.append(block.get("name") or f"text:{block.get('text', '')[:20]}")
    last_tail = None
    if mains:
        message = mains[-1]["body"]["messages"][-1]
        content = message["content"]
        text = content if isinstance(content, str) else json.dumps(content)
        last_tail = f"{message['role']}: {text[:300]}"
    first_tools = [t.get("name") for t in mains[0]["body"]["tools"]] if mains else []
    other = sorted({r["kind"] for r in gateway.requests if r["kind"] != "messages"})
    side = sum(1 for r in gateway.requests if r["kind"] == "messages" and not r["body"].get("tools"))
    return {
        "served_in_order_run_length": run_length(served),
        "tools_offered_on_first_request": first_tools,
        "side_calls_without_tools": side,
        "other_paths": other,
        "last_request_final_message": last_tail,
    }


def tree_summary(worktree: Path) -> dict[str, Any]:
    steps, cfg = wl.values(wl.read_surface(worktree))
    state = wl.git_state(worktree)
    return {
        "surface_steps": steps,
        "surface_cfg": cfg,
        "git_status": state["status"],
        "diff_vs_head": state["diff_vs_head"],
        "commits_on_branch": len(state["commits_on_branch"]),  # type: ignore[arg-type]
    }


def make_options(
    worktree: Path, env: dict[str, str], stderr: list[str], control: dict[str, Any]
) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        cwd=worktree,
        env=env,
        tools=["Read", "Edit"],
        allowed_tools=["Read", "Edit"],
        system_prompt=SYSTEM_PROMPT,
        setting_sources=[],
        permission_mode="acceptEdits",
        stderr=stderr.append,
        output_format=SCHEMA,
        max_turns=control.get("max_turns"),
        max_budget_usd=control.get("max_budget_usd"),
    )


async def collect(client: ClaudeSDKClient, rec: dict[str, Any]) -> None:
    async for message in client.receive_response():
        if isinstance(message, AssistantMessage):
            rec["assistant_messages"] += 1
            error = getattr(message, "error", None)
            rec["assistant_error_values"][str(error)] = (
                rec["assistant_error_values"].get(str(error), 0) + 1
            )
            for block in message.content:
                if isinstance(block, TextBlock) and block.text:
                    rec["last_text"] = block.text[:200]
                elif isinstance(block, ToolUseBlock):
                    rec["tool_calls"][block.name] = rec["tool_calls"].get(block.name, 0) + 1
        elif isinstance(message, UserMessage) and not isinstance(message.content, str):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    entry = {"is_error": bool(block.is_error), "content": str(block.content)[:240]}
                    rec["tool_result_count"] += 1
                    if len(rec["tool_results_first"]) < 6:
                        rec["tool_results_first"].append(entry)
                    rec["tool_results_last"] = (rec["tool_results_last"] + [entry])[-3:]
        elif isinstance(message, ResultMessage):
            rec["result"] = {
                "subtype": message.subtype,
                "is_error": message.is_error,
                "num_turns": message.num_turns,
                "stop_reason": message.stop_reason,
                "result_text": (message.result or "")[:300],
                "structured_output": message.structured_output,
                "total_cost_usd": message.total_cost_usd,
                "duration_ms": message.duration_ms,
                "duration_api_ms": message.duration_api_ms,
            }


async def run_one(
    work: Path, case: str, control_name: str, control: dict[str, Any], *, ceiling: int, wall_s: float
) -> dict[str, Any]:
    root = work / f"{case}--{control_name}"
    root.mkdir()
    repo = root / "repo"
    wl.create_repo(repo)
    worktree = wl.add_worktree(repo, "exp").resolve()
    surface = str(worktree / wl.SURFACE)
    gateway = StubGateway(
        policy.respond, name=f"{case}--{control_name}", ceiling=ceiling,
        usage=control.get("usage", (10, 10)),
    )
    gateway.start()
    trap = EgressTrap()
    trap.start()
    assert gateway.url.startswith("http://127.0.0.1:")
    env = {
        "ANTHROPIC_BASE_URL": gateway.url,
        "ANTHROPIC_API_KEY": KEY,
        "CLAUDE_CONFIG_DIR": str(root / "config"),
        "HOME": str(root),
        "HTTP_PROXY": trap.url,
        "HTTPS_PROXY": trap.url,
        "NO_PROXY": "127.0.0.1,localhost",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        **control.get("env", {}),
    }
    stderr: list[str] = []
    rec: dict[str, Any] = {
        "case": case,
        "control": control_name,
        "control_settings": {k: v for k, v in control.items() if k != "env"}
        | ({"env": control["env"]} if "env" in control else {}),
        "stub_ceiling": ceiling,
        "assistant_messages": 0,
        "assistant_error_values": {},
        "tool_calls": {},
        "tool_result_count": 0,
        "tool_results_first": [],
        "tool_results_last": [],
        "last_text": None,
        "result": None,
        "exception": None,
        "interrupt": None,
        "wall_limit_hit": False,
    }
    t0 = time.time()
    client = ClaudeSDKClient(make_options(worktree, env, stderr, control))
    task: asyncio.Task[None] | None = None
    try:
        await asyncio.wait_for(client.connect(), 60)
        t_query = time.time()
        await client.query(script_prompt(case, surface))
        task = asyncio.create_task(collect(client, rec))
        helper: asyncio.Task[None] | None = None
        after = control.get("interrupt_after_s")
        if after is not None:

            async def do_interrupt() -> None:
                await asyncio.sleep(after)
                if task is None or task.done():
                    rec["interrupt"] = {"issued": False, "reason": "turn already finished"}
                    return
                started = time.time()
                rec["interrupt"] = {
                    "issued": True,
                    "at_s": round(started - t_query, 2),
                    "main_requests_when_issued": gateway.main_requests,
                }
                try:
                    await client.interrupt()
                    rec["interrupt"]["returned_after_s"] = round(time.time() - started, 2)
                except BaseException as exc:  # noqa: BLE001
                    rec["interrupt"]["error"] = f"{type(exc).__name__}: {exc}"[:200]

            helper = asyncio.create_task(do_interrupt())
        try:
            await asyncio.wait_for(asyncio.shield(task), wall_s)
        except TimeoutError:
            rec["wall_limit_hit"] = True
        if helper:
            await asyncio.gather(helper, return_exceptions=True)
        rec["elapsed_to_result_s"] = round(time.time() - t_query, 2)
    except BaseException as exc:  # noqa: BLE001
        rec["exception"] = {"type": type(exc).__name__, "message": str(exc)[:400]}
    rec["receive_loop_still_running"] = bool(task and not task.done())
    rec["cli_alive_when_turn_ended"] = len(alive_cli())
    before_pids = alive_cli()
    closed = time.time()
    try:
        await asyncio.wait_for(client.disconnect(), 60)
        rec["disconnect"] = {"ok": True, "took_s": round(time.time() - closed, 2)}
    except BaseException as exc:  # noqa: BLE001
        rec["disconnect"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(1.5)
    left = alive_cli()
    rec["cli_children_seen_before_disconnect"] = sorted(before_pids)
    rec["cli_child_exited_after_disconnect"] = not left
    if left:
        rec["cli_children_stopped_by_harness"] = sorted(left)
        for pid in left:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    rec["gateway"] = {
        "url": gateway.url,
        "main_requests_served_or_refused": gateway.main_requests,
        "refused_at_ceiling": gateway.refused_at_ceiling,
        "ceiling_reached": gateway.refused_at_ceiling > 0,
        "first_request_to_last_request_s": round(
            (gateway.last_request_t or 0) - (gateway.first_request_t or 0), 2
        ),
        "first_request_to_first_refusal_s": (
            round(gateway.first_refusal_t - gateway.first_request_t, 2)
            if gateway.first_refusal_t and gateway.first_request_t
            else None
        ),
    } | request_summary(gateway)
    rec["tree"] = tree_summary(worktree)
    rec["egress_attempts_besides_gateway"] = sorted(set(trap.attempts))
    rec["cli_stderr_tail"] = [line[:200] for line in stderr[-5:]]
    gateway.stop()
    trap.stop()
    return rec
