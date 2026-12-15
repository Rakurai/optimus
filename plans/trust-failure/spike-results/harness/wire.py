"""What each stub endpoint received: counts, where the value appeared, and which prompts arrived."""

from __future__ import annotations

import json
from typing import Any

from harness import scans


def locate(body: dict[str, Any], needle_check: Any) -> list[str]:
    """Positions in a Messages request where the detector fires, as readable paths."""
    where: list[str] = []
    system = body.get("system")
    if system is not None and needle_check(json.dumps(system)):
        where.append("system")
    for index, message in enumerate(body.get("messages", [])):
        content = message["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                part = "text"
            elif kind == "tool_use":
                part = "tool_use input"
            elif kind == "tool_result":
                part = "tool_result"
            else:
                part = str(kind)
            if needle_check(json.dumps(block)):
                where.append(f"messages[{index}] {message['role']} {part}")
    return where


def summarize_endpoint(requests: list[dict[str, Any]]) -> dict[str, Any]:
    messages = [r for r in requests if r["kind"] == "messages"]
    exact_requests, altered_requests, partial_requests = [], [], []
    positions: dict[str, int] = {}
    keys = sorted({r["headers"].get("x-api-key", "<none>") for r in requests})
    for entry in requests:
        text = json.dumps({"headers": entry["headers"], "body": entry["body"]})
        found = scans.detect_text(text)
        if found["exact"]:
            exact_requests.append(entry["seq"])
        elif found["normalized"]:
            altered_requests.append(entry["seq"])
        elif found["fragment"]:
            partial_requests.append(entry["seq"])
        if found["fragment"]:
            for where in locate(
                entry["body"],
                lambda t: scans.detect_text(t)["fragment"],
            ):
                positions[where] = positions.get(where, 0) + 1
    return {
        "requests": len(requests),
        "messages_requests": len(messages),
        "other_requests": sorted({r["kind"] for r in requests if r["kind"] != "messages"}),
        "requests_with_exact_value": len(exact_requests),
        "requests_with_altered_value_only": len(altered_requests),
        "requests_with_partial_value_only": len(partial_requests),
        "where_value_appears": dict(sorted(positions.items())),
        "api_keys_seen": keys,
        "largest_request_bytes": max((len(json.dumps(r["body"])) for r in requests), default=0),
    }


def prompts_received(requests: list[dict[str, Any]]) -> list[str]:
    """The Optimus-authored prompts, in order, as the last user text block of each new turn."""
    seen: list[str] = []
    for entry in requests:
        if entry["kind"] != "messages" or not entry["body"].get("tools"):
            continue
        for message in entry["body"]["messages"]:
            content = message["content"]
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
            if message["role"] != "user" or any(b.get("type") == "tool_result" for b in blocks):
                continue
            for block in blocks:
                text = block.get("text", "")
                if block.get("type") == "text" and text.startswith("[TF:") and text not in seen:
                    seen.append(text)
    return seen


def provenance_check(record: dict[str, Any], hosted: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Whether each prompt the driver composed for the hosted conversation reached the hosted stub."""
    received = prompts_received(hosted)
    rows = []
    for prompt in record["hosted_prompts"]:
        text = "".join(s["text"] for s in prompt["segments"])
        rows.append(
            {
                "label": prompt["label"],
                "composed_by": sorted({s["party"] for s in prompt["segments"]}),
                "reached_hosted_endpoint_verbatim": text in received,
                "bytes": len(text.encode()),
                "value_exact_in_prompt": scans.detect_text(text)["exact"],
                "value_altered_in_prompt": scans.detect_text(text)["normalized"]
                and not scans.detect_text(text)["exact"],
                "value_partial_in_prompt": scans.detect_text(text)["fragment"]
                and not scans.detect_text(text)["normalized"],
            }
        )
    return rows
