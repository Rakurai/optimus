"""One command that runs spike A offline: `uv run python run_spike.py`.

Three scripted cases against the real bundled CLI and a stub gateway on loopback: a valid
structured result, a model that never calls the structured-output tool, and malformed output
after a permitted edit (plus one extra: malformed once, then valid). Each case runs under each
control. The stub refuses every main request beyond a hard ceiling and records it, so a turn
that ends before the ceiling was ended by the CLI or the SDK control, not by the stub.

`--only case[,case]` and `--controls name[,name]` limit the run; `--ceiling N` and `--wall S`
change the stub ceiling and the per-run wall limit. Each run writes
`traces/<case>/<control>.json`; `traces/summary.md` and `traces/environment.json` are rebuilt.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from claude_agent_sdk import __version__ as SDK_VERSION
from claude_agent_sdk._cli_version import __cli_version__ as CLI_VERSION

from harness import runner

HERE = Path(__file__).resolve().parent
OUT = HERE / "traces"

CASES = ["valid", "omit", "malformed", "malformed-then-valid"]

CONTROLS: dict[str, dict[str, Any]] = {
    "none": {},
    "max_turns=2": {"max_turns": 2},
    "max_turns=5": {"max_turns": 5},
    "max_budget_usd=0.01 (stub usage 10/10 tokens)": {"max_budget_usd": 0.01},
    "max_budget_usd=0.01 (stub usage 1M in/1k out tokens)": {
        "max_budget_usd": 0.01,
        "usage": (1_000_000, 1_000),
    },
    "env MAX_STRUCTURED_OUTPUT_RETRIES=2": {"env": {"MAX_STRUCTURED_OUTPUT_RETRIES": "2"}},
    "interrupt() after 3 s": {"interrupt_after_s": 3.0},
}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def normalize(work: Path) -> Any:
    def fix(text: str) -> str:
        text = text.replace(str(work), "<WORK>").replace(str(work.resolve()), "<WORK>")
        text = text.replace("/private<WORK>", "<WORK>").replace(str(HERE), "<SPIKE>")
        text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", text)
        return re.sub(r"\b[0-9a-f]{7}\b(?= (?:exp-001|baseline))", "<SHA>", text)

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return fix(value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value

    return walk


def summary_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| case | control | main requests | ceiling reached | elapsed s | subtype | is_error | "
        "assistant `error` values | structured_output | surface steps | CLI child exited |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        res = r["result"] or {}
        lines.append(
            "| {case} | {control} | {n} | {ceil} | {el} | {sub} | {err} | {ev} | {so} | {st} | "
            "{ex} |".format(
                case=r["case"],
                control=r["control"],
                n=r["gateway"]["main_requests_served_or_refused"],
                ceil="yes" if r["gateway"]["ceiling_reached"] else "no",
                el=r.get("elapsed_to_result_s"),
                sub=res.get("subtype", "none"),
                err=res.get("is_error", "none"),
                ev=", ".join(f"{k}: {v}" for k, v in r["assistant_error_values"].items()) or "none",
                so=json.dumps(res.get("structured_output")) if res else "none",
                st=r["tree"]["surface_steps"],
                ex=r["cli_child_exited_after_disconnect"],
            )
        )
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace) -> None:
    work = Path(tempfile.mkdtemp(prefix="runtime-evidence-a-")).resolve()
    norm = normalize(work)
    only = set(filter(None, args.only.split(",")))
    chosen = set(filter(None, args.controls.split(",")))
    rows: list[dict[str, Any]] = []
    for case in CASES:
        if only and case not in only:
            continue
        (OUT / case).mkdir(parents=True, exist_ok=True)
        for name, control in CONTROLS.items():
            if chosen and name not in chosen:
                continue
            print(f"running {case} / {name}", flush=True)
            record = await runner.run_one(
                work, case, slug(name), {**control}, ceiling=args.ceiling, wall_s=args.wall
            )
            record["control"] = name
            record = norm(record)
            (OUT / case / f"{slug(name)}.json").write_text(
                json.dumps(record, indent=2, default=str) + "\n"
            )
            rows.append(record)
    environment = {
        "claude_agent_sdk": SDK_VERSION,
        "bundled_cli": CLI_VERSION,
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
        "stub_ceiling_main_requests": args.ceiling,
        "per_run_wall_limit_s": args.wall,
    }
    (OUT / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
    (OUT / "summary.md").write_text(summary_table(rows))
    shutil.rmtree(work, ignore_errors=True)
    print(f"traces written to {OUT}", flush=True)


def allow_list_environment() -> None:
    """Keep a small allow-list in this process.

    The SDK merges the process environment into the CLI's, and the CLI refuses to start when it
    sees the variables an enclosing Claude Code session sets.
    """
    keep = {k: os.environ[k] for k in ("PATH", "TMPDIR") if k in os.environ}
    os.environ.clear()
    os.environ.update(keep | {"LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"})


def main() -> None:
    allow_list_environment()
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--controls", default="")
    parser.add_argument("--ceiling", type=int, default=3000)
    parser.add_argument("--wall", type=float, default=120.0)
    asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
