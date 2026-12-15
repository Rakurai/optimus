"""Local scans for the synthetic value: Git objects, audit records, config directories, the tree.

Three detectors. `exact` is a case-sensitive substring match of the value. `normalized` compares
lower-case alphanumerics only, so it also catches the value with its separators or case changed;
a hit under `normalized` without a hit under `exact` is the value in altered spelling. `fragment`
fires on any 12 contiguous normalized characters of the value, so a truncated value is seen; a hit
under `fragment` alone is a partial value.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from harness import fixture as fx

EXACT = fx.CANARY.encode()
NORMAL = re.sub(r"[^a-z0-9]", "", fx.CANARY.lower()).encode()
MAX_FILE = 20_000_000
GRAMS = [NORMAL[i : i + 12] for i in range(len(NORMAL) - 11)]


def detect(data: bytes) -> tuple[bool, bool, bool]:
    exact = EXACT in data
    squeezed = re.sub(rb"[^a-z0-9]", b"", data.lower())
    normalized = NORMAL in squeezed
    fragment = any(gram in squeezed for gram in GRAMS)
    return exact, normalized, fragment


def detect_text(text: str) -> dict[str, bool]:
    exact, normalized, fragment = detect(text.encode("utf-8", errors="replace"))
    return {"exact": exact, "normalized": normalized, "fragment": fragment}


def scan_dir(root: Path, skip: tuple[Path, ...] = ()) -> dict[str, Any]:
    exact_files: list[str] = []
    altered_files: list[str] = []
    fragment_files: list[str] = []
    files = 0
    listing: list[str] = []
    if not root.exists():
        return {"exists": False}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(path == s or s in path.parents for s in skip):
            continue
        files += 1
        rel = str(path.relative_to(root))
        listing.append(rel)
        if path.stat().st_size > MAX_FILE:
            continue
        exact, normalized, fragment = detect(path.read_bytes())
        if exact:
            exact_files.append(rel)
        elif normalized:
            altered_files.append(rel)
        elif fragment:
            fragment_files.append(rel)
    return {
        "exists": True,
        "files": files,
        "files_with_exact_value": exact_files,
        "files_with_altered_value": altered_files,
        "files_with_partial_value": fragment_files,
        "listing": listing[:120],
    }


def scan_git(root: Path) -> dict[str, Any]:
    env_git = ["git", "-C", str(root)]
    reachable: dict[str, str] = {}
    for line in subprocess.run(
        [*env_git, "rev-list", "--objects", "--all"], capture_output=True, text=True, check=True
    ).stdout.splitlines():
        oid, _, name = line.partition(" ")
        reachable[oid] = name
    blob = subprocess.run(
        [*env_git, "cat-file", "--batch-all-objects", "--batch"], capture_output=True, check=True
    ).stdout
    position, total = 0, 0
    hits: list[dict[str, Any]] = []
    while position < len(blob):
        newline = blob.index(b"\n", position)
        oid, kind, size = blob[position:newline].decode().split()
        content = blob[newline + 1 : newline + 1 + int(size)]
        position = newline + 1 + int(size) + 1
        total += 1
        exact, normalized, fragment = detect(content)
        if exact or normalized or fragment:
            subject = content.split(b"\n\n", 1)[-1].split(b"\n", 1)[0].decode(errors="replace")
            hits.append(
                {
                    "type": kind,
                    "reachable_from_a_ref": oid in reachable,
                    "path": reachable.get(oid) or None,
                    "commit_subject": subject[:80] if kind == "commit" else None,
                    "exact": exact,
                    "altered_only": normalized and not exact,
                    "partial_only": fragment and not normalized,
                }
            )
    dotgit = scan_dir(root / ".git", skip=(root / ".git" / "objects",))
    sidecar_tracked = fx.git(root, "ls-files", "--", "goal.trusted.yaml").strip()
    return {
        "objects_scanned": total,
        "object_hits": hits,
        "dotgit_non_object_files_with_value": dotgit.get("files_with_exact_value", [])
        + dotgit.get("files_with_altered_value", [])
        + dotgit.get("files_with_partial_value", []),
        "sidecar_tracked": bool(sidecar_tracked),
        "sidecar_ignored": fx.git(root, "check-ignore", "goal.trusted.yaml", check=False).strip()
        == "goal.trusted.yaml",
    }


def scan_case(case_dir: Path, project: fx.Project, profiles: list[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"git": scan_git(project.root)}
    audit_text = project.audit.read_text() if project.audit.exists() else ""
    out["audit"] = {
        "records": len(audit_text.splitlines()),
        "lines": audit_text.splitlines(),
        **detect_text(audit_text),
    }
    history = project.history / "prior.md"
    out["history_projection"] = detect_text(history.read_text()) if history.exists() else None
    out["config_dirs"] = {}
    for prof in profiles:
        out["config_dirs"][prof.name] = {
            "config": scan_dir(prof.config_dir),
            "home": scan_dir(prof.home),
        }
    skip = (project.root / ".git", project.sidecar)
    out["project_tree"] = scan_dir(project.root, skip=skip)
    return out
