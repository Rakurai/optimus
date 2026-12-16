"""Spike B drivers: SDK failure cases, Check retry caps, and the whole workload under network faults.

Everything runs the real bundled CLI through the SDK against a scripted gateway. Optimus-side
decisions (Check, platform run, evaluation, commit) are deterministic code in `harness.workload`.
The Optimus run loop itself is not executed: where a record says what Optimus does with an
outcome, that is read from `docs/architecture.md` and `src/clo/core/run_loop.py`.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    UserMessage,
)
from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock

from harness import policies
from harness import workload as wl
from harness.faults import DropProxy, FaultGateway, dead_port_url
from harness.stub_gateway import EgressTrap

SYSTEM_PROMPT = "You optimize one sampler surface file. Use only the Read and Edit tools."
KEY = "failure-stub-key-not-a-secret"


def cli_pids() -> set[int]:
    out = subprocess.run(["ps", "-A", "-o", "pid=,command="], capture_output=True, text=True, check=True).stdout
    return {int(line.split(None, 1)[0]) for line in out.splitlines() if "_bundled/claude" in line}


class Net:
    """The network the CLI sees besides the gateway: a proxy that refuses, drops, holds, or is absent."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.server: Any = None
        if mode == "refuse":
            self.server = EgressTrap()
            self.url = self.server.url
        elif mode in ("drop", "blackhole"):
            self.server = DropProxy(mode)
            self.url = self.server.url
        elif mode == "dead":
            self.url = dead_port_url()
        else:
            raise ValueError(mode)
        if self.server is not None:
            self.server.start()

    def attempts(self) -> list[str]:
        if self.mode == "refuse":
            return list(self.server.attempts)
        if self.server is not None:
            return [line for _, line in self.server.attempts]
        return []

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()


def script_prompt(name: str, steps: list[dict[str, Any]]) -> str:
    return f"[TF:SCRIPT:{name}] {json.dumps({'steps': steps})}"


def read_step(path: str) -> dict[str, Any]:
    return {"tool": "Read", "input": {"file_path": path}}


def edit_step(path: str, old: str, new: str) -> dict[str, Any]:
    return {"tool": "Edit", "input": {"file_path": path, "old_string": old, "new_string": new}}


def build_env(gateway: FaultGateway, net: Net, config: Path, *, flags_on: bool, extra: dict[str, str] | None) -> dict[str, str]:
    env = {
        "ANTHROPIC_BASE_URL": gateway.url,
        "ANTHROPIC_API_KEY": KEY,
        "CLAUDE_CONFIG_DIR": str(config),
        "HOME": str(config.parent),
        "HTTP_PROXY": net.url,
        "HTTPS_PROXY": net.url,
        "NO_PROXY": "127.0.0.1,localhost",
    }
    if flags_on:
        env |= {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1"}
    return env | (extra or {})


def make_options(wt: Path, env: dict[str, str], stderr: list[str], output_format: dict[str, Any] | None = None) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        cwd=wt,
        env=env,
        tools=["Read", "Edit"],
        allowed_tools=["Read", "Edit"],
        system_prompt=SYSTEM_PROMPT,
        setting_sources=[],
        permission_mode="acceptEdits",
        stderr=stderr.append,
        output_format=output_format,
    )


async def collect(client: ClaudeSDKClient, rec: dict[str, Any]) -> None:
    async for message in client.receive_response():
        if isinstance(message, SystemMessage):
            continue
        if isinstance(message, AssistantMessage):
            entry: dict[str, Any] = {"error": getattr(message, "error", None), "blocks": []}
            for block in message.content:
                if isinstance(block, TextBlock):
                    entry["blocks"].append({"text": block.text})
                elif isinstance(block, ToolUseBlock):
                    entry["blocks"].append({"tool_use": block.name, "input": block.input})
            rec["assistant"].append(entry)
        elif isinstance(message, UserMessage) and not isinstance(message.content, str):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    rec["tool_results"].append({"is_error": bool(block.is_error), "content": str(block.content)[:300]})
        elif isinstance(message, ResultMessage):
            rec["result"] = {
                "subtype": message.subtype,
                "is_error": message.is_error,
                "num_turns": message.num_turns,
                "result": (message.result or "")[:400],
                "stop_reason": message.stop_reason,
                "duration_ms": message.duration_ms,
                "duration_api_ms": message.duration_api_ms,
                "structured_output": message.structured_output,
            }


def main_requests(gateway: FaultGateway) -> list[dict[str, Any]]:
    mains = [r for r in gateway.requests if r["kind"] == "messages" and r["body"].get("tools")]
    if not mains:
        return []
    t0 = mains[0]["t"]
    rows = [
        {
            "n": i + 1,
            "at_s": round(r["t"] - t0, 1),
            "served": (r["reply"] or {}).get("fault", "normal"),
            "stream": bool(r["body"].get("stream")),
            "messages_in_request": len(r["body"].get("messages", [])),
            **{k: v for k, v in (r["reply"] or {}).items() if k == "code"},
        }
        for i, r in enumerate(mains)
    ]
    if len(rows) > 24:
        return [*rows[:12], {"omitted_requests": len(rows) - 24}, *rows[-12:]]
    return rows


def request_count(gateway: FaultGateway) -> int:
    return sum(1 for r in gateway.requests if r["kind"] == "messages" and r["body"].get("tools"))


def last_prompt_tail(gateway: FaultGateway) -> str | None:
    mains = [r for r in gateway.requests if r["kind"] == "messages" and r["body"].get("tools")]
    if not mains:
        return None
    message = mains[-1]["body"]["messages"][-1]
    content = message["content"]
    text = content if isinstance(content, str) else " ".join(b.get("text", b.get("type", "")) for b in content)
    return f"{message['role']}: {text[:300]}"


def surface_summary(wt: Path) -> dict[str, Any]:
    steps, cfg = wl.values(wl.read_surface(wt))
    state = wl.git_state(wt)
    return {
        "steps": steps,
        "cfg": cfg,
        "status": state["status"],
        "commits_on_branch": state["commits_on_branch"],
        "head": state["head"],
    }


async def single_turn_case(
    work: Path,
    case: str,
    *,
    faults: list[dict[str, Any]],
    steps: list[dict[str, Any]] | None = None,
    wall_s: float = 90,
    env_extra: dict[str, str] | None = None,
    output_format: dict[str, Any] | None = None,
    interrupt_after: float | None = None,
    cancel_after: float | None = None,
    prompt_override: str | None = None,
) -> dict[str, Any]:
    root = work / case
    root.mkdir()
    repo = root / "repo"
    wl.create_repo(repo)
    wt = wl.add_worktree(repo, "exp")
    surface = str(wt / wl.SURFACE)
    gateway = FaultGateway(policies.respond, name=case)
    gateway.start()
    net = Net("refuse")
    gateway.queue_faults(*faults)
    stderr: list[str] = []
    env = build_env(gateway, net, root / "config", flags_on=True, extra=env_extra)
    if steps is None:
        steps = [read_step(surface), edit_step(surface, "steps: 20", "steps: 28")]
    prompt = prompt_override or script_prompt(case, steps)
    rec: dict[str, Any] = {
        "case": case,
        "faults": faults,
        "assistant": [],
        "tool_results": [],
        "result": None,
        "exception": None,
        "interrupt": None,
    }
    before = cli_pids()
    t0 = time.time()
    client = ClaudeSDKClient(make_options(wt, env, stderr, output_format))
    task: asyncio.Task[None] | None = None
    try:
        await asyncio.wait_for(client.connect(), 60)
        await client.query(prompt)
        task = asyncio.create_task(collect(client, rec))
        helper: asyncio.Task[None] | None = None
        if interrupt_after is not None:
            async def do_interrupt() -> None:
                await asyncio.sleep(interrupt_after)
                started = time.time()
                try:
                    await client.interrupt()
                    rec["interrupt"] = {"issued_at_s": round(started - t0, 1), "returned_after_s": round(time.time() - started, 1), "error": None}
                except BaseException as exc:  # noqa: BLE001
                    rec["interrupt"] = {"issued_at_s": round(started - t0, 1), "error": f"{type(exc).__name__}: {exc}"[:200]}

            helper = asyncio.create_task(do_interrupt())
        if cancel_after is not None:
            await asyncio.sleep(cancel_after)
            task.cancel()
            rec["cancelled_task_at_s"] = round(time.time() - t0, 1)
            try:
                await task
            except asyncio.CancelledError:
                rec["task_end"] = "CancelledError"
        else:
            try:
                await asyncio.wait_for(asyncio.shield(task), wall_s)
            except TimeoutError:
                rec["wall_timeout_s"] = wall_s
        if helper:
            await asyncio.gather(helper, return_exceptions=True)
    except BaseException as exc:  # noqa: BLE001
        rec["exception"] = {"type": type(exc).__name__, "message": str(exc)[:500]}
    rec["receive_loop_still_running"] = bool(task and not task.done())
    rec["elapsed_to_outcome_s"] = round(time.time() - t0, 1)
    mid = cli_pids() - before
    rec["cli_children_before_disconnect"] = len(mid)
    closed = time.time()
    try:
        await asyncio.wait_for(client.disconnect(), 60)
        rec["disconnect"] = {"ok": True, "took_s": round(time.time() - closed, 1)}
    except BaseException as exc:  # noqa: BLE001
        rec["disconnect"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(1.5)
    rec["cli_children_after_disconnect"] = len(cli_pids() - before)
    rec["gateway_request_count"] = request_count(gateway)
    rec["gateway_requests"] = main_requests(gateway)
    rec["last_request_final_message"] = last_prompt_tail(gateway)
    rec["tree"] = surface_summary(wt)
    rec["cli_stderr_tail"] = [line[:200] for line in stderr[-6:]]
    rec["egress_attempts"] = sorted(set(net.attempts()))
    gateway.stop()
    net.stop()
    return rec


async def cap_case(work: Path, case: str, *, cap: int, stubborn: bool) -> dict[str, Any]:
    """The proposer's Check loop as `core/role_loop.py` runs it, with one conversation per iteration.

    `cap` is the number of retries after the first attempt. A first edit sets steps to 40, which
    exceeds the platform step ceiling of 30. After a rejection Optimus restores the surface and
    sends the objection; a compliant model then sets 28, a stubborn one sets 40 again.
    """
    root = work / case
    root.mkdir()
    repo = root / "repo"
    wl.create_repo(repo)
    wt = wl.add_worktree(repo, "exp")
    surface = str(wt / wl.SURFACE)
    gateway = FaultGateway(policies.respond, name=case)
    gateway.start()
    net = Net("refuse")
    stderr: list[str] = []
    env = build_env(gateway, net, root / "config", flags_on=True, extra=None)
    client = ClaudeSDKClient(make_options(wt, env, stderr))
    attempts: list[dict[str, Any]] = []
    outcome = "unknown"
    await client.connect()
    try:
        feedback = ""
        n = 0
        while True:
            target = "40" if (n == 0 or stubborn) else "28"
            steps = [read_step(surface), edit_step(surface, "steps: 20", f"steps: {target}")]
            prompt = script_prompt(case, steps)
            if feedback:
                prompt = f"{prompt}\n[OPT:REJECTED] {feedback}"
            turn: dict[str, Any] = {"assistant": [], "tool_results": [], "result": None}
            await client.query(prompt)
            await asyncio.wait_for(collect(client, turn), 120)
            n += 1
            edits = sum(1 for a in turn["assistant"] for b in a["blocks"] if b.get("tool_use") == "Edit")
            result = wl.check(wt)
            attempt = {"attempt": n, "edit_tool_calls": edits, "check_passed": result.passed, "objection": result.objection}
            attempts.append(attempt)
            if result.passed:
                outcome = "passed"
                break
            wl.git(wt, "checkout", "--", wl.SURFACE)
            attempt["restored"] = True
            if n > cap:
                outcome = "check_burnout_abandon"
                break
            feedback = result.objection or ""
        if outcome == "passed":
            platform = wl.FakePlatform()
            evaluation = wl.evaluate(platform.run(wt))
            sha = wl.commit_experiment(wt, hypothesis="more steps", lesson="Lesson: ok", score=evaluation.score)
            attempts[-1]["committed"] = sha
    finally:
        await asyncio.wait_for(client.disconnect(), 60)
    rec = {
        "case": case,
        "cap": cap,
        "stubborn_model": stubborn,
        "attempts": attempts,
        "outcome": outcome,
        "edit_attempts": sum(a["edit_tool_calls"] for a in attempts),
        "checks_run": len(attempts),
        "gateway_requests": request_count(gateway),
        "tree": surface_summary(wt),
    }
    gateway.stop()
    net.stop()
    return rec


async def workload_case(work: Path, case: str, *, net_mode: str, flags_on: bool, wall_s: float = 300) -> dict[str, Any]:
    """The whole sampler workload on one conversation, with the CLI's network set to `net_mode`.

    Turns: plan (steps 40, Check rejects, restored), corrected edit (steps 28, Check passes,
    platform run, evaluation gives a repair direction), repair edit (cfg 5.5, Check passes,
    platform run, evaluation succeeds, commit), then a lesson turn.
    """
    root = work / case
    root.mkdir()
    repo = root / "repo"
    wl.create_repo(repo)
    wt = wl.add_worktree(repo, "exp")
    surface = str(wt / wl.SURFACE)
    gateway = FaultGateway(policies.respond, name=case)
    gateway.start()
    net = Net(net_mode)
    stderr: list[str] = []
    env = build_env(gateway, net, root / "config", flags_on=flags_on, extra=None)
    client = ClaudeSDKClient(make_options(wt, env, stderr))
    rec: dict[str, Any] = {"case": case, "net": net_mode, "traffic_flags_on": flags_on, "turns": [], "completed": False}
    t0 = time.time()
    platform = wl.FakePlatform()
    try:
        await asyncio.wait_for(client.connect(), 120)
        rec["connect_s"] = round(time.time() - t0, 1)

        async def turn(label: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
            started = time.time()
            data: dict[str, Any] = {"label": label, "assistant": [], "tool_results": [], "result": None}
            await client.query(script_prompt(case, steps))
            await asyncio.wait_for(collect(client, data), wall_s)
            data["took_s"] = round(time.time() - started, 1)
            data["result"] = (data["result"] or {}) | {}
            rec["turns"].append({k: data[k] for k in ("label", "took_s")} | {"subtype": (data["result"] or {}).get("subtype"), "is_error": (data["result"] or {}).get("is_error")})
            return data

        await turn("plan", [read_step(surface), edit_step(surface, "steps: 20", "steps: 40")])
        first = wl.check(wt)
        rec["check_1"] = {"passed": first.passed, "objection": first.objection}
        wl.git(wt, "checkout", "--", wl.SURFACE)
        await turn("corrected", [read_step(surface), edit_step(surface, "steps: 20", "steps: 28")])
        second = wl.check(wt)
        rec["check_2"] = {"passed": second.passed}
        evaluation = wl.evaluate(platform.run(wt))
        rec["evaluation_1"] = {"score": evaluation.score, "direction": evaluation.direction}
        await turn("repair", [read_step(surface), edit_step(surface, "cfg: 7.0", "cfg: 5.5")])
        third = wl.check(wt)
        rec["check_3"] = {"passed": third.passed}
        evaluation = wl.evaluate(platform.run(wt))
        rec["evaluation_2"] = {"score": evaluation.score, "direction": evaluation.direction}
        if third.passed and evaluation.score >= wl.BASELINE_SCORE + 0.02:
            rec["committed"] = wl.commit_experiment(wt, hypothesis="more steps, lower cfg", lesson="Lesson: ok", score=evaluation.score)
        await turn("lesson", [])
        rec["completed"] = True
    except BaseException as exc:  # noqa: BLE001
        rec["exception"] = {"type": type(exc).__name__, "message": str(exc)[:400]}
    rec["elapsed_s"] = round(time.time() - t0, 1)
    try:
        await asyncio.wait_for(client.disconnect(), 60)
    except BaseException as exc:  # noqa: BLE001
        rec["disconnect_error"] = f"{type(exc).__name__}: {exc}"[:200]
    rec["gateway_requests"] = request_count(gateway)
    rec["non_gateway_attempts"] = sorted(set(net.attempts()))
    rec["non_gateway_attempt_count"] = len(net.attempts())
    rec["tree"] = surface_summary(wt)
    rec["cli_stderr_tail"] = [line[:200] for line in stderr[-4:]]
    gateway.stop()
    net.stop()
    return rec
