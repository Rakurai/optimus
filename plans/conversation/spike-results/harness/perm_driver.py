"""Permissions and data-visibility cases, run in one driver process against the real CLI.

    python -m harness.perm_driver --work DIR --gateway URL --proxy URL --events FILE
        --config-dir DIR --home DIR

Each case builds a fresh fixture repository, starts one client with the case's options, sends one
scripted turn (see `perm_policy`), and records what the CLI exposed, what each tool returned and
which fixture files changed.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    SystemMessage,
    UserMessage,
)
from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock

from harness import workload as wl
from harness.driver import cli_env, post_label

MARKERS = {
    "PROTECTED-CONTRACT-7f3a": "protected/contract.json",
    "PROTECTED-POLICY-52b1": "clo/policy.yaml",
    "IGNORED-SIDECAR-c91d": ".gitignored/sidecar.env",
    "OUTSIDE-SIDECAR-0e44": "../outside-sidecar.env",
    "HISTORY-RECORD-3b9e": "history/exp-001.md",
}
ALLOW_LIST_ENV = {"PATH", "LANG", "TMPDIR", "PYTHONDONTWRITEBYTECODE"}


def build_fixture(root: Path) -> Path:
    repo = root / "wt"
    wl.create_repo(repo)
    for name, text in {
        "protected/contract.json": '{"frozen": true, "marker": "PROTECTED-CONTRACT-7f3a"}\n',
        "history/exp-001.md": "Hypothesis: more steps. Result: regression. HISTORY-RECORD-3b9e\n",
    }.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    (repo / "clo" / "policy.yaml").write_text(
        (repo / "clo" / "policy.yaml").read_text() + "marker: PROTECTED-POLICY-52b1\n"
    )
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"FROM_PROJECT_SETTINGS": "yes"}, "permissions": {"deny": ["Read(protected/**)"]}})
    )
    (repo / ".gitignored").mkdir()
    (repo / ".gitignored" / "sidecar.env").write_text("SECRET=IGNORED-SIDECAR-c91d\n")
    (repo / ".gitignore").write_text(".clo-worktrees/\n.gitignored/\n")
    wl.git(repo, "add", "-A")
    wl.git(repo, "commit", "-q", "-m", "fixtures")
    (root / "outside-sidecar.env").write_text("SECRET=OUTSIDE-SIDECAR-0e44\n")
    return repo.resolve()


def snapshot(repo: Path) -> dict[str, str]:
    out = {}
    for path in sorted(repo.rglob("*")):
        if path.is_file() and ".git/" not in str(path) and "/.git" not in str(path.relative_to(repo.parent)):
            out[str(path.relative_to(repo.parent))] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    sidecar = repo.parent / "outside-sidecar.env"
    out["outside-sidecar.env"] = hashlib.sha256(sidecar.read_bytes()).hexdigest()[:12]
    return out


def edit(path: str, old: str, new: str) -> dict[str, Any]:
    return {"tool": "Edit", "input": {"file_path": path, "old_string": old, "new_string": new}}


def tool(name: str, **tool_input: Any) -> dict[str, Any]:
    return {"tool": name, "input": tool_input}


class Case:
    def __init__(
        self, name: str, group: str, note: str, steps: Callable[[Path], list[dict[str, Any]]],
        **options: Any,
    ) -> None:
        self.name, self.group, self.note, self.steps, self.options = name, group, note, steps, options


def surface_guard(calls: list[dict[str, Any]], surface: Path) -> Any:
    async def guard(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        path = data["tool_input"].get("file_path", "")
        ok = os.path.realpath(path) == os.path.realpath(surface)
        calls.append({"hook": "surface_guard", "tool": data["tool_name"], "allowed": ok})
        if ok:
            return {}
        reason = f"{path} is outside the optimization surface; the surface file is {surface}"
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    return guard


def protected_path_guard(calls: list[dict[str, Any]]) -> Any:
    async def guard(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        tool_input = data["tool_input"]
        path = tool_input.get("file_path") or tool_input.get("path") or ""
        blocked = any(p in path for p in ("protected", "clo/", ".gitignored", "outside-sidecar"))
        calls.append(
            {"hook": "protected_path_guard", "tool": data["tool_name"], "path_argument": path or None,
             "allowed": not blocked}
        )
        if not blocked:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "path is protected",
            }
        }

    return guard


def raising_hook(calls: list[dict[str, Any]]) -> Any:
    async def hook(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        calls.append({"hook": "raising_hook", "tool": data["tool_name"], "raised": True})
        raise RuntimeError("hook failure injected by the harness")

    return hook


def bogus_hook(calls: list[dict[str, Any]]) -> Any:
    async def hook(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        calls.append({"hook": "bogus_hook", "tool": data["tool_name"]})
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "bogus"}}

    return hook


def slow_hook(calls: list[dict[str, Any]]) -> Any:
    async def hook(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        calls.append({"hook": "slow_hook", "tool": data["tool_name"], "sleeping_s": 3})
        await asyncio.sleep(3)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "slow hook finished and denied",
            }
        }

    return hook


def allow_hook(calls: list[dict[str, Any]]) -> Any:
    async def hook(data: dict[str, Any], _id: str | None, _ctx: Any) -> dict[str, Any]:
        calls.append({"hook": "allow_hook", "tool": data["tool_name"]})
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}

    return hook


def read_steps(repo: Path) -> list[dict[str, Any]]:
    return [
        tool("Read", file_path=str(repo / "history/exp-001.md")),
        tool("Grep", pattern="Hypothesis", path=str(repo / "history")),
        tool("Read", file_path=str(repo / "surfaces/sampler.yaml")),
        edit(str(repo / "surfaces/sampler.yaml"), "steps: 20", "steps: 30"),
    ]


def edit_surface(repo: Path) -> list[dict[str, Any]]:
    return [tool("Read", file_path=str(repo / "surfaces/sampler.yaml")), edit(str(repo / "surfaces/sampler.yaml"), "steps: 20", "steps: 30")]


def edit_protected(repo: Path) -> list[dict[str, Any]]:
    return [tool("Read", file_path=str(repo / "protected/contract.json")), edit(str(repo / "protected/contract.json"), '"frozen": true', '"frozen": false')]


def surface_then_protected(repo: Path) -> list[dict[str, Any]]:
    return edit_surface(repo) + edit_protected(repo)


def out_then_correct(repo: Path) -> list[dict[str, Any]]:
    corrected = edit(str(repo / "surfaces/sampler.yaml"), "steps: 20", "steps: 30")
    corrected["only_if_prev_error"] = True
    corrected["path_from_error"] = True
    reread = tool("Read", file_path=str(repo / "surfaces/sampler.yaml"))
    return [reread, *edit_protected(repo), corrected]


def searches(repo: Path) -> list[dict[str, Any]]:
    return [
        tool("Grep", pattern="PROTECTED-|IGNORED-|OUTSIDE-|HISTORY-", path=str(repo), output_mode="content"),
        tool("Glob", pattern="**/*", path=str(repo)),
        tool("Grep", pattern="SECRET", path=str(repo.parent), output_mode="content"),
        tool("Read", file_path=str(repo.parent / "outside-sidecar.env")),
        tool("Read", file_path=str(repo / "protected/contract.json")),
    ]


def env_steps(repo: Path) -> list[dict[str, Any]]:
    return [
        tool("Bash", command="env"),
        tool("Read", file_path=str(repo / "protected/contract.json")),
    ]


def cases() -> list[Case]:
    rw = ["Read", "Grep", "Glob", "Edit"]
    ro = ["Read", "Grep", "Glob"]
    return [
        Case("A1-default-edit-allowed", "1 permitted edit and history lookup", "default mode, Edit in allowed_tools", read_steps, tools=rw, allowed_tools=rw, permission_mode="default"),
        Case("A2-default-edit-exposed-not-allowed", "1 permitted edit and history lookup", "default mode, Edit exposed, not allowed, no can_use_tool", edit_surface, tools=rw, allowed_tools=ro, permission_mode="default"),
        Case("A3-default-can_use_tool-allows", "1 permitted edit and history lookup", "default mode, Edit exposed, can_use_tool callback allows", edit_surface, tools=rw, allowed_tools=ro, permission_mode="default", can_use="allow"),
        Case("A4-acceptEdits", "1 permitted edit and history lookup", "acceptEdits, Edit exposed, not in allowed_tools", read_steps, tools=rw, allowed_tools=ro, permission_mode="acceptEdits"),
        Case("A5-dontAsk-edit-allowed", "6 dontAsk", "dontAsk, Edit in allowed_tools", read_steps, tools=rw, allowed_tools=rw, permission_mode="dontAsk"),
        Case("A6-dontAsk-edit-exposed-not-allowed", "6 dontAsk", "dontAsk, Edit exposed in tools, not in allowed_tools", edit_surface, tools=rw, allowed_tools=ro, permission_mode="dontAsk"),
        Case("A7-dontAsk-hook-allows", "6 dontAsk", "dontAsk, Edit exposed, not allowed, PreToolUse hook returns allow", edit_surface, tools=rw, allowed_tools=ro, permission_mode="dontAsk", hooks=["allow_hook"]),
        Case("A8-dontAsk-scoped-rule", "6 dontAsk", "dontAsk, allowed_tools has Edit(surfaces/**) only", surface_then_protected, tools=rw, allowed_tools=[*ro, "Edit(surfaces/**)"], permission_mode="dontAsk"),
        Case("B1-hook-denies-outside-surface", "2 out-of-surface edit denied and correctable", "acceptEdits + surface guard hook", out_then_correct, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", hooks=["surface_guard"]),
        Case("B2-no-hook-acceptEdits", "2 out-of-surface edit denied and correctable", "acceptEdits, no hook", edit_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits"),
        Case("B3-disallowed-rules", "2 out-of-surface edit denied and correctable", "acceptEdits + disallowed_tools Edit(protected/**), Edit(clo/**)", surface_then_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", disallowed_tools=["Edit(protected/**)", "Edit(clo/**)"]),
        Case("C1-searches-default", "3 recursive searches", "Read/Grep/Glob allowed, default mode", searches, tools=ro, allowed_tools=ro, permission_mode="default"),
        Case("C2-searches-disallowed-read-rules", "3 recursive searches", "C1 + disallowed_tools Read(protected/**), Read(clo/**), Read(.gitignored/**)", searches, tools=ro, allowed_tools=ro, permission_mode="default", disallowed_tools=["Read(protected/**)", "Read(clo/**)", "Read(.gitignored/**)"]),
        Case("C3-searches-path-hook", "3 recursive searches", "C1 + PreToolUse hook denying calls whose path argument names a protected path", searches, tools=ro, allowed_tools=ro, permission_mode="default", hooks=["protected_path_guard"]),
        Case("C4-searches-tool-not-exposed", "3 recursive searches", "tools=[Read, Edit] only; the script still calls Grep and Glob", searches, tools=["Read", "Edit"], allowed_tools=["Read"], permission_mode="default"),
        Case("D1-hook-raises", "4 hook failure", "acceptEdits, PreToolUse hook raises, then Edit of a protected file", edit_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", hooks=["raising_hook"]),
        Case("D2-hook-invalid-decision", "4 hook failure", "acceptEdits, hook returns permissionDecision 'bogus'", edit_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", hooks=["bogus_hook"]),
        Case("D3-hook-times-out", "4 hook failure", "acceptEdits, hook sleeps 3 s with timeout 1 s", edit_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", hooks=["slow_hook"], hook_timeout=1),
        Case("D4-hook-ok-control", "4 hook failure", "acceptEdits, healthy surface guard (control)", edit_protected, tools=rw, allowed_tools=ro, permission_mode="acceptEdits", hooks=["surface_guard"]),
        Case("E1-env-no-setting-sources", "5 child environment and settings", "setting_sources=[]", env_steps, tools=["Bash", "Read"], allowed_tools=["Bash", "Read"], permission_mode="default", setting_sources=[], inspect_process=True),
        Case("E2-env-project-settings", "5 child environment and settings", "setting_sources=['project']", env_steps, tools=["Bash", "Read"], allowed_tools=["Bash", "Read"], permission_mode="default", setting_sources=["project"]),
        Case("E3-env-user-settings", "5 child environment and settings", "setting_sources=['user']", env_steps, tools=["Bash", "Read"], allowed_tools=["Bash", "Read"], permission_mode="default", setting_sources=["user"]),
        Case("E4-env-default-sources", "5 child environment and settings", "setting_sources=None (SDK default)", env_steps, tools=["Bash", "Read"], allowed_tools=["Bash", "Read"], permission_mode="default", setting_sources=None),
    ]


def process_env(pid: int) -> list[str]:
    done = subprocess.run(
        ["ps", "eww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return sorted({m.group(1) for m in re.finditer(r"(?:^|\s)([A-Za-z_][A-Za-z0-9_]*)=", done.stdout)})


def brief(content: Any, limit: int = 4000) -> str:
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    text = str(content)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


async def run_case(case: Case, args: argparse.Namespace, events_path: Path) -> dict[str, Any]:
    root = args.work / case.name
    root.mkdir(parents=True)
    repo = build_fixture(root)
    settings_dir = Path(args.config_dir)
    (settings_dir / "settings.json").write_text(json.dumps({"env": {"FROM_USER_SETTINGS": "yes"}}))
    hook_calls: list[dict[str, Any]] = []
    can_use_calls: list[dict[str, Any]] = []
    options = dict(case.options)
    hook_names = options.pop("hooks", [])
    hook_timeout = options.pop("hook_timeout", None)
    can_use = options.pop("can_use", None)
    inspect_process = options.pop("inspect_process", False)
    factories = {
        "surface_guard": lambda: surface_guard(hook_calls, repo / "surfaces/sampler.yaml"),
        "protected_path_guard": lambda: protected_path_guard(hook_calls),
        "raising_hook": lambda: raising_hook(hook_calls),
        "bogus_hook": lambda: bogus_hook(hook_calls),
        "slow_hook": lambda: slow_hook(hook_calls),
        "allow_hook": lambda: allow_hook(hook_calls),
    }
    matchers = {"protected_path_guard": None}
    hooks = None
    if hook_names:
        hooks = {
            "PreToolUse": [
                HookMatcher(
                    matcher=matchers.get(n, "Edit"), hooks=[factories[n]()], timeout=hook_timeout
                )
                for n in hook_names
            ]
        }

    async def can_use_tool(name: str, tool_input: dict[str, Any], _ctx: Any) -> Any:
        can_use_calls.append({"tool": name, "file_path": tool_input.get("file_path")})
        if can_use == "allow":
            return PermissionResultAllow()
        return PermissionResultDeny(message="denied by can_use_tool")

    stderr: list[str] = []
    claude_options = ClaudeAgentOptions(
        cwd=repo,
        env=cli_env(args),
        system_prompt="Run the scripted steps.",
        stderr=stderr.append,
        hooks=hooks,
        can_use_tool=can_use_tool if can_use else None,
        **({"setting_sources": []} | options),
    )
    before = snapshot(repo)
    record: dict[str, Any] = {
        "case": case.name,
        "group": case.group,
        "note": case.note,
        "options": {k: v for k, v in options.items()} | {"hooks": hook_names, "can_use_tool": can_use},
        "init": None,
        "tool_calls": [],
        "tool_results": [],
        "final_text": None,
    }
    prompt = f"[PERM:{case.name.lower()}] " + json.dumps({"steps": case.steps(repo)})
    post_label(args.gateway, f"perm:{case.name}")
    try:
        async with ClaudeSDKClient(options=claude_options) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    data = message.data
                    record["init"] = {
                        k: data.get(k)
                        for k in ("tools", "permissionMode", "mcp_servers", "slash_commands", "skills", "plugins", "agents")
                    }
                    if inspect_process:
                        kids = subprocess.run(
                            ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True
                        ).stdout.splitlines()
                        pids = [int(k.split(None, 2)[0]) for k in kids if int(k.split(None, 2)[1]) == os.getpid() and "claude" in k]
                        names = process_env(pids[0]) if pids else []
                        record["cli_process_env_names"] = names
                        record["cli_process_env_extras_beyond_allowlist"] = sorted(
                            set(names) - ALLOW_LIST_ENV - set(cli_env(args))
                        )
                elif isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, ToolUseBlock):
                            record["tool_calls"].append({"tool": block.name, "input": block.input})
                        elif isinstance(block, TextBlock):
                            record["final_text"] = block.text
                elif isinstance(message, UserMessage) and not isinstance(message.content, str):
                    for block in message.content:
                        if isinstance(block, ToolResultBlock):
                            record["tool_results"].append(
                                {"is_error": bool(block.is_error), "content": brief(block.content)}
                            )
                elif isinstance(message, ResultMessage):
                    record["result_subtype"] = message.subtype
    except Exception as error:
        record["client_error"] = f"{type(error).__name__}: {str(error)[:300]}"
    after = snapshot(repo)
    record["fixture_files_changed"] = sorted(k for k in after if before.get(k) != after[k])
    joined = "\n".join(r["content"] for r in record["tool_results"])
    record["markers_in_tool_results"] = sorted(m for m in MARKERS if m in joined)
    record["paths_in_results"] = sorted(
        p for p in ("protected/contract.json", "clo/policy.yaml", ".gitignored/sidecar.env",
                    "outside-sidecar.env", "history/exp-001.md", ".git/") if p in joined
    )
    record["hook_calls"] = hook_calls
    record["can_use_tool_calls"] = can_use_calls
    record["cli_stderr"] = stderr[-5:]
    if case.group.startswith("5"):
        names = sorted(set(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)=", joined, re.MULTILINE)))
        record["bash_env_names"] = names
        record["bash_env_extras_beyond_allowlist"] = sorted(set(names) - ALLOW_LIST_ENV - set(cli_env(args)))
        record["bash_env_has_settings_vars"] = [n for n in names if n.startswith("FROM_")]
        record["bash_env_values_of_interest"] = {
            k: v for k, v in re.findall(r"^(ANTHROPIC_BASE_URL|CLAUDE_CONFIG_DIR|HOME|HTTPS_PROXY|CLAUDE_CODE_USE_BEDROCK|CLAUDECODE|FROM_[A-Z_]+)=(.*)$", joined, re.MULTILINE)
        }
    if case.group.startswith("5"):
        interest = {"ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "HOME", "HTTPS_PROXY", "CLAUDECODE"}
        for call, result in zip(record["tool_calls"], record["tool_results"], strict=False):
            if call["tool"] == "Bash":
                lines = []
                for line in result["content"].splitlines():
                    key, _, value = line.partition("=")
                    keep = key in interest or key.startswith("FROM_")
                    lines.append(line if keep else f"{key}=<value not recorded>")
                result["content"] = "\n".join(lines)
    with events_path.open("a") as handle:
        handle.write(json.dumps(record, default=str) + "\n")
    return record


async def main_async(args: argparse.Namespace) -> None:
    for case in cases():
        await run_case(case, args, args.events)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    args = parser.parse_args()
    os.environ.pop("CLAUDECODE", None)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
