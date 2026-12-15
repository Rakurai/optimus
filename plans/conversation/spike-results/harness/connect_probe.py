"""Item 7: which setting or option removes the CONNECT attempts to raw.githubusercontent.com.

Each variant launches the bundled CLI directly (`-p hi`) with a fresh or reused config directory
against the stub gateway and the egress trap, then reports the trap's recorded attempts.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import claude_agent_sdk

from harness.model_policy import respond
from harness.stub_gateway import EgressTrap, StubGateway

BINARY = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
BASE_FLAGS = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_TELEMETRY": "1",
}
VARIANTS: list[tuple[str, dict[str, str], list[str], bool]] = [
    ("harness flags (baseline)", BASE_FLAGS, [], False),
    ("no traffic flags at all", {}, [], False),
    ("baseline, second start in the same config dir", BASE_FLAGS, [], True),
    (
        "baseline + CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1",
        {**BASE_FLAGS, "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1"},
        [],
        False,
    ),
    ("baseline + DISABLE_PLUGIN_AUTOLOAD=1", {**BASE_FLAGS, "DISABLE_PLUGIN_AUTOLOAD": "1"}, [], False),
    ("baseline + DISABLE_INSTALLATION_CHECKS=1", {**BASE_FLAGS, "DISABLE_INSTALLATION_CHECKS": "1"}, [], False),
    ("baseline + --disable-slash-commands", BASE_FLAGS, ["--disable-slash-commands"], False),
    ("baseline + --setting-sources ''", BASE_FLAGS, ["--setting-sources", ""], False),
    ("seeded fresh plugins/blocklist.json cache", BASE_FLAGS, [], False),
    (
        "marketplace autoinstall off + plugin autoload off + installation checks off",
        {
            **BASE_FLAGS,
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
            "DISABLE_PLUGIN_AUTOLOAD": "1",
            "DISABLE_INSTALLATION_CHECKS": "1",
        },
        [],
        False,
    ),
]


def run_variants(path_env: str, proxy: str | None = None) -> list[dict[str, Any]]:
    gateway = StubGateway(respond)
    trap = EgressTrap()
    gateway.start()
    trap.start()
    results = []
    reused: dict[str, Path] = {}
    try:
        for name, extra_env, flags, reuse in VARIANTS:
            config = reused.get("cfg") if reuse else Path(tempfile.mkdtemp(prefix="cfg-"))
            assert config is not None
            reused["cfg"] = config
            if name.startswith("seeded"):
                (config / "plugins").mkdir(parents=True, exist_ok=True)
                fetched = datetime.now(UTC).isoformat()
                (config / "plugins" / "blocklist.json").write_text(
                    json.dumps({"fetchedAt": fetched, "plugins": []})
                )
            home = Path(tempfile.mkdtemp(prefix="home-"))
            cwd = Path(tempfile.mkdtemp(prefix="cwd-"))
            before = len(trap.attempts)
            started = time.time()
            done = subprocess.run(
                [str(BINARY), "-p", "hi", "--tools", "", *flags],
                cwd=cwd,
                env={
                    "PATH": path_env,
                    "HOME": str(home),
                    "CLAUDE_CONFIG_DIR": str(config),
                    "ANTHROPIC_BASE_URL": gateway.url,
                    "ANTHROPIC_API_KEY": "stub-key-not-a-secret",
                    "HTTP_PROXY": trap.url,
                    "HTTPS_PROXY": trap.url,
                    "NO_PROXY": "127.0.0.1,localhost",
                    **extra_env,
                },
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            attempts = trap.attempts[before:]
            results.append(
                {
                    "variant": name,
                    "exit_code": done.returncode,
                    "answer": done.stdout.strip()[:60],
                    "connect_attempts": len(attempts),
                    "targets": sorted(set(attempts)),
                }
            )
    finally:
        gateway.stop()
        trap.stop()
    return results
