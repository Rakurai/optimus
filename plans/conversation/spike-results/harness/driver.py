"""The Optimus-side driver: the process that owns the Claude SDK client.

The orchestrator starts one driver process per scenario. The driver runs the experiment loop,
owns every `ClaudeSDKClient` (and so the CLI child processes), makes the deterministic decisions
(Check, platform run, evaluation, commit) and appends what it observed to an events file.

    python -m harness.driver SCENARIO --work DIR --gateway URL --events FILE [--session-id ID]

Scenarios: `run-a`, `run-b-lean`, `run-b-full`, `crash-a`, `crash-b-lean`,
`resume-same-cwd`, `continue-new-cwd`, `resume-fresh-checkout`, `fresh-experiment`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SystemMessage,
    UserMessage,
)
from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock

from harness import workload as wl

SYSTEM_PROMPT = (
    "You optimize one sampler surface file. Use only the Read and Edit tools. "
    "Edit exactly the file the user names, then stop."
)
CHECK_CAP = 3
REPAIR_CAP = 2


class Events:
    def __init__(self, path: Path) -> None:
        self._path = path

    def emit(self, event: str, /, **fields: Any) -> None:
        with self._path.open("a") as handle:
            handle.write(json.dumps({"event": event, "t": time.time(), **fields}, default=str))
            handle.write("\n")


def post_label(gateway: str, label: str) -> None:
    request = urllib.request.Request(
        f"{gateway}/__label",
        data=json.dumps({"label": label}).encode(),
        headers={"content-type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=10).read()


def child_pids(parent: int) -> list[dict[str, Any]]:
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    found = []
    for line in out.splitlines():
        pid, ppid, command = line.split(None, 2)
        if int(ppid) == parent and "claude" in command:
            found.append({"pid": int(pid), "command": Path(command.split()[0]).name})
    return found


@dataclass
class Ledger:
    """What Optimus knows between turns. Design (b) builds its seeds from this."""

    path: str
    evaluated_tree: str
    hypothesis: str = "more sampler steps improve fidelity"
    rejections: list[dict[str, str]] = field(default_factory=list)
    evaluations: list[dict[str, Any]] = field(default_factory=list)
    direction: str | None = None
    objection: str | None = None
    rejected_diff: str | None = None
    report: str | None = None
    run_id: str | None = None


def plan_body(ledger: Ledger) -> str:
    return (
        "Experiment exp-001 on branch clo/experiments/r1. Goal: raise the metric `aesthetic` "
        f"(baseline {wl.BASELINE_SCORE}). You may edit only {ledger.path}. "
        f"Hypothesis: {ledger.hypothesis}. Edit the file accordingly, then stop."
    )


def delta_prompt(kind: str, ledger: Ledger) -> str:
    """Design (a): the turn adds only the new evidence to a conversation that remembers the rest."""
    if kind == "PLAN":
        return f"[OPT:PLAN] {plan_body(ledger)}"
    if kind == "REJECTED":
        return (
            f"[OPT:REJECTED] Check rejected your edit and Optimus restored {ledger.path} to its "
            f"previous content. Objection: {ledger.objection}. Edit again."
        )
    if kind == "EVAL":
        return (
            f"[OPT:EVAL] Platform {ledger.run_id} finished. Local evaluation: {ledger.report}. "
            f"Evaluator direction: {ledger.direction}. Edit {ledger.path} accordingly."
        )
    return f"[OPT:LESSON] Final result: {ledger.report}. State the lesson in one sentence."


def seed_prompt(kind: str, ledger: Ledger, selection: str, tree_diff: str) -> str:
    """Design (b): a new conversation seeded with the evidence Optimus selects.

    `lean` carries only unresolved evidence: the latest objection and the latest evaluator
    direction still outstanding. `full` also carries every earlier Check objection.
    """
    parts = [f"[OPT:{kind}] {plan_body(ledger)}"]
    if kind != "PLAN":
        parts.append("Optimus ended the previous conversation; this is a new one.")
        parts.append(f"Current tree, as a diff against the baseline:\n{tree_diff or '(no change)'}")
    if kind == "REJECTED":
        parts.append(f"Rejected edit, restored by Optimus:\n{ledger.rejected_diff}")
        parts.append(f"Objection: {ledger.objection}. Edit again.")
        if ledger.direction:
            parts.append(f"Evaluator direction still outstanding: {ledger.direction}.")
    if kind == "EVAL":
        parts.append(
            f"Platform {ledger.run_id} finished. Local evaluation: {ledger.report}. "
            f"Evaluator direction: {ledger.direction}. Edit {ledger.path} accordingly."
        )
    if kind == "LESSON":
        parts.append(f"Final result: {ledger.report}. State the lesson in one sentence.")
    if selection == "full" and kind != "PLAN":
        history = [
            f"- Check rejected steps edit: {r['objection']}"
            for r in ledger.rejections
            if r["objection"] != ledger.objection or kind != "REJECTED"
        ]
        if history:
            parts.append("Earlier objections in this experiment:\n" + "\n".join(history))
    return "\n".join(parts)


class Session:
    """Builds options and runs turns. Plain functions over the SDK; no policy lives here."""

    def __init__(self, args: argparse.Namespace, events: Events, worktree: Path) -> None:
        self.args = args
        self.events = events
        self.worktree = worktree
        self.hook_calls: list[dict[str, Any]] = []
        self.cli_stderr: list[str] = []

    def options(
        self, *, resume: str | None = None, continue_conversation: bool = False,
        gateway: str | None = None,
    ) -> ClaudeAgentOptions:
        surface = str(self.worktree / wl.SURFACE)
        return ClaudeAgentOptions(
            cwd=self.worktree,
            env=cli_env(self.args, gateway),
            tools=["Read", "Edit"],
            allowed_tools=["Read", "Edit"],
            system_prompt=SYSTEM_PROMPT,
            setting_sources=[],
            permission_mode="acceptEdits",
            resume=resume,
            continue_conversation=continue_conversation,
            stderr=self.cli_stderr.append,
            hooks={
                "PreToolUse": [HookMatcher(matcher="Read|Edit", hooks=[self._guard(surface)])],
                "PostToolUse": [HookMatcher(matcher="Edit", hooks=[self._record_edit])],
            },
        )

    def _guard(self, surface: str) -> Any:
        async def guard(data: dict[str, Any], tool_use_id: str | None, _ctx: Any) -> dict[str, Any]:
            path = data["tool_input"].get("file_path")
            allowed = os.path.realpath(path) == os.path.realpath(surface)
            self.hook_calls.append(
                {"hook": "PreToolUse", "tool": data["tool_name"], "allowed": allowed}
            )
            reason = None if allowed else f"{path} is outside the optimization surface"
            if allowed and data["tool_name"] == "Edit" and self.args.scenario.endswith("-hook"):
                steps = re.search(r"steps: (\d+)", data["tool_input"].get("new_string", ""))
                if steps and int(steps.group(1)) > wl.STEP_CEILING:
                    reason = (
                        f"steps {steps.group(1)} exceeds the platform step ceiling of "
                        f"{wl.STEP_CEILING}"
                    )
            if reason is None:
                return {}
            self.hook_calls[-1]["allowed"] = False
            self.hook_calls[-1]["reason"] = reason
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }

        return guard

    async def _record_edit(
        self, data: dict[str, Any], tool_use_id: str | None, _ctx: Any
    ) -> dict[str, Any]:
        self.hook_calls.append(
            {
                "hook": "PostToolUse",
                "tool": data["tool_name"],
                "old_string": data["tool_input"].get("old_string"),
                "new_string": data["tool_input"].get("new_string"),
            }
        )
        return {}

    async def run_turn(
        self, client: ClaudeSDKClient, label: str, prompt: str, gateway: str | None = None
    ) -> dict[str, Any]:
        post_label(gateway or self.args.gateway, label)
        self.hook_calls.clear()
        before = wl.read_surface(self.worktree)
        await client.query(prompt)
        record: dict[str, Any] = {
            "label": label,
            "prompt": prompt,
            "assistant": [],
            "tool_results": [],
            "session_id": None,
            "result": None,
        }
        async for message in client.receive_response():
            if isinstance(message, SystemMessage) and message.subtype == "init":
                record["session_id"] = message.data.get("session_id")
            elif isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock):
                        record["assistant"].append({"text": block.text})
                    elif isinstance(block, ToolUseBlock):
                        record["assistant"].append({"tool_use": block.name, "input": block.input})
            elif isinstance(message, UserMessage) and not isinstance(message.content, str):
                for block in message.content:
                    if isinstance(block, ToolResultBlock):
                        record["tool_results"].append(
                            {"is_error": bool(block.is_error), "content": _brief(block.content)}
                        )
            elif isinstance(message, ResultMessage):
                record["session_id"] = message.session_id
                record["result"] = {
                    "subtype": message.subtype,
                    "is_error": message.is_error,
                    "num_turns": message.num_turns,
                    "stop_reason": message.stop_reason,
                }
        after = wl.read_surface(self.worktree)
        record["hook_calls"] = list(self.hook_calls)
        record["edit"] = {"surface_before": before, "surface_after": after}
        record["driver_pid"] = os.getpid()
        record["cli_children"] = child_pids(os.getpid())
        return record


def _brief(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    text = str(content)
    return text if len(text) < 400 else text[:400] + "...[truncated]"


def cli_env(args: argparse.Namespace, gateway: str | None = None) -> dict[str, str]:
    return {
        "ANTHROPIC_BASE_URL": gateway or args.gateway,
        "ANTHROPIC_API_KEY": "stub-key-not-a-secret",
        "CLAUDE_CONFIG_DIR": str(args.config_dir),
        "HOME": str(args.home),
        "HTTP_PROXY": args.proxy,
        "HTTPS_PROXY": args.proxy,
        "NO_PROXY": "127.0.0.1,localhost",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
    }


class LongConversation:
    """Design (a): one `ClaudeSDKClient` for the whole experiment."""

    def __init__(self, session: Session, ledger: Ledger) -> None:
        self.session = session
        self.ledger = ledger
        self.client: ClaudeSDKClient | None = None
        self.conversations = 0

    async def turn(self, kind: str, label: str, worktree: Path) -> dict[str, Any]:
        new = self.client is None
        if self.client is None:
            self.client = ClaudeSDKClient(options=self.session.options())
            await self.client.connect()
            self.conversations += 1
        record = await self.session.run_turn(
            self.client, label, delta_prompt(kind, self.ledger)
        )
        record["conversation"] = self.conversations
        record["new_conversation"] = new
        return record

    async def close(self) -> None:
        if self.client is not None:
            await self.client.disconnect()


class SeededConversations:
    """Design (b): a fresh `ClaudeSDKClient` per turn, seeded from the ledger."""

    def __init__(self, session: Session, ledger: Ledger, selection: str) -> None:
        self.session = session
        self.ledger = ledger
        self.selection = selection
        self.conversations = 0

    async def turn(self, kind: str, label: str, worktree: Path) -> dict[str, Any]:
        tree_diff = wl.git(worktree, "diff", "--", wl.SURFACE)
        prompt = seed_prompt(kind, self.ledger, self.selection, tree_diff)
        self.conversations += 1
        async with ClaudeSDKClient(options=self.session.options()) as client:
            record = await self.session.run_turn(client, label, prompt)
        record["conversation"] = self.conversations
        record["new_conversation"] = True
        return record

    async def close(self) -> None:
        return None


def revert(worktree: Path, ledger: Ledger) -> None:
    (worktree / wl.SURFACE).write_text(ledger.evaluated_tree)


async def run_experiment(
    design: Any, session: Session, ledger: Ledger, worktree: Path, repo: Path, events: Events,
    platform: wl.FakePlatform, crash_at_first_check_pass: bool,
) -> None:
    kind = "PLAN"
    checks = 0
    repairs = 0
    turn_no = 0
    while True:
        turn_no += 1
        label = f"{session.args.scenario}:T{turn_no}:{kind}"
        record = await design.turn(kind, label, worktree)
        denials = sum(1 for h in record["hook_calls"] if h.get("allowed") is False)
        if session.args.count_hook_denials and denials:
            checks += denials
            record["hook_denials_counted_as_check_rejections"] = denials
            if checks > session.args.check_cap:
                record["kind"] = kind
                record["turn"] = turn_no
                events.emit("turn", **record)
                events.emit("abandoned", reason="proposer_check_burnout (hook denials counted)")
                return
        result = wl.check(worktree)
        record["kind"] = kind
        record["turn"] = turn_no
        record["check"] = {"passed": result.passed, "objection": result.objection}
        record["git_after_turn"] = wl.git_state(worktree)
        if not result.passed:
            ledger.objection = result.objection
            ledger.rejected_diff = wl.git(worktree, "diff", "--", wl.SURFACE)
            ledger.rejections.append(
                {"objection": result.objection or "", "diff": ledger.rejected_diff}
            )
            revert(worktree, ledger)
            record["optimus_action"] = "restored the evaluated tree"
            record["git_after_action"] = wl.git_state(worktree)
            events.emit("turn", **record)
            checks += 1
            if checks > session.args.check_cap:
                events.emit("abandoned", reason="proposer_check_burnout")
                return
            kind = "REJECTED"
            continue
        ledger.objection = None
        if crash_at_first_check_pass:
            events.emit("turn", **record)
            events.emit("checkpoint", name="first_check_pass", session_id=record["session_id"])
            Path(session.args.work / "checkpoint").write_text(record["session_id"] or "")
            time.sleep(600)
            return
        evidence = platform.run(worktree)
        evaluation = wl.evaluate(evidence)
        ledger.evaluated_tree = wl.read_surface(worktree)
        ledger.run_id = evidence.run_id
        ledger.report = evaluation.report
        ledger.evaluations.append({"run": evidence.run_id, "score": evaluation.score})
        record["platform"] = {"log": evidence.log}
        record["evaluation"] = {
            "score": evaluation.score,
            "report": evaluation.report,
            "direction": evaluation.direction,
        }
        record["git_after_action"] = wl.git_state(worktree)
        events.emit("turn", **record)
        if evaluation.direction is None:
            break
        repairs += 1
        if repairs > REPAIR_CAP:
            events.emit("abandoned", reason="repair_burnout")
            return
        ledger.direction = evaluation.direction
        kind = "EVAL"
    turn_no += 1
    lesson_label = f"{session.args.scenario}:T{turn_no}:LESSON"
    record = await design.turn("LESSON", lesson_label, worktree)
    lesson = " ".join(b["text"] for b in record["assistant"] if "text" in b)
    sha = wl.commit_experiment(
        worktree,
        hypothesis=ledger.hypothesis,
        lesson=lesson,
        score=ledger.evaluations[-1]["score"],
    )
    record["kind"] = "LESSON"
    record["turn"] = turn_no
    record["optimus_action"] = f"committed {sha}"
    record["git_after_turn"] = wl.git_state(worktree)
    events.emit("turn", **record)


def final_git(repo: Path) -> dict[str, Any]:
    return {
        "log": wl.git(repo, "log", "--format=%h %s", wl.BRANCH).splitlines(),
        "head_message": wl.git(repo, "log", "-1", "--format=%B", wl.BRANCH),
        "diff_baseline_to_head": wl.git(repo, "diff", "main", wl.BRANCH),
        "status_primary_checkout": wl.git(repo, "status", "--porcelain").splitlines(),
    }


def transcripts(config_dir: Path) -> list[dict[str, Any]]:
    found = []
    for path in sorted(config_dir.glob("projects/*/*.jsonl"), key=lambda p: (p.stat().st_size, p.name)):
        text = path.read_text()
        found.append(
            {
                "file": f"{path.parent.name}/{path.name}",
                "bytes": len(text),
                "contains_rejected_edit_steps_200": "steps: 200" in text,
            }
        )
    return found


async def scenario_run(args: argparse.Namespace, events: Events) -> None:
    repo = args.work / "repo"
    wl.create_repo(repo)
    worktree = wl.add_worktree(repo, "exp-001").resolve()
    ledger = Ledger(
        path=str(worktree / wl.SURFACE), evaluated_tree=wl.read_surface(worktree)
    )
    session = Session(args, events, worktree)
    design_name = args.scenario.split("-", 1)[1].removesuffix("-hook")
    crash = args.scenario.startswith("crash-")
    if design_name == "a":
        design: Any = LongConversation(session, ledger)
    else:
        design = SeededConversations(session, ledger, design_name.split("-", 1)[1])
    events.emit(
        "start",
        scenario=args.scenario,
        driver_pid=os.getpid(),
        orchestrator_pid=os.getppid(),
        worktree=str(worktree),
    )
    platform = wl.FakePlatform()
    await run_experiment(design, session, ledger, worktree, repo, events, platform, crash)
    await design.close()
    events.emit("cli_stderr", lines=session.cli_stderr[-20:])
    wl.git(repo, "worktree", "remove", "--force", str(worktree))
    events.emit(
        "final",
        git=final_git(repo),
        conversations=design.conversations,
        transcripts=transcripts(args.config_dir),
    )


async def scenario_restart(args: argparse.Namespace, events: Events) -> None:
    repo = args.work / "repo"
    session_id = args.session_id
    probe = "[OPT:PROBE] Report what you can see of this experiment."
    if args.scenario == "resume-fresh-checkout":
        clone = args.work / "fresh-checkout"
        wl.git(args.work, "clone", "-q", str(repo), str(clone))
        wl.git(clone, "checkout", "-q", wl.BRANCH)
        worktree = clone.resolve()
        options_kwargs: dict[str, Any] = {"resume": session_id}
    elif args.scenario in ("resume-same-cwd", "continue-same-cwd"):
        worktree = (repo / ".clo-worktrees" / "exp-001").resolve()
        options_kwargs = (
            {"resume": session_id}
            if args.scenario == "resume-same-cwd"
            else {"continue_conversation": True}
        )
    elif args.scenario == "continue-new-cwd":
        wl.discard_worktrees(repo)
        worktree = wl.add_worktree(repo, "exp-001-restart").resolve()
        options_kwargs = {"continue_conversation": True}
    else:
        wl.discard_worktrees(repo)
        worktree = wl.add_worktree(repo, "exp-001-fresh").resolve()
        options_kwargs = {}
    session = Session(args, events, worktree)
    events.emit(
        "start",
        scenario=args.scenario,
        driver_pid=os.getpid(),
        worktree=str(worktree),
        git_at_restart=wl.git_state(worktree),
    )
    ledger = Ledger(path=str(worktree / wl.SURFACE), evaluated_tree=wl.read_surface(worktree))
    prompt = (
        f"[OPT:PROBE] {plan_body(ledger)} Report what you can see of this experiment."
        if args.scenario == "fresh-experiment"
        else probe + f" The surface file is {ledger.path}."
    )
    try:
        async with ClaudeSDKClient(options=session.options(**options_kwargs)) as client:
            record = await session.run_turn(client, f"{args.scenario}:T1:PROBE", prompt)
        record["kind"] = "PROBE"
        record["outcome"] = "turn completed"
        events.emit("turn", **record)
    except Exception as error:  # the real CLI's failure is the evidence
        events.emit(
            "restart_error",
            error_type=type(error).__name__,
            error=str(error)[:500],
            cli_stderr=session.cli_stderr[-10:],
            cli_direct_stderr=direct_cli_diagnosis(args, worktree, session_id),
        )


async def scenario_probes(args: argparse.Namespace, events: Events) -> None:
    """Two small mechanics probes that bear on design (a) and on per-conversation cost."""
    repo = args.work / "repo"
    wl.create_repo(repo)
    worktree = wl.add_worktree(repo, "exp-001").resolve()
    session = Session(args, events, worktree)
    surface = worktree / wl.SURFACE
    events.emit("start", scenario=args.scenario, worktree=str(worktree))
    ledger = Ledger(path=str(surface), evaluated_tree=wl.read_surface(worktree))
    async with ClaudeSDKClient(options=session.options()) as client:
        first = await session.run_turn(
            client, "probes:stale:T1:READONLY", f"[OPT:READONLY] Read {ledger.path} and stop."
        )
        first["kind"] = "READONLY"
        first["note"] = "model reads the file"
        events.emit("turn", **first)
        surface.write_text(surface.read_text())
        second = await session.run_turn(
            client,
            "probes:stale:T2:EDITNOW",
            f"[OPT:EDITNOW] Optimus rewrote {ledger.path} between turns with identical content. "
            f"Raise steps in {ledger.path}.",
        )
        second["kind"] = "EDITNOW"
        second["note"] = "same bytes, new mtime: does the Edit tool accept the earlier Read?"
        events.emit("turn", **second)
        surface.write_text(surface.read_text().replace("denoise: 1.0", "denoise: 0.9"))
        fourth = await session.run_turn(
            client,
            "probes:stale:T3:EDITNOW",
            f"[OPT:EDITNOW] Optimus changed another line of {ledger.path} between turns. "
            f"The platform step ceiling of {wl.STEP_CEILING} applies. Fix steps in {ledger.path}.",
        )
        fourth["kind"] = "EDITNOW"
        fourth["note"] = "different bytes, new mtime: does the Edit tool accept the earlier Read?"
        events.emit("turn", **fourth)
    default_options = ClaudeAgentOptions(
        cwd=worktree,
        env=cli_env(args),
        setting_sources=[],
        permission_mode="acceptEdits",
        system_prompt={"type": "preset", "preset": "claude_code"},
    )
    async with ClaudeSDKClient(options=default_options) as client:
        third = await session.run_turn(client, "probes:overhead:T1:NONE", "hello")
        third["kind"] = "NONE"
        third["note"] = "default tool set and default system prompt, for fixed per-conversation cost"
        events.emit("turn", **third)
    steps = (
        ("frontier", "probes:two-endpoints:T1:PROBE-frontier"),
        ("local", "probes:two-endpoints:T2:PROBE-local"),
        ("frontier", "probes:two-endpoints:T3:PROBE-frontier"),
    )
    endpoint_url = {"frontier": args.gateway, "local": args.gateway_local}
    async with ClaudeSDKClient(options=session.options()) as frontier:
        async with ClaudeSDKClient(options=session.options(gateway=args.gateway_local)) as local:
            clients = {"frontier": frontier, "local": local}
            for name, label in steps:
                turn = await session.run_turn(
                    clients[name],
                    label,
                    f"[OPT:PROBE] {label.rsplit(':', 1)[1]} turn.",
                    endpoint_url[name],
                )
                turn["kind"] = "PROBE"
                turn["note"] = "two clients open at once, one per endpoint"
                events.emit("turn", **turn)
    first = ClaudeSDKClient(options=session.options())
    second = ClaudeSDKClient(options=session.options(gateway=args.gateway_local))
    await first.connect()
    await second.connect()
    outcome = "no error"
    try:
        await first.disconnect()
    except Exception as error:  # the SDK's own failure is the evidence
        outcome = f"{type(error).__name__}: {error}"
    events.emit(
        "disconnect_order_probe", order="first connected, first disconnected", outcome=outcome
    )
    os._exit(0)


def direct_cli_diagnosis(args: argparse.Namespace, worktree: Path, session_id: str | None) -> str:
    """The SDK reports only an opaque ProcessError; the CLI's own message needs the CLI run."""
    import claude_agent_sdk

    binary = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    done = subprocess.run(
        [str(binary), "-p", "probe", "--resume", session_id or ""],
        cwd=worktree,
        env={"PATH": os.environ["PATH"], **cli_env(args)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    return done.stderr.strip()[:300]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--gateway-local")
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--session-id")
    parser.add_argument("--check-cap", type=int, default=CHECK_CAP)
    parser.add_argument("--count-hook-denials", action="store_true")
    args = parser.parse_args()
    for var in ("CLAUDECODE",):
        os.environ.pop(var, None)
    events = Events(args.events)
    if args.scenario == "probes":
        asyncio.run(scenario_probes(args, events))
    elif args.scenario.startswith(("run-", "crash-")):
        asyncio.run(scenario_run(args, events))
    else:
        asyncio.run(scenario_restart(args, events))


if __name__ == "__main__":
    sys.exit(main())
