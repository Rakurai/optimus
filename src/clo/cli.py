"""JSON caller surface and detached exploration lifetime."""

import asyncio
import fcntl
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from loam.client import Refused
from loam.reader import Reader

from clo.mandate import describe, validate

Obj = dict[str, Any]


def now() -> str:
    return datetime.now(UTC).isoformat()


def save(path: Path, report: Obj) -> None:
    temp = path / "report.tmp"
    temp.write_text(json.dumps(report, allow_nan=False))
    temp.replace(path / "report.json")


def running(path: Path) -> bool:
    with (path / "worker.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def read(path: Path) -> Obj:
    report: Obj = json.loads((path / "report.json").read_text())
    if not report["ended_at"] and not running(path):
        report = json.loads((path / "report.json").read_text())
        if not report["ended_at"]:
            report["interruptions"].append("Worker exited without closing this exploration.")
            report["phase"] = "interrupted"
    return report


def start(root: Path, mandate: Obj) -> Obj:
    eid = uuid4().hex
    path = root / ".optimus" / "explorations" / eid
    path.mkdir(parents=True)
    report: Obj = {
        "id": eid,
        "mandate": mandate,
        "accepted_at": now(),
        "started_at": None,
        "ended_at": None,
        "phase": "accepted",
        "baseline": None,
        "tries": [],
        "last_assessment": None,
        "verdict": "inconclusive" if mandate["conditions"] else None,
        "alternatives": [mandate["start"]] if mandate["start"] else [],
        "usage": {"reasoning": [], "loam": {}},
        "limitations": [],
        "interruptions": [],
        "stop_reason": None,
        "explanation": None,
        "active": [],
    }
    with (path / "worker.lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        save(path, report)
        subprocess.Popen(
            [sys.executable, "-m", "clo.worker", str(root), eid, str(lock.fileno())],
            pass_fds=(lock.fileno(),),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return {"id": eid}


def listing(report: Obj) -> Obj:
    m = report["mandate"]
    return {
        "id": report["id"],
        "goal": m["goal"],
        "start": m["start"],
        "donor": m["donor"],
        "progress": {
            "tries": len(report["tries"]),
            "max_tries": m["max_tries"],
            "phase": report["phase"],
        },
        "stop_reason": report["stop_reason"],
    }


def dispatch(call: str, args: Obj) -> object:
    root = Path(args["project"])
    if not root.is_absolute():
        raise Refused([{"field": "project", "message": "Supply an absolute project directory."}])
    root = root.resolve()
    Reader(root)
    base = root / ".optimus" / "explorations"
    if call == "describe":
        return describe()
    if call == "start":
        return start(root, asyncio.run(validate(root, args["mandate"])))
    if call in {"read", "stop"}:
        eid = args["id"]
        path = base / eid
        if not eid or Path(eid).name != eid or eid == ".." or not (path / "report.json").exists():
            raise Refused([{"field": "id", "message": "Unknown exploration."}])
        report = read(path)
        if call == "read":
            return report
        if not report["ended_at"] and running(path):
            (path / "stop").touch()
        return {"id": eid}
    if call in {"list", "activity"}:
        entries = []
        for f in base.glob("*/report.json"):
            path = f.parent
            report = read(path)
            if call == "list":
                entries.append((report["accepted_at"], listing(report)))
            elif not report["ended_at"] and running(path):
                tries = report["tries"]
                entries.append(
                    (
                        report["accepted_at"],
                        {
                            "id": report["id"],
                            "state": "stopping" if (path / "stop").exists() else "running",
                            "phase": report["phase"],
                            "active": report["active"],
                            "try_number": len(tries)
                            if tries and not tries[-1]["ended_at"]
                            else None,
                        },
                    )
                )
        return [item for _, item in sorted(entries, key=lambda pair: pair[0], reverse=True)]
    raise ValueError("Expected describe, start, list, read, activity or stop.")


def main() -> None:
    try:
        result = dispatch(sys.argv[1], json.load(sys.stdin))
    except Exception as exc:
        errors = (
            exc.errors if isinstance(exc, Refused) else [{"field": "request", "message": str(exc)}]
        )
        sys.stdout.write(json.dumps({"errors": errors}) + "\n")
        raise SystemExit(1) from None
    sys.stdout.write(json.dumps(result) + "\n")
