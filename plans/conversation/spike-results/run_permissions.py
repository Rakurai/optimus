"""One command that reproduces spike B offline: `uv run python run_permissions.py`.

Runs, against the pinned bundled CLI, the stub gateway and the egress trap: the permission and
visibility cases (`harness/perm_driver.py`), the CONNECT trigger variants, the newer-CLI session
lookup probe, and the hook-denial counting runs on the spike A workload. Writes
`traces/permissions.json` and `traces/permissions.md`.
"""

from __future__ import annotations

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

import claude_agent_sdk

from harness import connect_probe, model_policy, perm_policy
from harness.stub_gateway import EgressTrap, StubGateway
from run_spike import Run, normalizer

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces"


def respond(body: dict[str, Any], headers: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
    if "[PERM:" in json.dumps(body.get("messages", [])):
        return perm_policy.respond(body, headers)
    return model_policy.respond(body, headers)


def child_env() -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "LANG": "en_US.UTF-8",
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def run_module(module: str, *args: str) -> None:
    done = subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=HERE,
        env=child_env(),
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"{module} failed:\n{done.stdout}\n{done.stderr}")


def hook_counting(run: Run) -> list[dict[str, Any]]:
    rows = []
    variants = (
        ("post-turn Check rejection", "run-a", []),
        ("hook denial, not counted", "run-a-hook", []),
        ("hook denial, counted as a Check rejection", "run-a-hook", ["--count-hook-denials"]),
    )
    for name, scenario, extra in variants:
        for cap in (0, 1):
            label = f"{scenario}--{'counted' if extra else 'plain'}--cap{cap}"
            base = run.prepare(label)
            events = run.drive(label, scenario, base, "--check-cap", str(cap), *extra)
            turns = [e for e in events if e["event"] == "turn"]
            abandoned = [e for e in events if e["event"] == "abandoned"]
            final = [e for e in events if e["event"] == "final"][0]
            rows.append(
                {
                    "counting": name,
                    "check_retry_cap": cap,
                    "turns": len(turns),
                    "edit_attempts": sum(
                        1 for t in turns for a in t["assistant"] if a.get("tool_use") == "Edit"
                    ),
                    "hook_denials": sum(
                        1 for t in turns for h in t["hook_calls"] if h.get("allowed") is False
                    ),
                    "check_evaluations": sum(1 for t in turns if "check" in t),
                    "check_rejections_post_turn": sum(
                        1 for t in turns if t.get("check") and not t["check"]["passed"]
                    ),
                    "platform_runs": sum(1 for t in turns if "platform" in t),
                    "outcome": abandoned[0]["reason"] if abandoned else "committed",
                    "commits_on_branch": len(final["git"]["log"]),
                }
            )
    return rows


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="spike-b-")).resolve()
    gateway = StubGateway(respond)
    local = StubGateway(respond, name="local", log=gateway.requests)
    trap = EgressTrap()
    for server in (gateway, local, trap):
        server.start()
    run = Run(work, gateway, local, trap)
    out: dict[str, Any] = {}
    try:
        perm = run.prepare("perm")
        events = perm / "cases.jsonl"
        before = len(trap.attempts)
        run_module(
            "harness.perm_driver", "--work", str(perm / "cases"), "--gateway", gateway.url,
            "--proxy", trap.url, "--events", str(events), "--config-dir", str(perm / "config"),
            "--home", str(perm / "home"),
        )
        out["cases"] = [json.loads(line) for line in events.read_text().splitlines()]
        out["cases_egress"] = {"connect_attempts": len(trap.attempts) - before}

        out["connect_variants"] = connect_probe.run_variants(os.environ["PATH"])

        newer = shutil.which("claude")
        bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
        sessions = []
        for tag, path in (("bundled", str(bundled)), ("local-install", newer)):
            if path is None:
                sessions.append({"cli": tag, "status": "untested: no other CLI installed"})
                continue
            version = subprocess.run([path, "--version"], capture_output=True, text=True).stdout.strip()
            events_file = work / f"session-{tag}.json"
            before = len(trap.attempts)
            try:
                run_module(
                    "harness.session_probe", "--gateway", gateway.url, "--proxy", trap.url,
                    "--events", str(events_file), "--work", str(work / f"session-{tag}"),
                    "--cli-path", path, "--tag", tag,
                )
                results = json.loads(events_file.read_text())
            except RuntimeError as error:
                results = [{"error": str(error)[-400:]}]
            sessions.append(
                {
                    "cli": tag,
                    "version": version,
                    "results": results,
                    "connect_attempts": sorted(set(trap.attempts[before:])),
                    "connect_count": len(trap.attempts) - before,
                }
            )
        out["session_lookup"] = sessions

        out["hook_counting"] = hook_counting(run)
        out["python"] = {
            "sys_version": sys.version,
            "build": platform.python_build(),
            "implementation": platform.python_implementation(),
            "executable_name": Path(sys.executable).name,
        }
        out["gateway_requests_total"] = len(gateway.requests)
        out["egress_attempts_total"] = len(trap.attempts)
    finally:
        for server in (gateway, local, trap):
            server.stop()
    normalize = normalizer(work)
    TRACES.mkdir(exist_ok=True)
    text = json.dumps(normalize(out), indent=1)
    text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", text).replace(str(HERE), "<SPIKE>")
    (TRACES / "permissions.json").write_text(text + "\n")
    from harness.render_permissions import render

    (TRACES / "permissions.md").write_text(render(json.loads((TRACES / "permissions.json").read_text())))
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {TRACES}")


if __name__ == "__main__":
    main()
