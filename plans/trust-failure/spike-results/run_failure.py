"""One command that reproduces spike B offline: `uv run python run_failure.py`.

Runs the real bundled CLI through the SDK against a scripted gateway that fails on demand. Parts:
`faults` (one failure kind per case), `caps` (Check retry caps 0 and 1 and a reference cap of 2),
`workload` (the whole workload with the network besides the gateway refused, dropped, held silent
or absent). `--part PART` limits the run and `--only ID[,ID]` limits cases. Each case writes
`traces/failure/<case>.json` as it finishes; `traces/failure/summary.md` is rebuilt at the end.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from claude_agent_sdk import __version__ as SDK_VERSION
from claude_agent_sdk._cli_version import __cli_version__ as CLI_VERSION

from harness import failure_runner as fr

HERE = Path(__file__).resolve().parent
OUT = HERE / "traces" / "failure"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"score": {"type": "number"}, "lesson": {"type": "string"}},
        "required": ["score", "lesson"],
    },
}


def status(code: int, error_type: str, count: int | None = None, headers: dict[str, str] | None = None) -> dict[str, Any]:
    return {"kind": "status", "code": code, "error_type": error_type, "count": count, "headers": headers or {}}


def fault_cases() -> dict[str, dict[str, Any]]:
    timeout8 = {"API_TIMEOUT_MS": "8000"}
    return {
        "rate-limit-429-always": {"faults": [status(429, "rate_limit_error", None, {"retry-after": "1"})], "wall_s": 420},
        "rate-limit-429-once": {"faults": [status(429, "rate_limit_error", 1, {"retry-after": "1"})]},
        "unavailable-503-always": {"faults": [status(503, "api_error")], "wall_s": 420},
        "unavailable-503-once": {"faults": [status(503, "api_error", 1)]},
        "overloaded-529-always": {"faults": [status(529, "overloaded_error")], "wall_s": 420},
        "auth-401-always": {"faults": [status(401, "authentication_error")], "wall_s": 420},
        "invalid-400-always": {"faults": [status(400, "invalid_request_error")], "wall_s": 60},
        "stall-default-timeout": {"faults": [{"kind": "stall", "seconds": 300}], "wall_s": 60},
        "stall-api-timeout-8s": {"faults": [{"kind": "stall", "seconds": 120, "count": None}], "env_extra": timeout8, "wall_s": 420},
        "stall-stream-api-timeout-8s": {"faults": [{"kind": "stall_stream", "seconds": 120, "count": None}], "env_extra": timeout8, "wall_s": 200},
        "cut-stream-always": {"faults": [{"kind": "cut_stream", "count": None}], "wall_s": 90},
        "cut-stream-once": {"faults": [{"kind": "cut_stream", "count": 1}]},
        "cancel-task-during-stall": {"faults": [{"kind": "stall", "seconds": 120}], "cancel_after": 6, "wall_s": 30},
        "interrupt-during-stall": {"faults": [{"kind": "stall", "seconds": 120}], "interrupt_after": 6, "wall_s": 45},
        "stop-before-editing": {"faults": [], "steps": []},
        "edit-bad-input": {"faults": [], "steps": "bad-input"},
        "edit-string-not-found": {"faults": [], "steps": "not-found"},
        "structured-output-not-json": {"faults": [], "steps": [], "output_format": SCHEMA, "wall_s": 20},
    }


def cap_cases() -> dict[str, dict[str, Any]]:
    return {
        "cap0-compliant": {"cap": 0, "stubborn": False},
        "cap1-compliant": {"cap": 1, "stubborn": False},
        "cap0-stubborn": {"cap": 0, "stubborn": True},
        "cap1-stubborn": {"cap": 1, "stubborn": True},
        "cap2-stubborn": {"cap": 2, "stubborn": True},
    }


def workload_cases() -> dict[str, dict[str, Any]]:
    return {
        "workload-refuse-flags-on": {"net_mode": "refuse", "flags_on": True},
        "workload-drop-flags-on": {"net_mode": "drop", "flags_on": True},
        "workload-blackhole-flags-on": {"net_mode": "blackhole", "flags_on": True},
        "workload-deadproxy-flags-on": {"net_mode": "dead", "flags_on": True},
        "workload-drop-flags-off": {"net_mode": "drop", "flags_on": False},
        "workload-blackhole-flags-off": {"net_mode": "blackhole", "flags_on": False},
    }


def normalizer(work: Path) -> Any:
    ids: dict[str, str] = {}

    def fix(text: str) -> str:
        text = text.replace(str(work), "<WORK>").replace(str(HERE), "<SPIKE>")
        text = re.sub(r"/private(?=<WORK>)", "", text)
        text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", text)
        text = UUID.sub(lambda m: ids.setdefault(m.group(0), f"<ID-{len(ids) + 1}>"), text)
        text = re.sub(r"\b[0-9a-f]{7}\b(?= (?:exp-001|baseline))", "<SHA>", text)
        text = re.sub(r"\b[0-9a-f]{7}\b", "<SHA>", text) if re.fullmatch(r"[0-9a-f]{7}", text) else text
        return text

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return fix(value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {fix(k) if isinstance(k, str) else k: walk(v) for k, v in value.items()}
        return value

    return walk


async def run_all(args: argparse.Namespace) -> None:
    work = Path(tempfile.mkdtemp(prefix="trust-failure-b-")).resolve()
    norm = normalizer(work)
    OUT.mkdir(parents=True, exist_ok=True)
    only = set(filter(None, args.only.split(",")))
    plan: list[tuple[str, str, dict[str, Any]]] = []
    if args.part in ("faults", "all"):
        plan += [("faults", k, v) for k, v in fault_cases().items()]
    if args.part in ("caps", "all"):
        plan += [("caps", k, v) for k, v in cap_cases().items()]
    if args.part in ("workload", "all"):
        plan += [("workload", k, v) for k, v in workload_cases().items()]
    for part, case, spec in plan:
        if only and case not in only:
            continue
        print(f"running {case}", flush=True)
        if part == "faults":
            record = await run_fault_case(work, case, dict(spec))
        elif part == "caps":
            record = await fr.cap_case(work, case, **spec)
        else:
            record = await fr.workload_case(work, case, **spec)
        record["part"] = part
        (OUT / f"{case}.json").write_text(json.dumps(norm(record), indent=2, default=str) + "\n")
    env = {"claude_agent_sdk": SDK_VERSION, "bundled_cli": CLI_VERSION}
    (OUT / "environment.json").write_text(json.dumps(env, indent=2) + "\n")
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {OUT}", flush=True)


async def run_fault_case(work: Path, case: str, spec: dict[str, Any]) -> dict[str, Any]:
    steps = spec.pop("steps", None)
    if isinstance(steps, str):
        surface = str(work / case / "repo" / ".clo-worktrees" / "exp" / fr.wl.SURFACE)
        if steps == "bad-input":
            steps = [fr.read_step(surface), {"tool": "Edit", "input": {"file_path": surface, "old_string": "steps: 20"}}]
        else:
            steps = [fr.read_step(surface), fr.edit_step(surface, "steps: 99", "steps: 28")]
    return await fr.single_turn_case(work, case, steps=steps, **spec)


def allow_list_environment() -> None:
    """Keep only a small allow-list in this process, as spike A's driver does.

    The SDK merges the process environment into the CLI's, and the CLI refuses to start when it
    sees the variables an enclosing Claude Code session sets.
    """
    keep = {k: os.environ[k] for k in ("PATH", "TMPDIR") if k in os.environ}
    os.environ.clear()
    os.environ.update(keep | {"LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"})


def main() -> None:
    allow_list_environment()
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", default="all", choices=["faults", "caps", "workload", "all"])
    parser.add_argument("--only", default="")
    asyncio.run(run_all(parser.parse_args()))


if __name__ == "__main__":
    main()
