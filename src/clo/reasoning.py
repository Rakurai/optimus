"""Independent proposer and interpreter reasoning through the Claude Agent SDK.

Each call runs read-only conversations over the project, parses one JSON object from the reply and
validates it for the role. Local attempts run twice, then Sonnet on Bedrock only when
``CLO_INTEGRATION_FALLBACK=1``. Transcripts and an index stay under ``.optimus/agents`` and every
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
from typing import Any, Literal

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    TextBlock,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

DEFAULT_MODEL = "qwen3.8-27b"
FALLBACK_MODEL = "us.anthropic.claude-sonnet-5-5"
BASE_URL = "http://localhost:1337"
LOCAL_ATTEMPTS = 2
DEFAULT_TURNS = 32
DEFAULT_ATTEMPT_SECONDS = 90.0
FILE_TOOLS = {"Read": "file_path", "Glob": "path", "Grep": "path"}
PRIVATE = (".optimus", ".loam", ".trellis")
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


class Reply(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True)


class ObservationRequest(Reply):
    subjects: list[dict[str, Any]]
    rubric: dict[str, Any]


class Proposal(Reply):
    basis: str | None = Field(
        default=None,
        min_length=1,
        description="Omit to keep the current basis. Explicit null starts from scratch only when the mandate starts from scratch.",
    )
    instruction: str = ""
    reason: str = Field(min_length=1)
    stop_reason: str | None = Field(default=None, min_length=1)
    add_questions: list[dict[str, Any]] = []
    add_summaries: list[dict[str, Any]] = []
    observe: list[ObservationRequest] = []


class Judgment(Reply):
    condition: int = Field(ge=0, description="Zero-based interpretive condition index")
    result: Literal["met", "unmet", "inconclusive"]
    rationale: str = Field(min_length=1)
    files: list[str] = []
    answer_ids: list[str] = []


class Interpretation(Reply):
    lesson: str = Field(min_length=1)
    judgments: list[Judgment] = []


SHAPES = {
    "proposer": "Propose the next intervention within scope. Give its reason and expected effect.",
    "interpreter": "Independently compare the actual diff with the intended edit. Explain variation, limitations and the next decision. Judge each interpretive condition once. Cite relevant project-relative files or answer IDs.",
}


class ReasoningError(Exception):
    """No attempt produced a usable result."""


async def reason(
    root: Path, report: dict[str, Any], role: str, context: dict[str, Any]
) -> dict[str, Any]:
    """Run one independent ``proposer`` or ``interpreter`` reasoning step."""
    if role not in SHAPES:
        raise ReasoningError(f"Unknown reasoning role {role!r}.")
    schema = Proposal if role == "proposer" else Interpretation
    entries: list[dict[str, Any]] = report.setdefault("usage", {}).setdefault("reasoning", [])
    prompt = (
        f"You are the {role} of a bounded exploration. Use only Read, Glob and Grep on the "
        f"project at {root}. Never edit.\n\n{SHAPES[role]}\n\n"
        f"Reply with one JSON object matching {json.dumps(schema.model_json_schema())}\n"
        f"Context:\n{json.dumps(context, indent=2, default=str)}"
    )
    opted = os.environ.get("CLO_INTEGRATION_FALLBACK") == "1"
    plan = [False] * LOCAL_ATTEMPTS + ([True] if opted else [])
    failure: Exception | None = None
    for fallback in plan:
        try:
            reply = await _attempt(Path(root), role, prompt, entries, fallback, report["id"])
            if role == "proposer" and not reply.get("stop_reason"):
                if reply.get("basis") and reply["basis"] not in report["alternatives"]:
                    raise ReasoningError("Proposal requested an unrelated basis.")
                if (
                    "basis" in reply
                    and reply["basis"] is None
                    and report["mandate"]["start"] is not None
                ):
                    raise ReasoningError("A named start requires a basis in its lineage.")
            return reply
        except (ReasoningError, TimeoutError, ClaudeSDKError) as exc:
            failure = exc
    raise ReasoningError(f"The {role} reasoning failed: {failure}") from failure


async def _attempt(
    root: Path,
    role: str,
    prompt: str,
    entries: list[dict[str, Any]],
    fallback: bool,
    exploration: str,
) -> dict[str, Any]:
    model = FALLBACK_MODEL if fallback else os.environ.get("CLO_MODEL") or DEFAULT_MODEL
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
    log: list[Any] = [{"prompt": prompt}]
    cap = _cap(fallback)
    session: str | None = None
    try:
        if cap:
            async with asyncio.timeout(cap):
                return await _converse(root, role, prompt, model, fallback, usage, log)
        return await _converse(root, role, prompt, model, fallback, usage, log)
    finally:
        usage["elapsed_ms"] = (time.monotonic() - started) * 1000
        if not fallback:
            usage["cost_usd"] = None
        for item in log:
            if isinstance(item, ResultMessage):
                session = item.session_id
        _save(agents, role, model, session, log, exploration)


async def _converse(
    root: Path,
    role: str,
    prompt: str,
    model: str,
    fallback: bool,
    usage: dict[str, Any],
    log: list[Any],
) -> dict[str, Any]:
    options = _options(root, model, fallback)
    text = ""
    async with ClaudeSDKClient(options) as client:
        await client.query(prompt)
        async for item in client.receive_response():
            log.append(item)
            if isinstance(item, AssistantMessage):
                text = "".join(b.text for b in item.content if isinstance(b, TextBlock)) or text
            elif isinstance(item, ResultMessage):
                _account(usage, item)
                if item.is_error:
                    raise ReasoningError(f"The conversation failed: {item.subtype}")
                text = item.result or text
    payload = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return parse_reply(role, payload)


def parse_reply(role: str, payload: str) -> dict[str, Any]:
    """A malformed optional request cannot invalidate a usable prescription."""
    try:
        if role == "interpreter":
            return Interpretation.model_validate_json(payload).model_dump()
        raw = json.loads(payload)
        rejected = []
        try:
            proposal = Proposal.model_validate(raw)
        except ValidationError as exc:
            if not isinstance(raw, dict):
                raise
            for key in ("add_questions", "add_summaries", "observe"):
                if any(error["loc"][:1] == (key,) for error in exc.errors()):
                    raw.pop(key, None)
                    rejected.append(key)
            proposal = Proposal.model_validate(raw)
    except (ValidationError, json.JSONDecodeError) as exc:
        raise ReasoningError("Invalid reasoning response.") from exc
    if not proposal.stop_reason and not proposal.instruction:
        raise ReasoningError("A continuing proposal needs an instruction.")
    result = proposal.model_dump(
        exclude={"basis"} if "basis" not in proposal.model_fields_set else set()
    )
    if rejected:
        result["rejected_options"] = rejected
    return result


def _options(root: Path, model: str, fallback: bool) -> ClaudeAgentOptions:
    agents = root / ".optimus" / "agents"
    config = agents / "config"
    config.mkdir(exist_ok=True, mode=0o700)
    cwd = root.resolve()
    env = dict.fromkeys(SUPPRESSED, "")
    env.update(CLAUDE_CODE_SIMPLE="1", ENABLE_TOOL_SEARCH="false", API_MAX_RETRIES="0")
    if fallback:
        env.update(
            CLAUDE_CODE_USE_BEDROCK="1",
            ANTHROPIC_BASE_URL="",
            ANTHROPIC_API_KEY="",
        )
    else:
        env.update(
            ANTHROPIC_BASE_URL=os.environ.get("ANTHROPIC_BASE_URL", BASE_URL),
            ANTHROPIC_API_KEY="local",
        )
    env.update(
        CLAUDE_CONFIG_DIR=str(config),
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_TELEMETRY="1",
    )
    barred = [(cwd / p).resolve() for p in PRIVATE]

    async def permit(
        name: str, args: dict[str, Any], _ctx: object
    ) -> PermissionResultAllow | PermissionResultDeny:
        if name not in FILE_TOOLS:
            return PermissionResultDeny(message=f"{name} is not available.")
        target = args.get(FILE_TOOLS[name])
        if target is None and name != "Read":
            return PermissionResultAllow()
        path = (cwd / str(target)).resolve()
        if not (path == cwd or cwd in path.parents) or any(
            path == b or b in path.parents for b in barred
        ):
            return PermissionResultDeny(message=f"{name} is not permitted on {path}.")
        return PermissionResultAllow()

    try:
        turns = int(os.environ.get("CLO_MODEL_TURNS", ""))
    except ValueError:
        turns = DEFAULT_TURNS
    return ClaudeAgentOptions(
        cwd=cwd,
        model=model,
        tools=["Read", "Glob", "Grep"],
        disallowed_tools=["Bash", "Edit", "Write", "NotebookEdit", "Agent", "Task"],
        can_use_tool=permit,
        permission_mode="default",
        max_turns=turns if turns > 0 else DEFAULT_TURNS,
        strict_mcp_config=True,
        setting_sources=[],
        settings=json.dumps({"cleanupPeriodDays": 36500}),
        env=env,
    )


def _cap(fallback: bool) -> float | None:
    """Local attempt cap, only when the Sonnet fallback is opted in."""
    if fallback or os.environ.get("CLO_INTEGRATION_FALLBACK") != "1":
        return None
    try:
        value = float(os.environ.get("CLO_INTEGRATION_ATTEMPT_SECONDS", ""))
    except ValueError:
        return DEFAULT_ATTEMPT_SECONDS
    return value if value > 0 else DEFAULT_ATTEMPT_SECONDS


def _account(usage: dict[str, Any], result: ResultMessage) -> None:
    data = result.usage or {}
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    known = [data[k] for k in keys if isinstance(data.get(k), int)]
    if known:
        usage["input_tokens"] = (usage["input_tokens"] or 0) + sum(known)
    if isinstance(data.get("output_tokens"), int):
        usage["output_tokens"] = (usage["output_tokens"] or 0) + data["output_tokens"]
    if result.total_cost_usd is not None:
        usage["cost_usd"] = (usage["cost_usd"] or 0) + result.total_cost_usd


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
