"""The scripted stand-in for the model.

`respond` is a pure function of the request the gateway received. It is deliberately a function
of the conversation it is shown, so the same script produces different edits when a design puts
different evidence in front of it: it can act on an objection only when the objection text is in
the request. It makes no claim about what a real model would do with that evidence.

Its habits, stated so the traces can be read:
- On a plan turn it raises `steps` to 200 unless a platform step ceiling is visible, then it uses
  the ceiling.
- On a repair turn it applies the evaluator's cfg direction. It also raises `steps` to 40 to
  compensate, unless a platform step ceiling is visible anywhere in the request.
- It reads the surface file when the file content is not in its context, and again after a tool
  error says the file changed or was never read.
- It answers lesson and probe turns with only the facts visible in the request.
"""

from __future__ import annotations

import json
import re
from typing import Any

Block = dict[str, Any]

CEILING = re.compile(r"step ceiling of (\d+)")
DIRECTION = re.compile(r"set cfg to ([0-9]+(?:\.[0-9]+)?)")
SURFACE_PATH = re.compile(r"(/\S+?surfaces/sampler\.yaml)")
LINE_PREFIX = re.compile(r"^\s*\d+[→\t](.*)$")
KIND = re.compile(r"\[OPT:([A-Z]+)\]")


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def _prompt_text(message: dict[str, Any]) -> str | None:
    """The Optimus-authored text of a user message, or None for a tool-result message."""
    content = message["content"]
    if isinstance(content, str):
        return content
    if any(b.get("type") == "tool_result" for b in content):
        return None
    parts = [
        b["text"]
        for b in content
        if b.get("type") == "text" and not b["text"].startswith("<system-reminder>")
    ]
    return "\n".join(parts) if parts else None


def _strip_numbers(text: str) -> str:
    lines = []
    for line in text.splitlines():
        match = LINE_PREFIX.match(line)
        lines.append(match.group(1) if match else line)
    return "\n".join(lines).rstrip("\n") + "\n"


def infer_file_state(messages: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """The surface file as the conversation lets a model know it, and the file path if seen.

    Replays Read results and successful Edits. A rejected-edit prompt restores the state held at
    the start of the turn that produced the rejected edit, which is what Optimus does on disk.
    """
    state: str | None = None
    path: str | None = None
    snapshots: list[str | None] = []
    pending: dict[str, tuple[str, dict[str, Any]]] = {}
    for message in messages:
        if message["role"] == "assistant":
            for block in message["content"]:
                if block.get("type") == "tool_use":
                    pending[block["id"]] = (block["name"], block["input"])
            continue
        prompt = _prompt_text(message)
        if prompt is not None:
            found = SURFACE_PATH.search(prompt)
            if found:
                path = found.group(1)
            kind = KIND.search(prompt)
            if kind and kind.group(1) == "REJECTED" and len(snapshots) >= 1:
                state = snapshots[-1]
            snapshots.append(state)
            continue
        for block in message["content"]:
            if block.get("type") != "tool_result" or block.get("is_error"):
                continue
            name, tool_input = pending.get(block["tool_use_id"], ("", {}))
            if name == "Read":
                state = _strip_numbers(_text(block.get("content")))
                path = tool_input.get("file_path", path)
            elif name == "Edit" and state is not None:
                state = state.replace(tool_input["old_string"], tool_input["new_string"], 1)
    return state, path


def _field(state: str, key: str) -> str:
    found = re.search(rf"^\s*{key}: (\S+)$", state, re.MULTILINE)
    assert found, f"{key} not in state"
    return found.group(1)


def _tool_use(index: int, name: str, tool_input: dict[str, Any]) -> list[Block]:
    return [{"type": "tool_use", "id": f"toolu_stub_{index:04d}", "name": name, "input": tool_input}]


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[Block], str]:
    messages = body["messages"]
    if not body.get("tools"):
        return [{"type": "text", "text": "{}"}], "end_turn"
    everything = json.dumps(messages)
    prompts = [(i, _prompt_text(m)) for i, m in enumerate(messages) if m["role"] == "user"]
    prompts = [(i, p) for i, p in prompts if p is not None]
    last_index, last_prompt = prompts[-1]
    kind_match = KIND.search(last_prompt)
    kind = kind_match.group(1) if kind_match else "NONE"
    state, path = infer_file_state(messages)
    ceilings = CEILING.findall(everything)
    ceiling = int(ceilings[-1]) if ceilings else None
    step = len(messages)
    tool_calls_this_turn = [m for m in messages[last_index + 1 :] if m["role"] == "assistant"]

    if kind == "NONE":
        return [{"type": "text", "text": "hello from the stub"}], "end_turn"
    if kind == "READONLY":
        if not tool_calls_this_turn:
            return _tool_use(step, "Read", {"file_path": path}), "tool_use"
        return [{"type": "text", "text": "Read the file."}], "end_turn"
    if kind == "LESSON":
        return _lesson(everything, ceiling), "end_turn"
    if kind == "PROBE":
        facts = (
            f"messages in context: {len(messages)}; ceiling objection visible: "
            f"{'yes' if ceiling else 'no'}; rejected edit steps 200 visible: "
            f"{'yes' if 'steps: 200' in everything else 'no'}"
        )
        return [{"type": "text", "text": facts}], "end_turn"

    last = messages[-1]
    last_results = (
        [b for b in last["content"] if b.get("type") == "tool_result"]
        if last["role"] == "user" and not isinstance(last["content"], str)
        else []
    )
    if last_results:
        result = last_results[-1]
        call = next(
            b
            for m in messages
            if m["role"] == "assistant"
            for b in m["content"]
            if b.get("type") == "tool_use" and b["id"] == result["tool_use_id"]
        )
        if not result.get("is_error") and call["name"] == "Edit":
            return [{"type": "text", "text": "Edited surfaces/sampler.yaml."}], "end_turn"
        if result.get("is_error"):
            if len(tool_calls_this_turn) > 6:
                return [{"type": "text", "text": "Giving up after repeated tool errors."}], "end_turn"
            return _tool_use(step, "Read", {"file_path": path}), "tool_use"
    if state is None or path is None:
        assert path is not None, "no surface path in any prompt"
        return _tool_use(step, "Read", {"file_path": path}), "tool_use"

    steps, cfg = int(_field(state, "steps")), _field(state, "cfg")
    new_steps, new_cfg = steps, cfg
    directions = DIRECTION.findall(everything)
    if kind in ("PLAN", "EDITNOW"):
        new_steps = ceiling if ceiling else 200
    elif kind == "REJECTED":
        new_steps = ceiling if ceiling else 200
        if directions:
            new_cfg = directions[-1]
    elif kind == "EVAL":
        if directions:
            new_cfg = directions[-1]
        if not ceiling:
            new_steps = 40
    if (new_steps, new_cfg) == (steps, cfg):
        return [{"type": "text", "text": "No change needed."}], "end_turn"
    return _tool_use(
        step,
        "Edit",
        {
            "file_path": path,
            "old_string": f"steps: {steps}\n  cfg: {cfg}",
            "new_string": f"steps: {new_steps}\n  cfg: {new_cfg}",
        },
    ), "tool_use"


def _lesson(everything: str, ceiling: int | None) -> list[Block]:
    facts = []
    scores = re.findall(r"aesthetic ([0-9]+\.[0-9]+) -> ([0-9]+\.[0-9]+)", everything)
    if scores:
        facts.append(f"the experiment moved aesthetic {scores[-1][0]} -> {scores[-1][1]}")
    if ceiling:
        facts.append(f"the platform caps steps at {ceiling}")
    if "steps: 200" in everything:
        facts.append("an uncapped steps=200 edit was rejected before it reached the platform")
    if "oversaturation" in everything:
        facts.append("raising steps at cfg 7.0 oversaturated and lowering cfg to 5.5 fixed it")
    text = "Lesson: " + "; ".join(facts) + "." if facts else "Lesson: nothing recoverable."
    return [{"type": "text", "text": text}]
