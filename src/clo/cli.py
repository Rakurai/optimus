"""JSON caller surface and detached exploration lifetime."""

import asyncio
import fcntl
import json
import subprocess
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from loam.client import Refused
from loam.reader import Reader, ReaderError

from clo.mandate import describe, validate

Obj = dict[str, Any]
CALLS = frozenset({"describe", "start", "list", "read", "activity", "stop"})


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
    try:
        report: Obj = json.loads((path / "report.json").read_text())
        if not report["ended_at"] and not running(path):
            report = json.loads((path / "report.json").read_text())
            if not report["ended_at"]:
                report["interruptions"].append("Worker exited without closing this exploration.")
                report["phase"] = "interrupted"
        if report["id"] != path.name or not isinstance(report["accepted_at"], str):
            raise ValueError("Invalid report identity or timestamp.")
        return report
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise refusal("id", "Unreadable exploration report.") from exc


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
        "attainment": None,
        "verdict": "inconclusive" if mandate["conditions"] else None,
        "alternatives": [mandate["start"]] if mandate["start"] else [],
        "usage": {"reasoning": [], "loam": {}},
        "limitations": [],
        "interruptions": [],
        "stop_reason": None,
        "explanation": None,
        "active": [],
    }
    with (path / "worker.lock").open("wb") as lock, (path / "worker.log").open("ab") as log:
        fcntl.flock(lock, fcntl.LOCK_EX)
        save(path, report)
        subprocess.Popen(
            [sys.executable, "-m", "clo.worker", str(root), eid, str(lock.fileno())],
            pass_fds=(lock.fileno(),),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
    return {"id": eid}


def listing(report: Obj) -> Obj:
    m = report["mandate"]
    if not isinstance(m["goal"], str) or any(
        value is not None and not isinstance(value, str)
        for value in (m["start"], m["donor"], report["stop_reason"])
    ):
        raise refusal("id", "Unreadable exploration listing.")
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


def refusal(field: str, message: str) -> Refused:
    return Refused([{"field": field, "message": message}])


def project_dir(args: object) -> Path | None:
    """The named absolute project directory, or None when the request does not supply one."""
    project = args.get("project") if isinstance(args, dict) else None
    if isinstance(project, str) and Path(project).is_absolute():
        return Path(project).resolve()
    return None


def dispatch(call: str, args: object) -> object:
    if call not in CALLS:
        raise refusal("call", f"Expected one of {', '.join(sorted(CALLS))}.")
    if not isinstance(args, dict):
        raise refusal("request", "Supply one JSON object.")
    root = project_dir(args)
    if root is None:
        raise refusal("project", "Supply an absolute project directory.")
    try:
        Reader(root)
    except ReaderError as exc:
        raise refusal("project", str(exc)) from exc
    base = root / ".optimus" / "explorations"
    if call == "describe":
        return describe()
    if call == "start":
        return start(root, asyncio.run(validate(root, args.get("mandate"))))
    if call in {"read", "stop"}:
        eid = args.get("id")
        if not isinstance(eid, str):
            raise refusal("id", "Supply the exploration ID.")
        path = base / eid
        if not eid or Path(eid).name != eid or eid == ".." or not (path / "report.json").exists():
            raise refusal("id", "Unknown exploration.")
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
            if call == "list":
                try:
                    report = read(path)
                    entries.append((report["accepted_at"], listing(report)))
                except (Refused, KeyError, TypeError):
                    entries.append(
                        (
                            "",
                            {
                                "id": path.name,
                                "goal": "Unreadable report",
                                "error": "Unreadable report",
                            },
                        )
                    )
                continue
            if not (path / "worker.lock").exists() or not running(path):
                continue
            report = read(path)
            if not report["ended_at"]:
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
    raise AssertionError(call)


def read_request() -> object:
    try:
        return json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError as exc:
        raise refusal("request", "Supply one UTF-8 JSON object on stdin.") from exc


def record_bug(exc: Exception, call: str, args: object) -> str | None:
    """Save a local diagnostic holding the exception type and code locations, never its text."""
    root = project_dir(args)
    if root is None:
        return None
    diagnostic = uuid4().hex[:12]
    frames = [
        f"{Path(f.filename).name}:{f.lineno} {f.name}"
        for f in traceback.extract_tb(exc.__traceback__)
    ]
    entry = {
        "id": diagnostic,
        "at": now(),
        "call": call,
        "error": type(exc).__name__,
        "frames": frames,
    }
    try:
        folder = root / ".optimus" / "diagnostics"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{diagnostic}.json").write_text(json.dumps(entry, indent=2))
    except OSError:
        return None
    return diagnostic


def finish(result: object, code: int) -> NoReturn:
    sys.stdout.write(json.dumps(result) + "\n")
    sys.exit(code)


def main() -> None:
    call = sys.argv[1] if len(sys.argv[1:]) == 1 else ""
    args: object = None
    try:
        args = read_request()
        result = dispatch(call, args)
    except Refused as exc:
        finish({"errors": exc.errors}, 1)
    except Exception as exc:
        diagnostic = record_bug(exc, call, args)
        where = (
            f"Diagnostic {diagnostic} is saved under .optimus/diagnostics in the project."
            if diagnostic
            else "No local diagnostic could be saved."
        )
        sys.stderr.write(f"clo {call}: unexpected {type(exc).__name__}. {where}\n")
        finish({"errors": [{"field": "internal", "message": f"Unexpected fault. {where}"}]}, 2)
    finish(result, 0)
