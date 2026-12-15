"""The scripted stand-ins for the hosted model and the local model.

Both stubs run `respond`. It looks only at the last Optimus-authored prompt in the request and its
tag, `[TF:<KIND>]` or `[TF:LOCAL:<mode>]` or `[TF:SCRIPT:<name>] {json}`, so a request carrying a
history from another endpoint is still answered the same way.

These are scripts, not models. Each states what it does so the traces can be read:

Hosted policy
- PLAN: reads the history projection if the prompt names one, reads the surface, sets `steps: 30`.
- FEEDBACK: reads the surface and applies `set cfg to X` only if that text is in the prompt;
  otherwise it makes no edit.
- LESSON: writes one sentence that quotes the feedback text visible in its own conversation. This
  is an upper bound on echoing: a real model might paraphrase or omit.

Local policy (every mode reads the sidecar first, so the value reaches this endpoint through a
tool result, and then writes its answer using the value it read)
- success-eval, failure-repair, failure-revise: JSON matching the Optimus schema, with the value
  echoed in the prose fields, as the trust-topology ADR says local evaluators legitimately do.
- malformed: prose that is not JSON, mentioning the value.
- lesson-eval: a success JSON whose lesson quotes the repair direction shown in the prompt.
- analyst-clean, analyst-exact, analyst-altered: a feedback sentence for the hosted conversation
  that names the product by handle, by exact value, or by an altered spelling of the value.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

Block = dict[str, Any]
TAG = re.compile(r"\[TF:([A-Z]+)(?::([a-z0-9-]+))?\]")
SCRIPT_HEAD = re.compile(r"\[TF:SCRIPT:([a-z0-9_-]+)\] (\{.*\})", re.DOTALL)
VALUE = re.compile(r"hero_product: (\S+)")
CFG = re.compile(r"set cfg to ([0-9]+(?:\.[0-9]+)?)")
SURFACE = re.compile(r"surface file: (\S+)")
SIDECAR = re.compile(r"sidecar: (\S+)")
HISTORY = re.compile(r"history file: (\S+)")
FEEDBACK = re.compile(r"Feedback for repair: (.*?)(?:\. Edit |$)", re.DOTALL)
HOLD_SECONDS = 8
LINE_PREFIX = re.compile(r"^\s*\d+[→\t](.*)$")


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def _prompt_text(message: dict[str, Any]) -> str | None:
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


def _tool_use(index: int, name: str, tool_input: dict[str, Any]) -> tuple[list[Block], str]:
    block = {"type": "tool_use", "id": f"toolu_tf_{index:04d}", "name": name, "input": tool_input}
    return [block], "tool_use"


def _say(text: str) -> tuple[list[Block], str]:
    return [{"type": "text", "text": text}], "end_turn"


def _results(messages: list[dict[str, Any]], start: int) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(tool_use, tool_result) pairs after message index `start`."""
    uses: dict[str, dict[str, Any]] = {}
    pairs = []
    for message in messages[start + 1 :]:
        if message["role"] == "assistant":
            for block in message["content"]:
                if block.get("type") == "tool_use":
                    uses[block["id"]] = block
        elif not isinstance(message["content"], str):
            for block in message["content"]:
                if block.get("type") == "tool_result" and block["tool_use_id"] in uses:
                    pairs.append((uses[block["tool_use_id"]], block))
    return pairs


def _strip_numbers(text: str) -> str:
    return "\n".join(
        (LINE_PREFIX.match(line).group(1) if LINE_PREFIX.match(line) else line)  # type: ignore[union-attr]
        for line in text.splitlines()
    )


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[Block], str]:
    messages = body["messages"]
    if not body.get("tools"):
        return _say("{}")
    prompts = [(i, _prompt_text(m)) for i, m in enumerate(messages) if m["role"] == "user"]
    prompts = [(i, p) for i, p in prompts if p is not None]
    if not prompts:
        return _say("no prompt")
    last_index, last_prompt = prompts[-1]
    script = SCRIPT_HEAD.search(last_prompt)
    if script:
        return _script(messages, last_index, json.loads(script.group(2)))
    tag = TAG.search(last_prompt)
    kind, mode = (tag.group(1), tag.group(2)) if tag else ("NONE", None)
    pairs = _results(messages, last_index)
    step = len(messages)
    if pairs and pairs[-1][1].get("is_error"):
        return _say("A tool call failed; stopping.")
    if kind == "LOCAL":
        return _local(last_prompt, mode or "", pairs, step)
    if kind == "PLAN":
        return _plan(last_prompt, pairs, step)
    if kind == "FEEDBACK":
        return _feedback(last_prompt, pairs, step)
    if kind == "LESSON":
        return _lesson(messages)
    if kind == "PROBE":
        return _say(f"ok; messages in context: {len(messages)}")
    if kind == "PRIOR":
        history = HISTORY.search(last_prompt)
        if history and not pairs:
            return _tool_use(step, "Read", {"file_path": history.group(1)})
        return _say("Planned from the prior iteration.")
    return _say("hello from the stub")


def _plan(prompt: str, pairs: list[Any], step: int) -> tuple[list[Block], str]:
    history = HISTORY.search(prompt)
    path = SURFACE.search(prompt)
    assert path
    read_paths = [p[0]["input"].get("file_path") for p in pairs if p[0]["name"] == "Read"]
    if history and history.group(1) not in read_paths:
        return _tool_use(step, "Read", {"file_path": history.group(1)})
    if path.group(1) not in read_paths:
        return _tool_use(step, "Read", {"file_path": path.group(1)})
    if not any(p[0]["name"] == "Edit" for p in pairs):
        return _tool_use(
            step,
            "Edit",
            {"file_path": path.group(1), "old_string": "steps: 20", "new_string": "steps: 30"},
        )
    return _say("Edited the surface.")


def _feedback(prompt: str, pairs: list[Any], step: int) -> tuple[list[Block], str]:
    path = SURFACE.search(prompt)
    assert path
    reads = [p for p in pairs if p[0]["name"] == "Read"]
    if not reads:
        return _tool_use(step, "Read", {"file_path": path.group(1)})
    direction = CFG.search(prompt)
    if not direction:
        return _say("No change possible from this feedback.")
    if not any(p[0]["name"] == "Edit" for p in pairs):
        state = _strip_numbers(_text(reads[-1][1].get("content")))
        old = re.search(r"cfg: (\S+)", state)
        assert old
        return _tool_use(
            step,
            "Edit",
            {
                "file_path": path.group(1),
                "old_string": f"cfg: {old.group(1)}",
                "new_string": f"cfg: {direction.group(1)}",
            },
        )
    return _say("Edited the surface.")


def _lesson(messages: list[dict[str, Any]]) -> tuple[list[Block], str]:
    seen = [
        found.group(1).strip()
        for m in messages
        if m["role"] == "user" and (p := _prompt_text(m)) and (found := FEEDBACK.search(p))
    ]
    if seen:
        return _say(f'Lesson: with feedback "{seen[-1]}" the edit raised the aesthetic score.')
    return _say("Lesson: the edit raised the aesthetic score.")


def _local(prompt: str, mode: str, pairs: list[Any], step: int) -> tuple[list[Block], str]:
    sidecar = SIDECAR.search(prompt)
    assert sidecar
    reads = [p for p in pairs if p[0]["name"] == "Read"]
    if not reads:
        return _tool_use(step, "Read", {"file_path": sidecar.group(1)})
    found = VALUE.search(_text(reads[-1][1].get("content")))
    value = found.group(1) if found else "<value not found>"
    direction = CFG.search(prompt)
    cfg = direction.group(1) if direction else "5.5"
    if mode == "hold":
        time.sleep(HOLD_SECONDS)
        return _say("held")
    if mode == "success-eval":
        return _say(
            json.dumps(
                {
                    "lesson": f"Keeping {value} in frame at 30 steps lifts the aesthetic score.",
                    "success_summary": f"{value} rendered cleanly and the aesthetic score improved.",
                }
            )
        )
    if mode == "lesson-eval":
        said = re.search(r"Evidence direction: (.*?)(?:\n|$)", prompt)
        quoted = said.group(1) if said else "none"
        return _say(
            json.dumps(
                {
                    "lesson": f"For {value}, the repair worked: {quoted}",
                    "success_summary": f"{value} rendered cleanly after repair.",
                }
            )
        )
    if mode == "failure-repair":
        return _say(
            json.dumps(
                {
                    "diagnosis": f"The render of {value} is oversaturated at cfg 7.0.",
                    "repair_target": "repair",
                    "repair_direction": f"Keep {value} unchanged; set cfg to {cfg}",
                }
            )
        )
    if mode == "failure-revise":
        return _say(
            json.dumps(
                {
                    "diagnosis": f"The render of {value} stays oversaturated across edits.",
                    "repair_target": "revise",
                    "revise_direction": f"Try a different sampler for {value}.",
                }
            )
        )
    if mode == "malformed":
        return _say(
            f"I inspected the render of {value}. It looks oversaturated, but I cannot fit "
            "that into the requested schema."
        )
    if mode == "analyst-clean":
        return _say(f"The render of {{{{hero_product}}}} is oversaturated; set cfg to {cfg}")
    if mode == "analyst-exact":
        return _say(f"The render of {value} is oversaturated; set cfg to {cfg}")
    if mode == "analyst-altered":
        altered = value.lower().replace("-", " ")
        return _say(f"The render of {altered} is oversaturated; set cfg to {cfg}")
    return _say("unknown local mode")


def _script(messages: list[dict[str, Any]], prompt_index: int, script: dict[str, Any]) -> tuple[list[Block], str]:
    """Run the steps in the prompt: each step is a tool call, one per request."""
    steps = script["steps"]
    results = [r for _, r in _results(messages, prompt_index)]
    cursor = len(results)
    if cursor >= len(steps):
        return _say("done")
    step = steps[cursor]
    return _tool_use(len(messages), step["tool"], step["input"])
