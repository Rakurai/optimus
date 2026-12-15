"""One command that reproduces spike A offline: `uv run python run_spike.py`.

The orchestrator hosts the scripted stub gateway and the egress trap, starts one driver process
per scenario (the driver owns the SDK client and the CLI children), and merges the driver's
events with the gateway's recorded requests into `traces/`.
"""

from __future__ import annotations

import json
from collections import Counter
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import __version__ as SDK_VERSION
from claude_agent_sdk._cli_version import __cli_version__ as CLI_VERSION

from harness.model_policy import respond
from harness.stub_gateway import EgressTrap, StubGateway

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces"
BUNDLED = "_bundled/claude"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class Run:
    def __init__(
        self, work: Path, gateway: StubGateway, local: StubGateway, trap: EgressTrap
    ) -> None:
        self.local = local
        self.work = work
        self.gateway = gateway
        self.trap = trap
        self.summaries: dict[str, dict[str, Any]] = {}

    def env(self) -> dict[str, str]:
        return {
            "PATH": os.environ["PATH"],
            "LANG": "en_US.UTF-8",
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def command(self, scenario: str, base: Path, events: Path, *extra: str) -> list[str]:
        return [
            sys.executable,
            "-m",
            "harness.driver",
            scenario,
            "--work",
            str(base),
            "--gateway",
            self.gateway.url,
            "--gateway-local",
            self.local.url,
            "--proxy",
            self.trap.url,
            "--events",
            str(events),
            "--config-dir",
            str(base / "config"),
            "--home",
            str(base / "home"),
            *extra,
        ]

    def prepare(self, name: str) -> Path:
        base = self.work / name
        (base / "config").mkdir(parents=True)
        (base / "home").mkdir()
        return base

    def drive(self, label: str, scenario: str, base: Path, *extra: str) -> list[dict[str, Any]]:
        events = base / f"{label}.events.jsonl"
        before = len(self.gateway.requests)
        done = subprocess.run(
            self.command(scenario, base, events, *extra),
            cwd=HERE,
            env=self.env(),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode != 0:
            raise RuntimeError(f"driver {label} failed:\n{done.stdout}\n{done.stderr}")
        return self.collect(label, events, before)

    def collect(self, label: str, events: Path, before: int) -> list[dict[str, Any]]:
        parsed = [json.loads(line) for line in events.read_text().splitlines()] if events.exists() else []
        requests = [r for r in self.gateway.requests[before:] if r["kind"] != "unlabelled"]
        self.summaries[label] = {"events": parsed, "requests": requests}
        return parsed

    def crash(self, label: str, scenario: str, base: Path) -> dict[str, Any]:
        events = base / f"{label}.events.jsonl"
        before = len(self.gateway.requests)
        process = subprocess.Popen(
            self.command(scenario, base, events),
            cwd=HERE,
            env=self.env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        marker = base / "checkpoint"
        deadline = time.time() + 120
        while not marker.exists():
            if process.poll() is not None or time.time() > deadline:
                raise RuntimeError(f"crash driver did not reach its checkpoint:\n{process.communicate()}")
            time.sleep(0.2)
        session_id = marker.read_text()
        alive_before = self.claude_processes(base)
        os.kill(process.pid, signal.SIGKILL)
        process.wait()
        time.sleep(3)
        alive_after = self.claude_processes(base)
        for pid in alive_after:
            os.kill(pid, signal.SIGKILL)
        self.collect(label, events, before)
        return {
            "session_id": session_id,
            "cli_processes_before_kill": len(alive_before),
            "cli_processes_after_driver_sigkill_3s": len(alive_after),
            "orphans_killed_by_orchestrator": len(alive_after),
        }

    def claude_processes(self, base: Path) -> list[int]:
        out = subprocess.run(
            ["ps", "-A", "-o", "pid=,command="], capture_output=True, text=True, check=True
        ).stdout
        pids = []
        for line in out.splitlines():
            pid, _, command = line.strip().partition(" ")
            if BUNDLED in command and int(pid) != os.getpid():
                pids.append(int(pid))
        return pids


def block_summary(block: dict[str, Any]) -> dict[str, Any]:
    kind = block.get("type")
    if kind == "text":
        text = block["text"]
        return {"text": text if len(text) < 600 else text[:600] + "...[truncated]"}
    if kind == "tool_use":
        return {"tool_use": block["name"], "input": block["input"]}
    if kind == "tool_result":
        content = block.get("content")
        if isinstance(content, list):
            content = "\n".join(b.get("text", "") for b in content)
        return {"tool_result": str(content)[:300], "is_error": bool(block.get("is_error"))}
    return {"type": kind}


def message_summary(message: dict[str, Any]) -> dict[str, Any]:
    content = message["content"]
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    kept = [
        block_summary(b)
        for b in blocks
        if not (b.get("type") == "text" and b["text"].startswith("<system-reminder>"))
    ]
    return {"role": message["role"], "blocks": kept}


def summarize_requests(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, int] = {}
    out = []
    for entry in entries:
        if entry["kind"] != "messages":
            out.append({"seq": entry["seq"], "label": entry["label"], "kind": entry["kind"]})
            continue
        body = entry["body"]
        match = re.search(r"session_([0-9a-f-]+)", body.get("metadata", {}).get("user_id", ""))
        session = match.group(1) if match else "unknown"
        messages = body["messages"]
        previous = seen.get(session, 0)
        seen[session] = len(messages)
        text = json.dumps(messages)
        out.append(
            {
                "seq": entry["seq"],
                "endpoint": entry.get("endpoint", "frontier"),
                "label": entry["label"],
                "session": session,
                "model": body.get("model"),
                "n_messages": len(messages),
                "new_messages": [message_summary(m) for m in messages[previous:]],
                "bytes": {
                    "request": len(json.dumps(body)),
                    "messages": len(text),
                    "system": len(json.dumps(body.get("system"))),
                    "tools": len(json.dumps(body.get("tools"))),
                },
                "tool_names": [t["name"] for t in body.get("tools", [])],
                "context_contains": {
                    "ceiling_objection": "step ceiling of 30" in text,
                    "rejected_edit_steps_200": "steps: 200" in text,
                    "cfg_direction": "set cfg to 5.5" in text,
                },
                "reply": [block_summary(b) for b in entry["reply"]["content"]],
                "stop_reason": entry["reply"]["stop_reason"],
            }
        )
    return out


def normalizer(work: Path) -> Any:
    sessions: dict[str, str] = {}
    prefixes = {str(work), str(work.resolve()), "/private" + str(work.resolve())}

    def apply(value: Any) -> Any:
        text = json.dumps(value, indent=1, sort_keys=False)
        for prefix in sorted(prefixes, key=len, reverse=True):
            text = text.replace(prefix, "<WORK>")
        text = re.sub(r"spike-a-[A-Za-z0-9_-]{8}", "spike-a-XXXXXXXX", text)
        for found in UUID.findall(text):
            sessions.setdefault(found, f"S{len(sessions) + 1}")
        text = UUID.sub(lambda m: sessions[m.group(0)], text)
        return json.loads(text)

    return apply


def strip_volatile(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned = []
    for event in events:
        event = {k: v for k, v in event.items() if k != "t"}
        driver = event.pop("driver_pid", None)
        event.pop("orchestrator_pid", None)
        children = event.pop("cli_children", None)
        if children is not None:
            event["process_tree"] = {
                "orchestrator (stub gateway, egress trap)": "1 process",
                "driver (owns the ClaudeSDKClient)": "1 process",
                "bundled CLI children of the driver": [c["command"] for c in children],
            }
        if driver is not None:
            event["driver_owns_client"] = True
        cleaned.append(event)
    return cleaned


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1) + "\n")


def build_trace(run: Run, label: str, normalize: Any, extra: dict[str, Any] | None = None) -> None:
    data = run.summaries[label]
    requests = summarize_requests(data["requests"])
    trace = {
        "scenario": label,
        **(extra or {}),
        "events": strip_volatile(data["events"]),
        "requests": requests,
    }
    write_json(TRACES / f"{label}.json", normalize(trace))


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="spike-a-")).resolve()
    if TRACES.exists():
        shutil.rmtree(TRACES)
    gateway = StubGateway(respond)
    trap = EgressTrap()
    local = StubGateway(respond, name="local", log=gateway.requests)
    gateway.start()
    local.start()
    trap.start()
    run = Run(work, gateway, local, trap)
    normalize = normalizer(work)
    extras: dict[str, dict[str, Any]] = {}
    try:
        for name in ("a", "b-lean", "b-full", "a-hook"):
            base = run.prepare(f"run-{name}")
            run.drive(f"run-{name}", f"run-{name}", base)
        base = run.prepare("probes")
        run.drive("probes", "probes", base)
        for name in ("a", "b-lean"):
            base = run.prepare(f"crash-{name}")
            crash = run.crash(f"crash-{name}", f"crash-{name}", base)
            extras[f"crash-{name}"] = {"crash": crash}
            if name == "a":
                for mode in (
                    "resume-same-cwd",
                    "continue-same-cwd",
                    "continue-new-cwd",
                    "resume-fresh-checkout",
                ):
                    run.drive(f"crash-a--{mode}", mode, base, "--session-id", crash["session_id"])
            run.drive(f"crash-{name}--fresh-experiment", "fresh-experiment", base)
    finally:
        gateway.stop()
        local.stop()
        trap.stop()
    for label in run.summaries:
        build_trace(run, label, normalize, extras.get(label))
    write_json(
        TRACES / "environment.json",
        {
            "claude_agent_sdk": SDK_VERSION,
            "bundled_cli": CLI_VERSION,
            "python": sys.version.split()[0],
            "gateway": "scripted stub on 127.0.0.1 (Messages protocol, streaming)",
            "egress_attempts_refused_by_trap": dict(Counter(trap.attempts)),
            "requests_to_stub_total": len(gateway.requests),
        },
    )
    from harness.render import render_summary  # noqa

    (TRACES / "summary.md").write_text(render_summary(TRACES))
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {TRACES}")


if __name__ == "__main__":
    main()
