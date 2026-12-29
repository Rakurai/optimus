"""Role conversations: one real, independent Claude Agent SDK conversation per commission.

``commission`` is synchronous so the non-async CLI can call it. Each call assembles the plugin's
guidance and equipment, runs one conversation under the absolute deadline and returns the final
text with the role's usage. The executor reports samples through ``mcp__optimus__report_sample``;
the callback receives the tool arguments unchanged and the caller assembles the results.

Model calls go to the local endpoint. A role uses Bedrock only when the caller's environment sets
``CLAUDE_CODE_USE_BEDROCK=1`` and ``CLO_<ROLE>_MODEL`` for that role.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
    query,
    tool,
)
from claude_agent_sdk.types import McpServerConfig

from clo.core.transcripts import SessionRef, Transcript
from clo.models.plugin import DomainPlugin, GuidanceContext, Role, RoleUsage

_BASE_URL = "http://localhost:1337"
_API_KEY = "local"
_DEFAULT_MODEL = "qwen3.8-27b"
_DEFAULT_TURNS = 32
_REPORT_SERVER = "optimus"
_REPORT_TOOL = f"mcp__{_REPORT_SERVER}__report_sample"

_FILE_TOOLS: dict[Role, list[str]] = {
    "proposer": ["Read"],
    "builder": ["Read", "Edit", "Write"],
    "evaluator": ["Read"],
    "executor": ["Read"],
    "observer": ["Read"],
}

_SUPPRESSED = (
    "CLAUDECODE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "AWS_BEARER_TOKEN_BEDROCK",
)
"""Inherited switches that would redirect the conversation to another provider."""

_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "index": {"type": "integer", "description": "The assigned sample index."},
        "files": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Output files of the sample, as paths relative to the output directory.",
        },
        "settings": {"type": "object", "description": "Realized values for the sample."},
        "error": {"type": "string", "description": "The real failure message."},
        "responsibility": {
            "type": "string",
            "enum": ["candidate", "infrastructure"],
            "description": "Who caused the failure.",
        },
        "limitation": {
            "type": "string",
            "enum": ["single_realization"],
            "description": "Sampling limitation; may be reported alone.",
        },
    },
    "required": [],
}

_REPORT_DESCRIPTION = (
    "Report one sample immediately on success or failure. Supply the assigned integer index, "
    "files as relative output paths and settings as realized values. For a failure include "
    "error with the real message and responsibility. Include limitation single_realization "
    "when applicable, or send it alone. Call once per sample; send no final report."
)


class RoleError(Exception):
    """A role conversation did not complete."""


def _model_for(role: Role, environ: dict[str, str]) -> tuple[str, bool]:
    """The model for the role and whether it runs on Bedrock."""
    explicit = environ.get(f"CLO_{role.upper()}_MODEL")
    if explicit and environ.get("CLAUDE_CODE_USE_BEDROCK") == "1":
        return explicit, True
    if explicit:
        return explicit, False
    if role == "builder" and environ.get("TRELLIS_BUILDER_MODEL"):
        return environ["TRELLIS_BUILDER_MODEL"], False
    return environ.get("TRELLIS_AGENT_MODEL") or _DEFAULT_MODEL, False


def _turn_limit(environ: dict[str, str]) -> int:
    raw = environ.get("CLO_MODEL_TURNS")
    if not raw:
        return _DEFAULT_TURNS
    try:
        turns = int(raw)
    except ValueError:
        turns = 0
    if turns < 1:
        raise RoleError(f"CLO_MODEL_TURNS must be a positive integer, got {raw!r}.")
    return turns


def _system_prompt(
    plugin: DomainPlugin,
    role: Role,
    context: GuidanceContext,
    instructions: str | None,
    skills: list[str],
) -> str:
    parts = [f"You are the {role} in an Optimus session. Work in {context.project_dir}."]
    parts.append(plugin.guidance(role, context))
    extend = getattr(plugin, "extend_guidance", None)
    if callable(extend):
        parts.append(extend(role, context))
    if instructions:
        parts.append(instructions)
    if skills:
        listing = "\n".join(f"- {path}/SKILL.md" for path in skills)
        parts.append(f"Skills are available. Read a skill's SKILL.md when it applies:\n{listing}")
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


def _report_server(
    report: Callable[[dict[str, Any]], bool], failures: list[Exception], completed: asyncio.Event
) -> McpServerConfig:
    @tool("report_sample", _REPORT_DESCRIPTION, _REPORT_SCHEMA)
    async def report_sample(args: dict[str, Any]) -> dict[str, Any]:
        if "index" not in args and "limitation" not in args:
            return {
                "content": [{"type": "text", "text": "Not recorded: a sample needs its index."}],
                "is_error": True,
            }
        try:
            if report(args):
                completed.set()
        except Exception as exc:
            failures.append(exc)
            return {
                "content": [{"type": "text", "text": f"Report failed: {exc}"}],
                "is_error": True,
            }
        return {"content": [{"type": "text", "text": "Recorded."}]}

    return create_sdk_mcp_server(_REPORT_SERVER, tools=[report_sample])


def _trace(role: Role, event: str, **fields: object) -> None:
    """Opt-in integration trace. Never accept messages, arguments or exception text."""
    path = os.getenv("CLO_INTEGRATION_LOG")
    if not path or os.getenv("CLO_INTEGRATION_FALLBACK") != "1":
        return
    entry = {"at": datetime.now(UTC).isoformat(), "role": role, "event": event, **fields}
    try:
        with Path(path).open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError:
        pass


async def _converse(
    role: Role, prompt: str, options: ClaudeAgentOptions, remaining: float
) -> tuple[str, ResultMessage]:
    texts: list[str] = []
    result: ResultMessage | None = None
    async with asyncio.timeout(remaining):
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, SystemMessage) and message.subtype == "api_retry":
                numbers = {
                    key: message.data[key]
                    for key in (
                        "attempt",
                        "max_retries",
                        "retry_delay_ms",
                        "error_status",
                        "status",
                        "status_code",
                    )
                    if isinstance(message.data.get(key), int)
                }
                _trace(role, "api_retry", **numbers)
            elif isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        _trace(role, "tool", name=block.name)
                texts = [b.text for b in message.content if isinstance(b, TextBlock)] or texts
            elif isinstance(message, ResultMessage):
                result = message
    if result is None:
        raise RoleError("The conversation ended without a result.")
    return (result.result or "\n".join(texts)), result


async def _executor(
    prompt: str, options: ClaudeAgentOptions, remaining: float, completed: asyncio.Event
) -> tuple[str, ResultMessage | None]:
    """Stop consuming the SDK stream as soon as the tool report finishes the assignment."""
    conversation = asyncio.create_task(_converse("executor", prompt, options, remaining))
    reported = asyncio.create_task(completed.wait())
    try:
        await asyncio.wait((conversation, reported), return_when=asyncio.FIRST_COMPLETED)
        if not completed.is_set():
            return conversation.result()
        _trace("executor", "reported")
        # The tool callback has published all samples. No further assistant turn is needed.
        # A result that already arrived can still supply usage.
        if conversation.done() and not conversation.cancelled() and not conversation.exception():
            return conversation.result()
        return "", None
    finally:
        # Cancel the stream owner, not its callback. The SDK closes its subprocess in that task.
        for task in (reported, conversation):
            if not task.done():
                task.cancel()
        await asyncio.gather(reported, conversation, return_exceptions=True)


def commission(
    plugin: DomainPlugin,
    role: Role,
    context: GuidanceContext,
    prompt: str,
    *,
    deadline: float,
    session: SessionRef,
    report: Callable[[dict[str, Any]], bool] | None = None,
    fallback: bool = False,
) -> tuple[str, RoleUsage]:
    """Run one independent conversation for ``role`` and return its final text and usage.

    ``deadline`` is an absolute ``time.monotonic()`` time. ``report`` receives the arguments of
    each ``mcp__optimus__report_sample`` call from the executor. Raises :class:`RoleError` when
    the deadline passes, the turn limit is reached or the conversation fails.
    """
    started = time.monotonic()
    if deadline - started <= 0:
        raise RoleError(f"The {role} deadline had already passed.")

    environ = dict(os.environ)
    model, bedrock = _model_for(role, environ)
    if fallback:
        model, bedrock = "us.anthropic.claude-sonnet-5-5", True
    transcript = Transcript(session, role, model, "bedrock" if bedrock else "local", fallback)
    completed = asyncio.Event()
    try:
        text, usage = _run(
            plugin, role, context, prompt, deadline, report, transcript, completed, model, bedrock
        )
    except (KeyboardInterrupt, asyncio.CancelledError):
        transcript.finish("interrupted")
        raise
    except Exception as exc:
        transcript.finish("timeout" if isinstance(exc.__cause__, TimeoutError) else "failed")
        raise
    transcript.finish("reported" if completed.is_set() else "finished", usage)
    return text, usage


def _run(
    plugin: DomainPlugin,
    role: Role,
    context: GuidanceContext,
    prompt: str,
    deadline: float,
    report: Callable[[dict[str, Any]], bool] | None,
    transcript: Transcript,
    completed: asyncio.Event,
    model: str,
    bedrock: bool,
) -> tuple[str, RoleUsage]:
    started = time.monotonic()
    environ = dict(os.environ)
    equipment = plugin.describe().equipment.get(role)
    skills = list(equipment.skills) if equipment else []

    servers: dict[str, McpServerConfig] = {}
    allowed = list(_FILE_TOOLS[role])
    for connection in equipment.connections if equipment else []:
        if connection.server == _REPORT_SERVER:
            raise RoleError(f"The server name {_REPORT_SERVER!r} is reserved.")
        servers[connection.server] = cast(McpServerConfig, dict(connection.settings))
        allowed.append(f"mcp__{connection.server}__*")
    failures: list[Exception] = []
    if role == "executor" and report is not None:
        servers[_REPORT_SERVER] = _report_server(report, failures, completed)
        allowed.append(_REPORT_TOOL)

    env = dict.fromkeys(_SUPPRESSED, "")
    env.update(CLAUDE_CODE_SIMPLE="1", ENABLE_TOOL_SEARCH="false")
    if bedrock:
        env.update(
            CLAUDE_CODE_USE_BEDROCK="1",
            ANTHROPIC_BASE_URL="",
            ANTHROPIC_API_KEY="",
            AWS_PROFILE="default",
            AWS_REGION="us-east-1",
            AWS_DEFAULT_REGION="us-east-1",
        )
    else:
        env.update(
            ANTHROPIC_BASE_URL=environ.get("ANTHROPIC_BASE_URL", _BASE_URL),
            ANTHROPIC_API_KEY=environ.get("ANTHROPIC_API_KEY", _API_KEY),
        )

    attempt_limit = None
    if not bedrock and environ.get("CLO_INTEGRATION_FALLBACK") == "1":
        env["API_MAX_RETRIES"] = "0"
        if cap := environ.get("CLO_INTEGRATION_ATTEMPT_SECONDS"):
            attempt_limit = float(cap)

    env.update(
        CLAUDE_CONFIG_DIR=str(transcript.config),
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_TELEMETRY="1",
    )
    stderr: deque[str] = deque(maxlen=20)
    options = ClaudeAgentOptions(
        cwd=context.project_dir,
        session_id=transcript.id,
        settings=json.dumps({"cleanupPeriodDays": 36500}),
        model=model,
        system_prompt=_system_prompt(
            plugin, role, context, equipment.instructions if equipment else None, skills
        ),
        tools=list(_FILE_TOOLS[role]),
        allowed_tools=allowed,
        disallowed_tools=["Bash", "Agent", "Task"],
        mcp_servers=servers,
        strict_mcp_config=True,
        setting_sources=[],
        permission_mode="default",
        max_turns=_turn_limit(environ),
        add_dirs=list(skills),
        env=env,
        stderr=stderr.append,
    )

    _trace(role, "start", provider="bedrock" if bedrock else "local")
    remaining = deadline - time.monotonic()
    if attempt_limit is not None:
        remaining = min(remaining, attempt_limit)
    try:
        if role == "executor":
            text, result = asyncio.run(_executor(prompt, options, remaining, completed))
        else:
            text, result = asyncio.run(_converse(role, prompt, options, remaining))
    except TimeoutError as exc:
        _trace(role, "exception", kind=type(exc).__name__)
        if attempt_limit is None or time.monotonic() >= deadline:
            raise RoleError(f"The {role} conversation passed its deadline.") from exc
        raise RoleError(f"The local {role} attempt timed out after {remaining:g}s.") from exc
    except RoleError:
        _trace(role, "exception", kind="RoleError")
        raise
    except Exception as exc:
        _trace(role, "exception", kind=type(exc).__name__)
        tail = "\n".join(stderr)
        raise RoleError(f"The {role} conversation failed: {exc}\n{tail}".rstrip()) from exc

    _trace(
        role,
        "end",
        error=not completed.is_set() and (bool(result and result.is_error) or bool(failures)),
        elapsed_seconds=round(time.monotonic() - started, 2),
    )
    if completed.is_set() and (result is None or result.is_error):
        return "", RoleUsage(role=role, model=model, elapsed_seconds=time.monotonic() - started)
    if failures and not completed.is_set():
        raise RoleError(f"The sample report callback failed: {failures[0]}") from failures[0]
    assert result is not None
    if result.is_error:
        detail = "; ".join(result.errors or []) or result.result or result.subtype
        raise RoleError(f"The {role} conversation ended with {result.subtype}: {detail}")

    usage = result.usage or {}
    counted = [
        usage.get(key)
        for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    ]
    input_tokens = (
        sum(n for n in counted if isinstance(n, int)) if "input_tokens" in usage else None
    )
    output_tokens = usage.get("output_tokens")
    return text, RoleUsage(
        role=role,
        model=model,
        elapsed_seconds=time.monotonic() - started,
        input_tokens=input_tokens,
        output_tokens=output_tokens if isinstance(output_tokens, int) else None,
        cost=result.total_cost_usd if bedrock else None,
    )
