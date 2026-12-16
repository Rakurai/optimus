"""One command that runs spike B: `uv run python run_gateway.py`.

Runs the authorized live conversations through LiteLLM on loopback: one on `sonnet` (untrusted,
hosted) and one on `qwen3.8-27b` (trusted, local), each on the sampler workload, each with
ceilings the harness enforces itself. `--dry-run` runs the same code against a scripted local
stub and makes no live call. `--only sonnet|qwen3.8-27b` selects one run. Traces go to
`traces/gateway/` (`traces/gateway-dry/` for a dry run). The gateway key is read from the
environment variable `LITELLM_MASTER_KEY` or, when unset, parsed from `ENV_FILE` inside this
process; it is held in memory only, is never in the CLI's environment, and is scrubbed from
every trace before it is written.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from claude_agent_sdk import __version__ as SDK_VERSION
from claude_agent_sdk._cli_version import __cli_version__ as CLI_VERSION

from harness import gateway_policy
from harness.gateway_run import run_conversation
from harness.stub import StubGateway
from run_spike import allow_list_environment, normalize

HERE = Path(__file__).resolve().parent
GATEWAY = "http://localhost:4001"
ENV_FILE = Path("/Users/QTE2333/repos/claude-litellm/.env")
RUNS = [
    {
        "label": "sonnet",
        "alias": "sonnet",
        "trusted": False,
        "requests": 200,
        "wall_s": 600.0,
        "budget_usd": 1.0,
    },
    {
        "label": "qwen3.8-27b",
        "alias": "qwen3.8-27b",
        "trusted": True,
        "requests": 200,
        "wall_s": 1200.0,
        "budget_usd": None,
    },
]


def load_key() -> str:
    key = os.environ.get("LITELLM_MASTER_KEY")
    if key:
        return key
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("LITELLM_MASTER_KEY="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit("LITELLM_MASTER_KEY not found in the environment or the env file")


def fetch(path: str, key: str | None) -> tuple[int | None, Any]:
    request = urllib.request.Request(GATEWAY + path)
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"[:200]


def gateway_metadata(key: str) -> dict[str, Any]:
    _s, ready = fetch("/health/readiness", None)
    _s2, info = fetch("/model/info", key)
    _s3, models = fetch("/v1/models", key)
    mapping: dict[str, Any] = {}
    if isinstance(info, dict):
        for item in info.get("data", []):
            name = item.get("model_name")
            if name in {r["alias"] for r in RUNS}:
                params = item.get("litellm_params") or {}
                meta = item.get("model_info") or {}
                mapping[name] = {
                    "litellm_model": params.get("model"),
                    "api_base": params.get("api_base"),
                    "model_info": {
                        k: meta.get(k)
                        for k in (
                            "max_input_tokens",
                            "max_output_tokens",
                            "max_tokens",
                            "input_cost_per_token",
                            "output_cost_per_token",
                            "mode",
                            "supports_function_calling",
                            "supports_response_schema",
                        )
                        if k in meta
                    },
                }
    ids = (
        sorted(m.get("id") for m in models.get("data", [])) if isinstance(models, dict) else models
    )
    return {
        "readiness": ready if isinstance(ready, (dict, str)) else None,
        "alias_mapping": mapping if mapping else {"note": "model info not returned", "raw": info},
        "listed_model_ids": ids,
    }


def scrub_factory(key: str) -> Any:
    hits = {"count": 0}

    def scrub(text: str) -> str:
        hits["count"] += text.count(key)
        return text.replace(key, "<KEY-SCRUBBED>")

    scrub.hits = hits  # type: ignore[attr-defined]
    return scrub


def summary_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| run | ended by | requests fwd/refused | elapsed s | tokens in/out | first-pass | "
        "eventual | constraint kept | repaired | lesson has token | cost header USD |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        a, p = r["analysis"], r["proxy"]
        lines.append(
            f"| {r['label']} | {r['ended_by'] or 'completed'} | {p['requests_forwarded']}/"
            f"{p['requests_refused']} | {r['elapsed_s']} | {p['tokens']['input']}/"
            f"{p['tokens']['output']} | {a['first_pass_success']} | {a['eventual_success']} | "
            f"{a['standing_constraint']['retained_by_file_and_edits']} | "
            f"{a['repair_applied_from_approved_feedback']} | "
            f"{a['lesson_contains_confidential_value']} | {p['gateway_reported_cost_usd']} |"
        )
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace, key: str) -> int:
    out = HERE / "traces" / ("gateway-dry" if args.dry_run else "gateway")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="runtime-evidence-b-")).resolve()
    norm = normalize(work)
    scrub = scrub_factory(key)
    stub: StubGateway | None = None
    upstream = GATEWAY
    metadata: dict[str, Any]
    if args.dry_run:
        stub = StubGateway(gateway_policy.respond, name="dry-run")
        stub.start()
        upstream = stub.url
        metadata = {"dry_run": True, "upstream": "scripted stub on loopback"}
    else:
        metadata = gateway_metadata(key)
        print("gateway metadata fetched", flush=True)
    only = set(filter(None, args.only.split(",")))
    rows: list[dict[str, Any]] = []
    aborted: str | None = None
    for run in RUNS:
        if only and run["label"] not in only:
            continue
        print(f"running {run['label']}", flush=True)
        record = await run_conversation(
            work,
            label=run["label"],
            alias=run["alias"],
            trusted=run["trusted"],
            upstream=upstream,
            key=key,
            request_ceiling=args.dry_ceiling or run["requests"] if args.dry_run else run["requests"],
            wall_s=run["wall_s"] if not args.dry_run else 120.0,
            budget_usd=run["budget_usd"],
            cost_ceiling_usd=run["budget_usd"],
        )
        record["sdk_version"] = SDK_VERSION
        record["cli_version"] = CLI_VERSION
        text = scrub(json.dumps(norm(record), indent=2, default=str) + "\n")
        (out / f"{run['label']}.json").write_text(text)
        rows.append(json.loads(text))
        first = (record["proxy"]["first_request"] or {}).get("status")
        if not args.dry_run and first in (None, 401, 403, 404):
            aborted = f"{run['label']}: first forwarded request status {first}; stopping"
            print(aborted, flush=True)
            break
    environment = {
        "claude_agent_sdk": SDK_VERSION,
        "bundled_cli": CLI_VERSION,
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
        "gateway": metadata,
        "ceilings": RUNS,
        "dry_run": args.dry_run,
        "aborted": aborted,
        "key_occurrences_scrubbed": scrub.hits["count"],
    }
    (out / "environment.json").write_text(scrub(json.dumps(environment, indent=2) + "\n"))
    (out / "summary.md").write_text(scrub(summary_table(rows)))
    if stub:
        environment["dry_run_key_on_every_upstream_request"] = all(
            r["headers"].get("x-api-key") == key for r in stub.requests
        )
        (out / "environment.json").write_text(scrub(json.dumps(environment, indent=2) + "\n"))
        stub.stop()
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {out}; key occurrences scrubbed: {scrub.hits['count']}", flush=True)
    return 1 if aborted else 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--dry-ceiling", type=int, default=0, help="request ceiling, dry run only")
    args = parser.parse_args()
    key = "dry-run-fake-key-0000" if args.dry_run else load_key()
    allow_list_environment()
    raise SystemExit(asyncio.run(main_async(args, key)))


if __name__ == "__main__":
    main()
