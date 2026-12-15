"""Render the per-turn trace and the cross-scenario comparison from `traces/*.json`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _load(traces: Path, name: str) -> dict[str, Any]:
    return json.loads((traces / f"{name}.json").read_text())


def _diff_lines(before: str, after: str) -> str:
    old, new = before.splitlines(), after.splitlines()
    changes = [f"-{o.strip()} +{n.strip()}" for o, n in zip(old, new, strict=False) if o != n]
    return "; ".join(changes) if changes else "no change"


def _turns(trace: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in trace["events"] if e["event"] == "turn"]


def _requests_for(trace: dict[str, Any], label: str) -> list[dict[str, Any]]:
    return [r for r in trace["requests"] if r["label"] == label and "session" in r]


def _actions(turn: dict[str, Any]) -> str:
    parts = []
    for item in turn["assistant"]:
        if "tool_use" in item:
            tool_input = item["input"]
            if item["tool_use"] == "Edit":
                parts.append(
                    f"Edit `{tool_input['old_string'].replace(chr(10), ' ')}` -> "
                    f"`{tool_input['new_string'].replace(chr(10), ' ')}`"
                )
            else:
                parts.append(item["tool_use"])
        else:
            parts.append(f"text: {item['text'][:120]}")
    errors = [r["content"][:80] for r in turn["tool_results"] if r["is_error"]]
    if errors:
        parts.append(f"tool errors: {errors}")
    return "; ".join(parts)


def _scenario(trace: dict[str, Any]) -> list[str]:
    lines = [f"## {trace['scenario']}", ""]
    for turn in _turns(trace):
        requests = _requests_for(trace, turn["label"])
        first, last = requests[0], requests[-1]
        lines.append(f"### {turn['label']}")
        lines.append("")
        lines.append(
            f"- conversation {turn['conversation']} (session `{turn['session_id']}`), "
            f"{'new CLI process and conversation' if turn['new_conversation'] else 'same conversation and CLI process'}; "
            f"CLI children of the driver: {turn['process_tree']['bundled CLI children of the driver']}"
        )
        lines.append(
            f"- model requests this turn: {len(requests)}; messages in context at first request: "
            f"{first['n_messages']}, at last: {last['n_messages']}; request bytes (sum): "
            f"{sum(r['bytes']['request'] for r in requests)}; messages bytes at last request: "
            f"{last['bytes']['messages']}"
        )
        flags = last["context_contains"]
        lines.append(
            f"- evidence visible at last request: ceiling objection {flags['ceiling_objection']}, "
            f"rejected steps=200 edit {flags['rejected_edit_steps_200']}, "
            f"cfg direction {flags['cfg_direction']}"
        )
        prompt = turn["prompt"].replace("\n", " | ")
        lines.append(f"- evidence Optimus sent: `{prompt[:700]}`")
        lines.append(f"- model actions: {_actions(turn)}")
        edit = turn["edit"]
        lines.append(
            f"- file on disk after turn: {_diff_lines(edit['surface_before'], edit['surface_after'])}"
        )
        lines.append(f"- hooks fired: {len(turn['hook_calls'])} (denials: {sum(1 for h in turn['hook_calls'] if h.get('allowed') is False)})")
        check = turn.get("check")
        if check:
            lines.append(f"- Check: {'passed' if check['passed'] else 'REJECTED: ' + str(check['objection'])}")
        if "optimus_action" in turn:
            lines.append(f"- Optimus action: {turn['optimus_action']}")
        if "platform" in turn:
            lines.append(f"- platform: {turn['platform']['log']}")
            lines.append(f"- local evaluation: {turn['evaluation']['report']}")
        git = turn.get("git_after_action") or turn["git_after_turn"]
        lines.append(
            f"- Git after: HEAD {git['head']}, commits on branch {len(git['commits_on_branch'])}, "
            f"status {git['status'] or 'clean'}"
        )
        lines.append("")
    final = [e for e in trace["events"] if e["event"] == "final"]
    abandoned = [e for e in trace["events"] if e["event"] == "abandoned"]
    if abandoned:
        lines.append(f"Abandoned: {abandoned[0]['reason']}")
    for event in final:
        lines.append("Final Git (the only durable state):")
        lines.append("")
        lines.append("```")
        lines.extend(event["git"]["log"])
        lines.append("")
        lines.append(event["git"]["head_message"].strip())
        lines.append("```")
        lines.append("")
        lines.append(
            "Transcript files outside Git: "
            + ", ".join(
                f"{t['bytes']} bytes (contains rejected steps=200 edit: "
                f"{t['contains_rejected_edit_steps_200']})"
                for t in event["transcripts"]
            )
        )
        lines.append("")
    return lines


def _comparison(traces: Path) -> list[str]:
    rows = [
        "| scenario | conversations (CLI processes) | turns | Check rejections | hook denials "
        "| platform runs | model requests | message bytes (sum over requests) "
        "| system+tools bytes (sum) | largest request bytes | committed tree |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name in ("run-a", "run-b-lean", "run-b-full", "run-a-hook"):
        trace = _load(traces, name)
        turns = _turns(trace)
        requests = [r for r in trace["requests"] if "session" in r]
        final = [e for e in trace["events"] if e["event"] == "final"][0]
        tree = [line for line in final["git"]["diff_baseline_to_head"].splitlines() if line[:1] in "+-"]
        tree = [line for line in tree if not line.startswith(("+++", "---"))]
        denials = sum(
            1 for t in turns for h in t["hook_calls"] if h.get("allowed") is False
        )
        rows.append(
            f"| {name} | {final['conversations']} | {len(turns)} "
            f"| {sum(1 for t in turns if t.get('check') and not t['check']['passed'])} "
            f"| {denials} "
            f"| {sum(1 for t in turns if 'platform' in t)} | {len(requests)} "
            f"| {sum(r['bytes']['messages'] for r in requests)} "
            f"| {sum(r['bytes']['system'] + r['bytes']['tools'] for r in requests)} "
            f"| {max(r['bytes']['request'] for r in requests)} | `{' '.join(x.strip() for x in tree)}` |"
        )
    return rows


def _lessons(traces: Path) -> list[str]:
    lines = []
    for name in ("run-a", "run-b-lean", "run-b-full", "run-a-hook"):
        final = [e for e in _load(traces, name)["events"] if e["event"] == "final"][0]
        lesson = [
            line for line in final["git"]["head_message"].splitlines() if line.startswith("Lesson")
        ]
        lines.append(f"- {name}: {lesson[0] if lesson else '(none)'}")
    return lines


def _restarts(traces: Path) -> list[str]:
    lines = []
    for name in sorted(p.stem for p in traces.glob("crash-*.json")):
        trace = _load(traces, name)
        if "crash" in trace:
            crash = trace["crash"]
            lines.append(
                f"- {name}: driver SIGKILLed at the first Check pass. Bundled CLI processes "
                f"before kill: {crash['cli_processes_before_kill']}; 3 s after the driver died: "
                f"{crash['cli_processes_after_driver_sigkill_3s']}."
            )
            continue
        error = [e for e in trace["events"] if e["event"] == "restart_error"]
        start = [e for e in trace["events"] if e["event"] == "start"][0]
        status = start["git_at_restart"]["status"] or "clean"
        if error:
            lines.append(
                f"- {name}: FAILED `{error[0]['error_type']}` "
                f"(SDK message: {error[0]['error'].splitlines()[0]}); the CLI run directly says: "
                f"`{error[0]['cli_direct_stderr']}`; worktree status at restart: {status}"
            )
            continue
        turn = _turns(trace)[0]
        request = _requests_for(trace, turn["label"])[-1]
        answer = " ".join(i["text"] for i in turn["assistant"] if "text" in i)
        lines.append(
            f"- {name}: turn completed; messages in model context {request['n_messages']}; "
            f"stub saw: {answer}; worktree status at restart: {status}"
        )
    return lines


def _probes(traces: Path) -> list[str]:
    trace = _load(traces, "probes")
    lines = []
    for turn in _turns(trace):
        requests = _requests_for(trace, turn["label"])
        errors = [r["content"][:160] for r in turn["tool_results"] if r["is_error"]]
        last = requests[-1]
        lines.append(
            f"- {turn['label']} ({turn['note']}): endpoint {last['endpoint']}; "
            f"CLI processes owned by the driver at turn end "
            f"{len(turn['process_tree']['bundled CLI children of the driver'])}; "
            f"messages in context {last['n_messages']}; model requests {len(requests)}; "
            f"tool errors {errors or 'none'}; model actions: {_actions(turn)}; "
            f"bytes per request: system {last['bytes']['system']}, tools {last['bytes']['tools']} "
            f"({len(last['tool_names'])} tools), messages {last['bytes']['messages']}"
        )
    for event in trace["events"]:
        if event["event"] == "disconnect_order_probe":
            lines.append(f"- two clients, {event['order']}: {event['outcome']}")
    return lines


def render_summary(traces: Path) -> str:
    env = json.loads((traces / "environment.json").read_text())
    out = ["# Spike A trace summary", ""]
    out.append(
        f"Generated by `run_spike.py` with claude-agent-sdk {env['claude_agent_sdk']} and bundled "
        f"CLI {env['bundled_cli']}. A scripted stub supplies every model reply; nothing here "
        "measures model quality."
    )
    out.append("")
    out.append("## Comparison")
    out.append("")
    out.extend(_comparison(traces))
    out.append("")
    out.append("Lesson text committed to Git, composed by the stub from only the facts in its request:")
    out.append("")
    out.extend(_lessons(traces))
    out.append("")
    out.append("## Interruption and restart")
    out.append("")
    out.extend(_restarts(traces))
    out.append("")
    out.append("## Mechanics probes")
    out.append("")
    out.extend(_probes(traces))
    out.append("")
    out.append(f"Egress attempts refused by the localhost trap: {env['egress_attempts_refused_by_trap']}")
    out.append("")
    for name in ("run-a", "run-b-lean", "run-b-full", "run-a-hook"):
        out.extend(_scenario(_load(traces, name)))
    return "\n".join(out) + "\n"
