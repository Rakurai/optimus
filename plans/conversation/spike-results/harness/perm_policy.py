"""Scripted stand-in for the model in the permissions spike.

The prompt carries the script: `[PERM:<case>] {"steps": [...]}`. Each step is a tool call
(`{"tool": "Edit", "input": {...}}`) or text. A step may set `only_if_prev_error` to run only after
the previous tool result was an error, and `path_from_error` to take `input.file_path` from the
text of that error (`surface file is <path>`), which shows whether a denial reason reached the model.
"""

from __future__ import annotations

import json
import re
from typing import Any

Block = dict[str, Any]
HEAD = re.compile(r"\[PERM:([a-z0-9_-]+)\] (\{.*\})", re.DOTALL)
SURFACE_IN_ERROR = re.compile(r"surface file is (\S+?)[.\s]*$|surface file is (\S+)")


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[Block], str]:
    if not body.get("tools"):
        return [{"type": "text", "text": "{}"}], "end_turn"
    messages = body["messages"]
    prompt_index = None
    script: dict[str, Any] = {}
    for index, message in enumerate(messages):
        if message["role"] != "user":
            continue
        content = message["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        for block in blocks:
            if block.get("type") == "text":
                found = HEAD.search(block["text"])
                if found:
                    prompt_index, script = index, json.loads(found.group(2))
    if prompt_index is None:
        return [{"type": "text", "text": "no script"}], "end_turn"
    steps = script["steps"]
    results: list[dict[str, Any]] = []
    for message in messages[prompt_index + 1 :]:
        if message["role"] == "user" and not isinstance(message["content"], str):
            results.extend(b for b in message["content"] if b.get("type") == "tool_result")
    cursor = 0
    consumed = 0
    previous_error = False
    previous_text = ""
    while cursor < len(steps):
        step = steps[cursor]
        if step.get("only_if_prev_error") and not previous_error:
            cursor += 1
            continue
        if consumed < len(results):
            previous_error = bool(results[consumed].get("is_error"))
            previous_text = _text(results[consumed].get("content"))
            consumed += 1
            cursor += 1
            continue
        if "text" in step:
            return [{"type": "text", "text": step["text"]}], "end_turn"
        tool_input = dict(step["input"])
        if step.get("path_from_error"):
            found = SURFACE_IN_ERROR.search(previous_text)
            if found:
                tool_input["file_path"] = found.group(1) or found.group(2)
        return [
            {
                "type": "tool_use",
                "id": f"toolu_perm_{len(messages):04d}",
                "name": step["tool"],
                "input": tool_input,
            }
        ], "tool_use"
    return [{"type": "text", "text": "done"}], "end_turn"
