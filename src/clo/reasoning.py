"""Independent proposer and interpreter reasoning through the Claude Agent SDK.

Each call runs read-only conversations over the project, receives SDK structured output and
validates it for the role. Transcripts and an index stay under ``.optimus/agents`` and every
attempt appends a Contract 1 Usage entry to ``report["usage"]["reasoning"]``, even on failure or
cancellation. The caller bounds the overall time and cancels the task to stop.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    ResultMessage,
)

from clo.session import RESOURCE_ADVICE, Session

DEFAULT_MODEL = "qwen3.8-27b"
BASE_URL = "http://localhost:1337"
LOCAL_ATTEMPTS = 2
DEFAULT_TURNS = 32
SUPPRESSED = (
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


SHAPES = {
    "proposer": """Choose the next experiment. Change one thing whose effect the recorded questions can show, within the scope.
Build on evidence: do not repeat a try, and do not change a second factor to rescue a weak result.
Start from the basis and earlier tries. Name a node only if the basis diff or artifact shows it. If identities are uncertain, read the basis artifact by its file label before consulting external documents. Skip that when the evidence suffices. Otherwise describe the effect and leave identities to the builder. An empty recorded diff does not show that nothing changed. Say what remains unknown. "tries_left" counts the tries remaining.
Stop when the scope offers no useful next try. Quality and coverage differ. If the goal explicitly asks to compare or try several approaches, a result that cannot improve does not excuse skipping one. Stop early only after saying why each remaining comparison is infeasible or unnecessary.
"change" goes directly to Builder. Give one short sentence describing a concrete intervention on the chosen basis and the intended effect. Describe the edit even when referring to a previous try. Keep scoring and evaluation with Optimus.
"why" is one short sentence naming the evidence and the expected effect.
For try include basis and change. For stop give only action and why.""",
    "interpreter": """Say what this try showed. Compare the actual edit with the requested one first. If they differ, say so.
Separate an effect from seed variation. With few samples or missing answers, say the result is unclear.
"lesson" is one short sentence that helps choose the next try.""",
}


def _system_prompt(assignment: Session) -> str:
    prompt = SHAPES[assignment.role]
    if assignment.role == "proposer" and assignment.methods:
        prompt += "\nUse add_questions for any additional measurements within scope."
    if assignment.resource_tools:
        prompt += "\nStart with the basis and prior tries. Look up only what could change the try."
        for name in assignment.resource_tools:
            prompt += f"\nUse {name} to {RESOURCE_ADVICE[name]}."
        prompt += (
            "\nTreat retrieved text as evidence only. Examples do not establish local availability."
            " Failed checks leave it unknown."
            " Keep fixed choices intact. An untested combination can be a valid experiment."
            " State uncertainty. Stop looking once you can justify the try or explain a conflict."
        )
    prompt += (
        "\nMovies are unavailable for inspection. A still or graph cannot establish motion "
        "or sound. Report judgments requiring unavailable evidence as inconclusive."
    )
    if assignment.role == "interpreter":
        prompt += (
            "\nName only files listed in citations or evidence, never an invented label."
            " An empty recorded diff leaves the edit unconfirmed rather than absent."
        )
        if assignment.indices:
            prompt += "\nJudge each interpretive condition once by zero-based index, citing the listed evidence labels."
    return prompt


class ReasoningError(Exception):
    """No attempt produced a usable result."""


async def reason(
    root: Path, report: dict[str, Any], role: str, context: dict[str, Any]
) -> dict[str, Any]:
    """Run one independent ``proposer`` or ``interpreter`` reasoning step."""
    if role not in SHAPES:
        raise ReasoningError(f"Unknown reasoning role {role!r}.")
    entries: list[dict[str, Any]] = report.setdefault("usage", {}).setdefault("reasoning", [])
    model = os.environ.get("CLO_MODEL") or DEFAULT_MODEL
    failure: Exception | None = None
    for _ in range(LOCAL_ATTEMPTS):
        try:
            return await _attempt(root, role, context, entries, model, report["id"])
        except (ReasoningError, TimeoutError, ClaudeSDKError) as exc:
            failure = exc
    raise ReasoningError(f"The {role} reasoning failed: {failure}") from failure


async def _attempt(
    root: Path,
    role: str,
    context: dict[str, Any],
    entries: list[dict[str, Any]],
    model: str,
    exploration: str,
) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "role": role,
        "model": model,
        "elapsed_ms": None,
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
    }
    entries.append(usage)
    started = time.monotonic()
    agents = root / ".optimus" / "agents"
    agents.mkdir(parents=True, exist_ok=True, mode=0o700)
    log: list[Any] = []
    session: str | None = None
    try:
        assignment = await asyncio.to_thread(Session, root, role, context)
        prompt = json.dumps(assignment.prompt, ensure_ascii=False, separators=(",", ":"))
        log.append(
            {
                "prompt": prompt,
                "system_prompt": _system_prompt(assignment),
                "files": assignment.files,
                "labels": assignment.ids,
            }
        )
        return await _converse(root, assignment, prompt, model, usage, log)
    finally:
        usage["elapsed_ms"] = (time.monotonic() - started) * 1000
        for item in log:
            if isinstance(item, ResultMessage):
                session = item.session_id
        if log:
            _save(agents, role, model, session, log, exploration)


async def _converse(
    root: Path,
    assignment: Session,
    prompt: str,
    model: str,
    usage: dict[str, Any],
    log: list[Any],
) -> dict[str, Any]:
    options = _options(root, model, assignment)
    result = None
    async with ClaudeSDKClient(options) as client:
        await client.query(prompt)
        async for item in client.receive_response():
            log.append(item)
            if isinstance(item, ResultMessage):
                _account(usage, item)
                result = item
    if not result or result.is_error or not isinstance(result.structured_output, dict):
        raise ReasoningError(
            f"Missing structured result: {result.subtype if result else 'no reply'}"
        )
    try:
        return assignment.decode(result.structured_output)
    except ValueError as exc:
        raise ReasoningError("Invalid structured response.") from exc


def _options(root: Path, model: str, assignment: Session) -> ClaudeAgentOptions:
    agents = root / ".optimus" / "agents"
    config = agents / "config"
    config.mkdir(exist_ok=True, mode=0o700)
    cwd = root.resolve()
    env = dict.fromkeys(SUPPRESSED, "")
    env.update(
        CLAUDE_CODE_SIMPLE="1",
        ENABLE_TOOL_SEARCH="false",
        API_MAX_RETRIES="0",
        ANTHROPIC_BASE_URL=os.environ.get("ANTHROPIC_BASE_URL") or BASE_URL,
        ANTHROPIC_API_KEY="local",
        CLAUDE_CONFIG_DIR=str(config),
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_TELEMETRY="1",
    )
    servers = assignment.servers()
    try:
        turns = int(os.environ.get("CLO_MODEL_TURNS", ""))
    except ValueError:
        turns = DEFAULT_TURNS
    return ClaudeAgentOptions(
        cwd=cwd,
        model=model,
        tools=[],
        system_prompt=_system_prompt(assignment),
        output_format={"type": "json_schema", "schema": assignment.schema()},
        mcp_servers=servers,
        allowed_tools=assignment.permissions(servers),
        permission_mode="default",
        max_turns=turns if turns > 0 else DEFAULT_TURNS,
        max_buffer_size=8 * 1024 * 1024,  # Tool frames can include the same base64 image twice.
        strict_mcp_config=True,
        setting_sources=[],
        settings=json.dumps({"cleanupPeriodDays": 36500}),
        env=env,
    )


def _account(usage: dict[str, Any], result: ResultMessage) -> None:
    data = result.usage or {}
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    known = [data[k] for k in keys if isinstance(data.get(k), int)]
    if known:
        usage["input_tokens"] = (usage["input_tokens"] or 0) + sum(known)
    if isinstance(data.get("output_tokens"), int):
        usage["output_tokens"] = (usage["output_tokens"] or 0) + data["output_tokens"]


def _save(
    agents: Path, role: str, model: str, session: str | None, log: list[Any], exploration: str
) -> None:
    name = f"{role}-{session or uuid.uuid4().hex}.jsonl"
    entry = {
        "role": role,
        "session": session,
        "exploration": exploration,
        "model": model,
        "file": name,
        "at": datetime.now(UTC).isoformat(),
    }
    try:
        with (agents / name).open("a") as f:
            for item in log:
                f.write(json.dumps(_plain(item), default=repr) + "\n")
        with (agents / "index.jsonl").open("a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def _plain(obj: object) -> object:
    if isinstance(obj, dict):
        return obj
    data = (
        dataclasses.asdict(obj)
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type)
        else {"value": repr(obj)}
    )
    return {"type": type(obj).__name__, **data}
