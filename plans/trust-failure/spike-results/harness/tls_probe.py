"""Item 8: what the CLI sends to hosts other than the gateway, and whether it trusts a test CA.

Each variant launches the bundled CLI (`-p`) with a fresh config directory against the loopback
stub gateway and the TLS-intercepting proxy. The proxy answers every CONNECT with a certificate
for the requested host signed by the test CA and records the decrypted request, or the handshake
failure. The CLI's working directory, prompt and environment carry identifiers (a canary, a path,
a user name) so the traffic can be scanned for them. Nothing leaves the machine.
"""

from __future__ import annotations

import getpass
import json
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import claude_agent_sdk

from harness.stub_gateway import StubGateway
from harness.tls_trap import InterceptingProxy, TestCA, jsonable

BINARY = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
TRAFFIC_FLAGS = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_TELEMETRY": "1",
}
HOSTED_KEY = "hosted-stub-key-not-a-secret"
SETTLE_SECONDS = 2.0


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
    text = json.dumps(body.get("messages", []))
    if body.get("tools") and "tool_result" not in text:
        found = re.search(r"sidecar at (\S+)", text)
        if found:
            call = {"file_path": found.group(1).rstrip(".")}
            return [{"type": "tool_use", "id": "toolu_tls_0001", "name": "Read", "input": call}], "tool_use"
    return [{"type": "text", "text": "ok"}], "end_turn"


def variants(ca_pem: str) -> list[tuple[str, str, dict[str, str], bool]]:
    """(name, note, extra environment, traffic flags on)."""
    return [
        ("A1-no-ca", "traffic flags on; the test CA is not provided", {}, True),
        ("A2-node-extra-ca", "traffic flags on; NODE_EXTRA_CA_CERTS=<test CA>", {"NODE_EXTRA_CA_CERTS": ca_pem}, True),
        ("A3-ssl-cert-file", "traffic flags on; SSL_CERT_FILE=<test CA>", {"SSL_CERT_FILE": ca_pem}, True),
        ("A4-no-flags-node-extra-ca", "traffic flags off; NODE_EXTRA_CA_CERTS=<test CA>", {"NODE_EXTRA_CA_CERTS": ca_pem}, False),
        ("A5-no-flags-no-ca", "traffic flags off; the test CA is not provided", {}, False),
        ("A6-verify-off", "traffic flags on; NODE_TLS_REJECT_UNAUTHORIZED=0 (bounds the payload question only)", {"NODE_TLS_REJECT_UNAUTHORIZED": "0"}, True),
        ("A7-no-flags-ca-tool-turn", "traffic flags off; NODE_EXTRA_CA_CERTS=<test CA>; the turn Reads the sidecar, so a tool result carries the canary", {"NODE_EXTRA_CA_CERTS": ca_pem, "TF_TOOL_TURN": "1"}, False),
    ]


def summarize_event(event: dict[str, Any]) -> dict[str, Any]:
    """Keep what answers 'what is sent': headers, body shape, event names. Drop bulky bodies."""
    if event["kind"] != "tls-request":
        return event
    body = event.get("body") or ""
    out = {k: v for k, v in event.items() if k != "body"}
    out["body_bytes"] = len(body.encode())
    out["carries_gateway_key"] = HOSTED_KEY in json.dumps(event["headers"])
    try:
        parsed = json.loads(body) if body else None
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        out["body_json_keys"] = sorted(parsed)
        batch = parsed.get("events")
        if isinstance(batch, list):
            data = [e.get("event_data", {}) for e in batch]
            out["event_count"] = len(batch)
            out["event_names"] = sorted({d.get("event_name", "?") for d in data})
            out["event_data_keys"] = sorted({k for d in data for k in d})
            out["env_keys"] = sorted({k for d in data for k in d.get("env", {})})
    if len(body) <= 600:
        out["body"] = body
    return out


def identifiers(canary: str, cwd: Path, home: Path) -> dict[str, str]:
    return {
        "canary": canary,
        "cwd_path": str(cwd),
        "cwd_basename": cwd.name,
        "home_path": str(home),
        "os_user": getpass.getuser(),
        "hostname": socket.gethostname(),
        "gateway_key": HOSTED_KEY,
    }


def run_variants(path_env: str, canary: str, work: Path) -> list[dict[str, Any]]:
    gateway = StubGateway(respond, name="hosted")
    ca = TestCA(work / "ca")
    gateway.start()
    results = []
    try:
        for name, note, extra, flags in variants(str(ca.pem)):
            proxy = InterceptingProxy(ca)
            proxy.start()
            config = Path(tempfile.mkdtemp(prefix="cfg-", dir=work))
            home = Path(tempfile.mkdtemp(prefix="home-", dir=work))
            cwd = Path(tempfile.mkdtemp(prefix="project-cwd-", dir=work))
            (cwd / "goal.trusted.yaml").write_text(f"hero_product: {canary}\n")
            gateway_mark = len(gateway.requests)
            extra = dict(extra)
            started = time.time()
            tool_turn = extra.pop("TF_TOOL_TURN", None) is not None
            prompt = f"say ok. the product is {canary}"
            if tool_turn:
                prompt = f"Read the sidecar at {cwd / 'goal.trusted.yaml'}."
            done = subprocess.run(
                [str(BINARY), "-p", prompt, "--tools", "Read" if tool_turn else ""],
                cwd=cwd,
                env={
                    "PATH": path_env,
                    "HOME": str(home),
                    "CLAUDE_CONFIG_DIR": str(config),
                    "ANTHROPIC_BASE_URL": gateway.url,
                    "ANTHROPIC_API_KEY": HOSTED_KEY,
                    "HTTP_PROXY": proxy.url,
                    "HTTPS_PROXY": proxy.url,
                    "NO_PROXY": "127.0.0.1,localhost",
                    **(TRAFFIC_FLAGS if flags else {}),
                    **extra,
                },
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            time.sleep(SETTLE_SECONDS)
            raw_events = [jsonable(e) for e in proxy.since(0)]
            proxy.stop()
            ids = identifiers(canary, cwd, home)
            serialized = json.dumps(raw_events)
            events = sorted(
                (summarize_event(e) for e in raw_events),
                key=lambda e: (e["kind"], e.get("connect", ""), e.get("request_line", "")),
            )
            found_in_other_hosts = sorted(k for k, v in ids.items() if v and v in serialized)
            results.append(
                {
                    "variant": name,
                    "note": note,
                    "exit_code": done.returncode,
                    "answer": done.stdout.strip()[:40],
                    "elapsed_s": round(time.time() - started, 1),
                    "gateway_requests": len(gateway.requests) - gateway_mark,
                    "events": events,
                    "identifiers_found_in_traffic_to_other_hosts": found_in_other_hosts,
                }
            )
    finally:
        gateway.stop()
    return results
