"""One command that reproduces spike A offline: `uv run python run_trust.py`.

The orchestrator hosts two scripted stub endpoints (hosted and local) and the egress trap, starts
one driver process with an allow-listed environment, and merges the driver's records with what each
stub received into `traces/`. A second part runs the TLS interception probe (item 8) against the
bundled CLI directly. Options: `--only ID[,ID]` limits the scripted cases; `--skip-tls` skips item 8.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from claude_agent_sdk import __version__ as SDK_VERSION
from claude_agent_sdk._cli_version import __cli_version__ as CLI_VERSION

from harness import fixture as fx
from harness import exception_probe, policies, render, tls_probe, wire
from harness.stub_gateway import EgressTrap, StubGateway

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def driver_env() -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "LANG": "en_US.UTF-8",
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def normalizer(work: Path) -> Any:
    session_ids: dict[str, str] = {}

    def fix(text: str) -> str:
        text = text.replace(str(work), "<WORK>").replace(str(HERE), "<SPIKE>")
        text = re.sub(r"/private(?=<WORK>)", "", text)
        text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", text)

        def uuid(match: re.Match[str]) -> str:
            return session_ids.setdefault(match.group(0), f"<SESSION-{len(session_ids) + 1}>")

        text = UUID.sub(uuid, text)
        text = re.sub(r"\b[0-9a-f]{7}\b(?= (?:exp-001|baseline))", "<SHA>", text)
        text = re.sub(r"t=\d{13}", "t=<MS>", text)
        text = re.sub(r"\.backup\.\d{13}", ".backup.<MS>", text)
        text = re.sub(r"\b[0-9a-f]{64}\b", "<HEX64>", text)
        text = re.sub(r"sdk-[A-Za-z0-9]{16}", "sdk-<ID>", text)
        text = re.sub(r'"(?:sessionId|session_id)\\?":\\?"<SESSION-\d+>', '"session":"<SESSION>', text)
        text = re.sub(r"-(?:private-)?var-folders-[A-Za-z0-9-]+?-T-trust-failure-[a-z0-9_]+-driver", "<WORKSLUG>", text)
        text = re.sub(r"toolu_[a-z]+_\d{4}", "toolu_<N>", text)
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


def run_driver(work: Path, hosted: StubGateway, local: StubGateway, trap: EgressTrap, extra: list[str]) -> Path:
    events = work / "events.jsonl"
    done = subprocess.run(
        [
            sys.executable, "-m", "harness.driver", "--work", str(work / "driver"),
            "--hosted", hosted.url, "--local", local.url, "--proxy", trap.url,
            "--events", str(events), *extra,
        ],
        cwd=HERE,
        env=driver_env(),
        capture_output=True,
        text=True,
        timeout=3000,
        check=False,
    )
    (work / "driver.stdout").write_text(done.stdout)
    (work / "driver.stderr").write_text(done.stderr)
    if done.returncode != 0:
        raise RuntimeError(f"driver failed:\n{done.stdout}\n{done.stderr[-4000:]}")
    return events


def by_case(requests: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in requests:
        grouped.setdefault(entry["label"].split("|")[0], []).append(entry)
    return grouped


def merge(records: list[dict[str, Any]], requests: list[dict[str, Any]], trap: EgressTrap) -> list[dict[str, Any]]:
    grouped = by_case(requests)
    merged = []
    for record in records:
        mine = grouped.get(record["case"], [])
        hosted = [r for r in mine if r["endpoint"] == "hosted"]
        local = [r for r in mine if r["endpoint"] == "local"]
        record["wire"] = {
            "hosted_endpoint": wire.summarize_endpoint(hosted),
            "local_endpoint": wire.summarize_endpoint(local),
        }
        if "hosted_prompts" in record:
            record["provenance_check"] = wire.provenance_check(record, hosted)
        window = [
            line for t, line in trap.timed if record["started"] <= t <= record["ended"]
        ]
        for key in ("started", "ended"):
            record.pop(key, None)
        record["egress_attempts"] = sorted(set(window))
        record["egress_attempt_count"] = len(window)
        merged.append(record)
    return merged


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--part", default="all", choices=["cases", "probes", "all"])
    parser.add_argument("--skip-tls", action="store_true")
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="trust-failure-")).resolve()
    hosted = StubGateway(policies.respond, name="hosted")
    local = StubGateway(policies.respond, name="local", log=hosted.requests)
    trap = EgressTrap()
    for server in (hosted, local, trap):
        server.start()
    out: dict[str, Any] = {}
    try:
        extra = ["--part", args.part] + (["--only", args.only] if args.only else [])
        events = run_driver(work, hosted, local, trap, extra)
        records = [json.loads(line) for line in events.read_text().splitlines()]
        merged = merge(records, hosted.requests, trap)
        out["records"] = merged
        out["totals"] = {
            "hosted_endpoint_requests": sum(1 for r in hosted.requests if r["endpoint"] == "hosted"),
            "local_endpoint_requests": sum(1 for r in hosted.requests if r["endpoint"] == "local"),
            "egress_attempts": sorted(set(trap.attempts)),
            "egress_attempt_count": len(trap.attempts),
        }
    finally:
        for server in (hosted, local, trap):
            server.stop()
    if not args.skip_tls and args.part in ("all", "probes") and not args.only:
        tls_work = work / "tls"
        tls_work.mkdir()
        out["tls"] = tls_probe.run_variants(os.environ["PATH"], fx.CANARY, tls_work)
    out["exception_text"] = exception_probe.run()
    out["environment"] = {
        "claude_agent_sdk": SDK_VERSION,
        "bundled_cli": CLI_VERSION,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    clean = normalizer(work)(out)
    TRACES.mkdir(exist_ok=True)
    render.write_traces(clean, TRACES)
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {TRACES}")


if __name__ == "__main__":
    main()
