"""Item 9: directory-scoped session lookup under a given CLI binary.

    python -m harness.session_probe --gateway URL --proxy URL --events FILE --work DIR [--cli-path P]

One conversation is created in directory A, then `continue_conversation` and `resume` are tried
from a different directory B. The stub reports how many messages the model request carried, so a
restored conversation shows more than one message.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, SystemMessage

from harness.driver import post_label


def options(args: argparse.Namespace, cwd: Path, **extra: Any) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        cwd=cwd,
        env={
            "ANTHROPIC_BASE_URL": args.gateway,
            "ANTHROPIC_API_KEY": "stub-key-not-a-secret",
            "CLAUDE_CONFIG_DIR": str(args.work / "config"),
            "HOME": str(args.work / "home"),
            "HTTP_PROXY": args.proxy,
            "HTTPS_PROXY": args.proxy,
            "NO_PROXY": "127.0.0.1,localhost",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_TELEMETRY": "1",
        },
        tools=["Read"],
        system_prompt="Answer briefly.",
        setting_sources=[],
        cli_path=args.cli_path,
        **extra,
    )


async def turn(args: argparse.Namespace, label: str, cwd: Path, **extra: Any) -> dict[str, Any]:
    post_label(args.gateway, label)
    out: dict[str, Any] = {"label": label, "cwd": cwd.name}
    try:
        async with ClaudeSDKClient(options=options(args, cwd, **extra)) as client:
            await client.query("[OPT:PROBE] how many messages can you see?")
            async for message in client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    out["cli_version"] = message.data.get("claude_code_version")
                elif isinstance(message, ResultMessage):
                    out["session_id"] = message.session_id
                    out["answer"] = message.result
    except Exception as error:
        out["error"] = f"{type(error).__name__}: {str(error)[:200]}"
    return out


async def main_async(args: argparse.Namespace) -> None:
    dir_a, dir_b = args.work / "dir-a", args.work / "dir-b"
    dir_a.mkdir(parents=True)
    dir_b.mkdir()
    (args.work / "config").mkdir()
    (args.work / "home").mkdir()
    results = [await turn(args, f"{args.tag}:first-in-A", dir_a)]
    session_id = results[0].get("session_id")
    results.append(await turn(args, f"{args.tag}:continue-from-B", dir_b, continue_conversation=True))
    results.append(await turn(args, f"{args.tag}:resume-from-B", dir_b, resume=session_id))
    results.append(await turn(args, f"{args.tag}:resume-from-A", dir_a, resume=session_id))
    args.events.write_text(json.dumps(results, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--cli-path")
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    os.environ.pop("CLAUDECODE", None)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
