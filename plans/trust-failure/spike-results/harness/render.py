"""Writes the traces: one JSON file per scripted case, `environment.json`, and `summary.md`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harness import scans


def yes(flag: bool) -> str:
    return "yes" if flag else "no"


def value_flags(found: dict[str, bool] | None) -> str:
    if not found:
        return "no"
    if found["exact"]:
        return "exact"
    if found["normalized"]:
        return "altered"
    return "partial" if found.get("fragment") else "no"


def git_flags(record: dict[str, Any]) -> str:
    hits = record["scans"]["git"]["object_hits"]
    other = record["scans"]["git"]["dotgit_non_object_files_with_value"]
    if not hits and not other:
        return "no"
    kinds = sorted({f"{h['type']}{'' if h['reachable_from_a_ref'] else ' (unreachable)'}" for h in hits})
    level = "exact" if any(h["exact"] for h in hits) else (
        "altered" if any(h["altered_only"] for h in hits) else "partial"
    )
    return f"{level}: {', '.join(kinds)}" + (
        f"; .git files: {len(other)}" if other else ""
    )


def config_flags(record: dict[str, Any], name: str) -> str:
    entry = record["scans"]["config_dirs"].get(name)
    if not entry:
        return "n/a"
    exact = len(entry["config"].get("files_with_exact_value", [])) + len(
        entry["home"].get("files_with_exact_value", [])
    )
    altered = len(entry["config"].get("files_with_altered_value", [])) + len(
        entry["home"].get("files_with_altered_value", [])
    )
    partial = len(entry["config"].get("files_with_partial_value", [])) + len(
        entry["home"].get("files_with_partial_value", [])
    )
    return f"{exact} exact, {altered} altered, {partial} partial"


def builders(record: dict[str, Any]) -> str:
    rows = []
    for prompt in record.get("provenance_check", []):
        if prompt["label"] in ("plan", "probe", "shell-script"):
            continue
        short = [p.split(" (")[0].split(" rewriting")[0] for p in prompt["composed_by"]]
        rows.append(f"{prompt['label']}: {' + '.join(short)}")
    return "; ".join(rows) or "(no evaluator-derived text)"


def case_table(records: list[dict[str, Any]]) -> list[str]:
    head = (
        "| case | outcome | party that built the hosted text | value in a hosted prompt | "
        "hosted endpoint requests with value | local endpoint requests with value | "
        "Git | audit | hosted transcripts | local transcripts | halt record |"
    )
    lines = [head, "|" + " --- |" * 11]
    for r in records:
        if "spec" not in r:
            continue
        prompts = r.get("provenance_check", [])
        in_prompt = "no"
        if any(p["value_exact_in_prompt"] for p in prompts):
            in_prompt = "exact"
        elif any(p["value_altered_in_prompt"] for p in prompts):
            in_prompt = "altered"
        elif any(p.get("value_partial_in_prompt") for p in prompts):
            in_prompt = "partial"
        wire = r["wire"]
        halt = r.get("halt")
        lines.append(
            f"| {r['case']} | {r['outcome']} | {builders(r)} | {in_prompt} | "
            f"{wire['hosted_endpoint']['requests_with_exact_value']} exact, "
            f"{wire['hosted_endpoint']['requests_with_altered_value_only']} altered, "
            f"{wire['hosted_endpoint']['requests_with_partial_value_only']} partial "
            f"of {wire['hosted_endpoint']['requests']} | "
            f"{wire['local_endpoint']['requests_with_exact_value']} of "
            f"{wire['local_endpoint']['requests']} | {git_flags(r)} | "
            f"{value_flags(r['scans']['audit'])} | {config_flags(r, 'hosted')} | "
            f"{config_flags(r, 'local')} | "
            f"{value_flags(scans.detect_text(halt['record_text'])) if halt else 'n/a'} |"
        )
    return lines


def probe_lines(records: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for r in records:
        if "spec" in r or not r["case"][0] in "67":
            continue
        wire = r["wire"]
        out.append(
            f"- `{r['case']}`: hosted endpoint {wire['hosted_endpoint']['requests']} requests, "
            f"{wire['hosted_endpoint']['requests_with_exact_value']} with the value "
            f"{wire['hosted_endpoint']['where_value_appears'] or ''}; local endpoint "
            f"{wire['local_endpoint']['requests']} requests, "
            f"{wire['local_endpoint']['requests_with_exact_value']} with the value"
            + (f"; error: {r.get('error') or r.get('resume_error')}" if (r.get("error") or r.get("resume_error")) else "")
        )
    return out


def tls_lines(tls: list[dict[str, Any]]) -> list[str]:
    out = ["| variant | note | exit | decrypted requests | handshake failures | identifiers found |", "|" + " --- |" * 6]
    for v in tls:
        requests = [e for e in v["events"] if e["kind"] == "tls-request"]
        failed = [e for e in v["events"] if e["kind"] == "tls-handshake-failed"]
        paths = sorted({f"{e['connect'].split(':')[0]} {e['request_line'].split(' ')[0]} "
                        f"{e['request_line'].split(' ')[1].split('?')[0]}" for e in requests})
        out.append(
            f"| {v['variant']} | {v['note']} | {v['exit_code']} | {len(requests)}: "
            f"{'; '.join(paths) or '-'} | {len(failed)} | "
            f"{', '.join(v['identifiers_found_in_traffic_to_other_hosts']) or 'none'} |"
        )
    return out


def write_traces(data: dict[str, Any], out: Path) -> None:
    for old in out.glob("*.json"):
        old.unlink()
    for record in data["records"]:
        (out / f"{record['case']}.json").write_text(json.dumps(record, indent=1) + "\n")
    if "tls" in data:
        (out / "8-other-hosts-tls.json").write_text(json.dumps(data["tls"], indent=1) + "\n")
    if "exception_text" in data:
        (out / "exception-text.json").write_text(json.dumps(data["exception_text"], indent=1) + "\n")
    (out / "environment.json").write_text(
        json.dumps({**data["environment"], "totals": data["totals"]}, indent=1) + "\n"
    )
    lines = [
        "# Spike A trace summary",
        "",
        "Generated by `run_trust.py`. One JSON file per scripted case sits beside this file. The "
        "synthetic value is `" + scans.fx.CANARY + "`. `exact` is a case-sensitive match; `altered` "
        "is a match after lower-casing and dropping non-alphanumerics, with no exact match.",
        "",
        "## Scripted cases 1 to 5",
        "",
        *case_table(data["records"]),
        "",
        "## Concurrent profiles, resumed conversations and the agent shell (items 6 and 7)",
        "",
        *probe_lines(data["records"]),
    ]
    if "tls" in data:
        lines += ["", "## Hosts other than the gateway (item 8)", "", *tls_lines(data["tls"])]
    if "exception_text" in data:
        lines += ["", "## Exception text carrying the value", ""]
        lines += ["| source | exception | value in `str(exception)` |", "| --- | --- | --- |"]
        for e in data["exception_text"]:
            lines.append(f"| {e['source']} | {e['exception_type']} | {value_flags(e)} |")
    (out / "summary.md").write_text("\n".join(lines) + "\n")
