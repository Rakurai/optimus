"""The scripted stand-in for the model.

Each turn's prompt carries `[SP:<case>] {"steps": [...], "tail": "<mode>"}`. The script performs
one tool call per request: each step in `steps`, in order, then the `tail` behavior:

- `stop`: say "done" and end the turn, on every request. The model never calls `StructuredOutput`.
- `valid`: call `StructuredOutput` once with an input that satisfies the schema, then say "done".
- `invalid_forever`: call `StructuredOutput` with an input that violates the schema, on every
  request.
- `invalid_once`: call `StructuredOutput` with an invalid input once, then once with a valid one,
  then say "done".

The script finds its place by counting the tool results that follow the last prompt carrying the
tag, so extra user messages the CLI inserts (a stop-hook reminder, for example) do not move it.
Requests with no tools (the CLI's side calls) get `{}`.
"""

from __future__ import annotations

import json
import re
from typing import Any

Block = dict[str, Any]
HEAD = re.compile(r"\[SP:([a-z0-9_-]+)\] (\{.*\})", re.DOTALL)

VALID_OUTPUT = {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."}
INVALID_OUTPUT = {"score": "high"}


def _prompt_text(message: dict[str, Any]) -> str | None:
    content = message["content"]
    if isinstance(content, str):
        return content
    if any(b.get("type") == "tool_result" for b in content):
        return None
    parts = [b["text"] for b in content if b.get("type") == "text"]
    return "\n".join(parts) if parts else None


def _tool_use(index: int, name: str, tool_input: dict[str, Any]) -> tuple[list[Block], str]:
    block = {"type": "tool_use", "id": f"toolu_sp_{index:05d}", "name": name, "input": tool_input}
    return [block], "tool_use"


def _say(text: str) -> tuple[list[Block], str]:
    return [{"type": "text", "text": text}], "end_turn"


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[Block], str]:
    messages = body["messages"]
    if not body.get("tools"):
        return _say("{}")
    tagged = [
        (i, found)
        for i, m in enumerate(messages)
        if m["role"] == "user" and (text := _prompt_text(m)) and (found := HEAD.search(text))
    ]
    if not tagged:
        return _say("no scripted prompt")
    index, found = tagged[-1]
    script = json.loads(found.group(2))
    steps: list[dict[str, Any]] = script["steps"]
    tail: str = script["tail"]
    results = sum(
        1
        for m in messages[index + 1 :]
        if m["role"] == "user"
        and not isinstance(m["content"], str)
        and any(b.get("type") == "tool_result" for b in m["content"])
    )
    n = len(messages)
    if results < len(steps):
        step = steps[results]
        return _tool_use(n, step["tool"], step["input"])
    after = results - len(steps)
    if tail == "valid" and after == 0:
        return _tool_use(n, "StructuredOutput", VALID_OUTPUT)
    if tail == "invalid_forever":
        return _tool_use(n, "StructuredOutput", INVALID_OUTPUT)
    if tail == "invalid_once" and after == 0:
        return _tool_use(n, "StructuredOutput", INVALID_OUTPUT)
    if tail == "invalid_once" and after == 1:
        return _tool_use(n, "StructuredOutput", VALID_OUTPUT)
    return _say("done")
