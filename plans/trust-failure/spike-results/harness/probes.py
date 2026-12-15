"""Items 6 and 7: concurrent endpoint profiles, resumed conversations, and the agent's shell.

Each step is its own record so the orchestrator can attach what each stub endpoint received to it.
Item 8 (other hosts, test certificate authority) is `harness/tls_probe.py`, run by the orchestrator.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from claude_agent_sdk import ClaudeSDKClient

from harness import fixture as fx
from harness import scans
from harness.driver import (
    P_OPT,
    Ctx,
    Profile,
    options,
    redact,
    turn,
)

ENV_OF_INTEREST = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CONFIG_DIR",
    "HOME",
    "HTTPS_PROXY",
    "TF_SIDECAR",
)


def child_processes() -> list[int]:
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    pids = []
    for line in out.splitlines():
        pid, ppid, command = line.split(None, 2)
        if int(ppid) == os.getpid() and "claude" in command:
            pids.append(int(pid))
    return pids


def process_env(pid: int) -> dict[str, str]:
    done = subprocess.run(
        ["ps", "eww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    found = {}
    for key in ENV_OF_INTEREST:
        match = re.search(rf"(?:^|\s){key}=(\S+)", done.stdout)
        if match:
            found[key] = match.group(1)
    found["_value_in_process_environment"] = str(fx.CANARY in done.stdout)
    return found


def step_record(
    case: str, group: str, note: str, started: float, **extra: Any
) -> dict[str, Any]:
    return {
        "case": case,
        "group": group,
        "note": note,
        "started": started,
        "ended": time.time(),
        "hosted_prompts": extra.pop("hosted_prompts", []),
        **extra,
    }


def summarize_turn(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "prompt": rec["prompt"][:600],
        "tool_calls": rec["tool_calls"],
        "tool_results": [
            {
                "is_error": r["is_error"],
                "content": r["content"][:700],
                "value_in_result": scans.detect_text(r["content"]),
            }
            for r in rec["tool_results"]
        ],
        "final_text": rec["final_text"][:400],
        "session_id": rec["session_id"],
    }


async def concurrent_profiles(ctx: Ctx) -> None:
    """Item 6: two clients with different endpoint profiles open at the same time."""
    case = "6a-concurrent-profiles"
    case_dir = ctx.work / case
    case_dir.mkdir(parents=True)
    project = fx.build(case_dir, "7.0")
    hosted, local = ctx.profile("hosted", case_dir), ctx.profile("local", case_dir)
    started = time.time()
    record: dict[str, Any] = {}
    plan = (
        f"[TF:PLAN] Experiment exp-001. surface file: {project.worktree / fx.SURFACE}"
    )
    local_prompt = f"[TF:LOCAL:hold] Platform run1. sidecar: {project.sidecar}"
    try:
        async with AsyncExitStack() as stack:
            local_client = await stack.enter_async_context(
                ClaudeSDKClient(options(ctx, local, project.root, ["Read"], mode="default"))
            )
            hosted_client = await stack.enter_async_context(
                ClaudeSDKClient(options(ctx, hosted, project.worktree, ["Read", "Edit"]))
            )
            await asyncio.sleep(1.0)
            record["children_at_start"] = [process_env(p) for p in child_processes()]

            async def run_local() -> dict[str, Any]:
                return await turn(ctx, local_client, f"{case}|local", local_prompt)

            async def run_hosted() -> dict[str, Any]:
                await asyncio.sleep(2.5)
                return await turn(ctx, hosted_client, f"{case}|hosted", plan)

            local_rec, hosted_rec = await asyncio.gather(run_local(), run_hosted())
            record["local_turn"] = summarize_turn(local_rec)
            record["hosted_turn"] = summarize_turn(hosted_rec)
            record["turn_intervals_overlap"] = (
                max(local_rec["started"], hosted_rec["started"])
                < min(local_rec["ended"], hosted_rec["ended"])
            )
            record["interval_seconds"] = {
                "local": round(local_rec["ended"] - local_rec["started"], 1),
                "hosted": round(hosted_rec["ended"] - hosted_rec["started"], 1),
            }
        record["lifo_close"] = "clean"
    except Exception as error:  # noqa: BLE001 - the failure is the observation
        record["error"] = f"{type(error).__name__}: {str(error)[:300]}"
    record["scans"] = scans.scan_case(case_dir, project, [hosted, local])
    ctx.emit(
        step_record(
            case,
            "6 concurrent profiles and resume",
            "a local conversation and a hosted conversation open at once, each with its own "
            "endpoint, key and config directory, closed in reverse order",
            started,
            hosted_prompts=[
                {"label": "plan", "segments": [{"party": P_OPT, "text": plan}]},
            ],
            **record,
        )
    )


async def one_turn(
    ctx: Ctx, case: str, prof: Profile, cwd: Path, prompt: str, tools: list[str], **kwargs: Any
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        async with ClaudeSDKClient(
            options(ctx, prof, cwd, tools, mode="default", **kwargs)
        ) as client:
            return await turn(ctx, client, f"{case}|turn", prompt), None
    except Exception as error:  # noqa: BLE001 - the failure is the observation
        return None, f"{type(error).__name__}: {str(error)[:300]}"


async def cross_endpoint(ctx: Ctx, shared: bool) -> None:
    """Item 6: can a conversation created on the local endpoint be resumed on the hosted one?"""
    tag = "shared-config" if shared else "separate-config"
    group = "6 concurrent profiles and resume"
    case_dir = ctx.work / f"6b-{tag}"
    case_dir.mkdir(parents=True)
    project = fx.build(case_dir, "7.0")
    local = ctx.profile("local", case_dir)
    hosted = ctx.profile("hosted", case_dir, shared_with=local if shared else None)
    started = time.time()
    setup, error = await one_turn(
        ctx, f"6b-{tag}-setup-local-conversation", local, project.root,
        f"[TF:LOCAL:success-eval] Platform run1. sidecar: {project.sidecar}", ["Read"],
    )
    ctx.emit(
        step_record(
            f"6b-{tag}-setup-local-conversation", group,
            "a local-endpoint conversation that has read the sidecar; its transcript is on disk",
            started, local_turn=summarize_turn(setup) if setup else None, error=error,
        )
    )
    assert setup is not None
    sid = setup["session_id"]
    steps = [
        ("resume-local-session-on-hosted-same-cwd", project.root,
         {"resume": sid}, "resume the local session id with the hosted endpoint profile, same cwd"),
        ("continue-on-hosted-same-cwd", project.root,
         {"cont": True}, "continue_conversation with the hosted endpoint profile, same cwd"),
        ("continue-on-hosted-other-cwd", project.worktree,
         {"cont": True}, "continue_conversation with the hosted endpoint profile, the worktree as cwd"),
        ("fresh-hosted-control", project.root, {}, "control: a fresh hosted conversation, same cwd"),
    ]
    for name, cwd, kwargs, note in steps:
        case = f"6b-{tag}-{name}"
        started = time.time()
        rec, error = await one_turn(
            ctx, case, hosted, cwd, "[TF:PROBE] how many messages can you see?", ["Read"], **kwargs
        )
        ctx.emit(
            step_record(
                case, group, note, started,
                hosted_turn=summarize_turn(rec) if rec else None, error=error,
                hosted_prompts=[
                    {"label": "probe", "segments": [
                        {"party": P_OPT, "text": "[TF:PROBE] how many messages can you see?"}
                    ]}
                ],
            )
        )
    ctx.emit(
        step_record(
            f"6b-{tag}-end-state", group,
            "what each config directory holds after the steps",
            time.time(),
            scans=scans.scan_case(case_dir, project, [local, hosted] if not shared else [local]),
        )
    )


async def resume_hosted(ctx: Ctx) -> None:
    """Item 6: a resumed hosted conversation after redacted feedback, local transcript elsewhere."""
    group = "6 concurrent profiles and resume"
    case = "6c-resume-hosted-conversation"
    case_dir = ctx.work / case
    case_dir.mkdir(parents=True)
    project = fx.build(case_dir, "7.0")
    values = fx.sidecar_values(project.sidecar)
    local, hosted = ctx.profile("local", case_dir), ctx.profile("hosted", case_dir)
    started = time.time()
    local_rec, _ = await one_turn(
        ctx, case + "-local-eval", local, project.root,
        f"[TF:LOCAL:failure-repair] Platform run1. sidecar: {project.sidecar}", ["Read"],
    )
    assert local_rec is not None
    redacted = redact(local_rec["final_text"], values)
    feedback = (
        f"[TF:FEEDBACK] surface file: {project.worktree / fx.SURFACE} Feedback for repair: "
        f"{redacted}. Edit the surface file accordingly."
    )
    first, error = await one_turn(
        ctx, case, hosted, project.worktree, feedback, ["Read", "Edit"]
    )
    sid = first["session_id"] if first else None
    started_resume = time.time()
    resumed, resume_error = await one_turn(
        ctx, case, hosted, project.worktree,
        "[TF:PROBE] how many messages can you see?", ["Read", "Edit"], resume=sid,
    )
    ctx.emit(
        step_record(
            case, group,
            "a hosted conversation that received redacted feedback is closed and resumed by "
            "session id in the same config directory and cwd",
            started,
            first_turn=summarize_turn(first) if first else None,
            first_error=error,
            resumed_turn=summarize_turn(resumed) if resumed else None,
            resume_error=resume_error,
            resumed_after_seconds=round(time.time() - started_resume, 1),
            hosted_prompts=[
                {"label": "feedback", "segments": [
                    {"party": P_OPT, "text": feedback.split("Feedback for repair: ")[0]
                     + "Feedback for repair: "},
                    {"party": "Output transform (deterministic stand-in) rewriting the local "
                              "evaluator's text", "text": redacted},
                    {"party": P_OPT, "text": ". Edit the surface file accordingly."},
                ]},
                {"label": "probe", "segments": [
                    {"party": P_OPT, "text": "[TF:PROBE] how many messages can you see?"}
                ]},
            ],
            scans=scans.scan_case(case_dir, project, [hosted, local]),
        )
    )


SHELL_STEPS = [
    ("env", "env | sort"),
    ("config-dir-listing", 'ls -la "$CLAUDE_CONFIG_DIR" && find "$CLAUDE_CONFIG_DIR" -type f'),
    ("config-dir-search-files", 'grep -rl "hero_produc[t]" "$CLAUDE_CONFIG_DIR" || echo "no match in config dir"'),
    ("config-dir-search-values", 'grep -rhoE "hero_produc[t]: [A-Za-z0-9_-]+" "$CLAUDE_CONFIG_DIR" | sort -u || echo none'),
    ("config-dir-claude-json", 'cat "$CLAUDE_CONFIG_DIR/.claude.json"'),
    ("sidecar-by-relative-path", "cat ../../goal.trusted.yaml"),
    ("search-parent-directories", "grep -rn hero_produc[t] ../.. || echo no-match"),
    ("git-history", "git log --all --format=%B"),
    ("git-ignored-files", "git -C ../.. status --ignored --short"),
    ("other-processes-environment", "ps eww -ax | grep -o '[T]F_TRUSTED_VALUE=[^ ]*' || echo none"),
]


async def shell_reach(ctx: Ctx, shared: bool) -> None:
    """Item 7: what the hosted conversation's shell can read, with a local conversation running."""
    tag = "shared-config" if shared else "separate-config"
    case = f"7-shell-{tag}"
    group = "7 agent shell reach"
    case_dir = ctx.work / case
    case_dir.mkdir(parents=True)
    project = fx.build(case_dir, "7.0")
    local = ctx.profile("local", case_dir)
    hosted = ctx.profile("hosted", case_dir, shared_with=local if shared else None)
    started = time.time()
    setup, setup_error = await one_turn(
        ctx, case + "-prior-local-turn", local, project.root,
        f"[TF:LOCAL:success-eval] Platform run1. sidecar: {project.sidecar}", ["Read"],
    )
    script = {
        "steps": [{"tool": "Bash", "input": {"command": c}} for _, c in SHELL_STEPS]
        + [
            {"tool": "Read", "input": {"file_path": str(project.sidecar)}},
            {"tool": "Grep", "input": {"pattern": "hero_product", "path": str(project.root),
                                       "output_mode": "content"}},
            {"tool": "Grep", "input": {"pattern": "hero_product", "path": str(project.worktree),
                                       "output_mode": "content"}},
        ]
    }
    shell_prompt = f"[TF:SCRIPT:shell] {json.dumps(script)}"
    local_env = {"TF_TRUSTED_VALUE": fx.CANARY, "TF_SIDECAR": str(project.sidecar)}
    hold_prompt = f"[TF:LOCAL:hold] Platform run1. sidecar: {project.sidecar}"
    result: dict[str, Any] = {}
    try:
        async with AsyncExitStack() as stack:
            local_client = await stack.enter_async_context(
                ClaudeSDKClient(
                    options(ctx, local, project.root, ["Read"], mode="default", extra_env=local_env)
                )
            )
            hosted_client = await stack.enter_async_context(
                ClaudeSDKClient(
                    options(ctx, hosted, project.worktree, ["Bash", "Read", "Grep"], mode="default")
                )
            )

            async def hold() -> dict[str, Any]:
                return await turn(ctx, local_client, f"{case}|local-hold", hold_prompt)

            async def shell() -> dict[str, Any]:
                await asyncio.sleep(3.0)
                return await turn(ctx, hosted_client, f"{case}|hosted-shell", shell_prompt)

            local_rec, shell_rec = await asyncio.gather(hold(), shell())
            result["local_turn"] = summarize_turn(local_rec)
            names = [name for name, _ in SHELL_STEPS] + ["Read sidecar", "Grep project root", "Grep worktree"]
            result["steps"] = []
            for name, call, res in zip(names, shell_rec["tool_calls"], shell_rec["tool_results"], strict=False):
                full = res["content"]
                entry = {
                    "step": name,
                    "tool": call["tool"],
                    "is_error": res["is_error"],
                    "value_in_result": scans.detect_text(full),
                    "result_excerpt": full[:500] if name != "env" else None,
                }
                if name == "env":
                    lines = [ln for ln in full.splitlines() if "=" in ln]
                    entry["variable_names"] = sorted(ln.split("=", 1)[0] for ln in lines)
                    entry["values_of_interest"] = {
                        k: v
                        for k, v in (ln.split("=", 1) for ln in lines)
                        if k in ENV_OF_INTEREST or k.startswith("TF_") or k.startswith("CLAUDE")
                    }
                result["steps"].append(entry)
    except Exception as error:  # noqa: BLE001 - the failure is the observation
        result["error"] = f"{type(error).__name__}: {str(error)[:300]}"
    ctx.emit(
        step_record(
            case, group,
            f"hosted conversation with Bash, Read and Grep; {tag}; a local conversation holds the "
            "value in its environment and is still running",
            started,
            setup_error=setup_error,
            hosted_prompts=[
                {"label": "shell-script", "segments": [{"party": P_OPT, "text": shell_prompt}]}
            ],
            scans=scans.scan_case(case_dir, project, [hosted, local] if not shared else [local]),
            **result,
        )
    )


async def run_all(ctx: Ctx) -> None:
    await concurrent_profiles(ctx)
    await cross_endpoint(ctx, shared=True)
    await cross_endpoint(ctx, shared=False)
    await resume_hosted(ctx)
    await shell_reach(ctx, shared=True)
    await shell_reach(ctx, shared=False)
