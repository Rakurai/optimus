"""One sequential exploration. Only this process writes its report."""

import asyncio
import os
import sys
from collections.abc import Coroutine, Iterable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from httpx import HTTPError
from loam.client import Client, Refused
from loam.models import Change, Observation, Record, Run
from loam.reader import Reader, ReaderError

from clo.cli import Obj, now, read, record_bug, save
from clo.evidence import assess, baseline_error, evidence, scope_files
from clo.mandate import extend
from clo.reasoning import reason
from clo.session import RESOURCE_SERVER

type WorkKind = Literal["change", "baseline", "observe"]


class HaltError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def successful(run: Run) -> bool:
    return any(s.outcome == "completed" for s in run.samples)


def resource_server(entries: list[Obj]) -> Obj | None:
    """The project's read-only ComfyUI equipment server, for the proposer alone."""
    for entry in entries:
        server = entry.get("server")
        if (
            entry.get("effect") == "read"
            and entry.get("name") == RESOURCE_SERVER
            and isinstance(server, dict)
        ):
            return server
    return None


class Search:
    def __init__(self, root: Path, eid: str):
        self.root = root
        self.path = root / ".optimus" / "explorations" / eid
        self.report = read(self.path)
        self.m = self.report["mandate"]
        self.project = str(root)
        self.reader = Reader(root)
        self.client = Client()
        self.guidance: list[str] = []
        self.resource: Obj | None = None
        self.methods: list[Obj] = []
        self.scope: tuple[WorkKind, str] | None = None
        self.last_read: dict[str, Record] = {}
        self.basis = self.m["start"]
        self.rubric = self.m["rubric"]
        self.baseline: list[Obj] = []
        self.trial: Obj = {}
        self.first = self.m["first_idea"]
        self.poll = 0.25
        self.settle_seconds = 10.0

    def publish(self, phase: str) -> None:
        self.report["phase"] = phase
        save(self.path, self.report)

    def check(self) -> None:
        if (self.path / "stop").exists():
            raise HaltError("operator", "Operator requested stop.")
        if self.m["seconds"] is not None:
            elapsed = datetime.now(UTC) - datetime.fromisoformat(self.report["accepted_at"])
            if elapsed.total_seconds() >= self.m["seconds"]:
                raise HaltError("budget", "Exploration time exhausted.")

    async def think(self, role: str, context: Obj) -> Obj:
        self.check()
        self.publish(role)
        context.update(
            guidance=self.guidance,
            first_idea_pending=self.first,
            rubric=context.get("rubric", self.rubric),
            mandate=self.m,
            baseline=self.baseline,
            tries=[
                {
                    k: t[k]
                    for k in (
                        "number",
                        "basis",
                        "change",
                        "prescription",
                        "reason",
                        "outcome",
                        "lesson",
                        "assessments",
                        "diagnostics",
                        "runs",
                        "observations",
                    )
                }
                for t in self.report["tries"]
            ],
        )
        if role == "proposer" and self.resource:
            context["resource_server"] = self.resource
        if role == "interpreter":
            for item in context["tries"]:
                item.pop("reason")
            context["requested_intervention"] = self.report["tries"][
                context.get("reconsidering", len(self.report["tries"])) - 1
            ]["prescription"]
        return await self.interruptible(reason(self.root, self.report, role, context))

    async def interruptible[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Cancel reads and reasoning promptly. Acceptance replies must return their IDs."""
        task = asyncio.create_task(work)
        try:
            while not task.done():
                timeout = 0.15
                if self.m["seconds"] is not None:
                    elapsed = (
                        datetime.now(UTC) - datetime.fromisoformat(self.report["accepted_at"])
                    ).total_seconds()
                    timeout = min(timeout, max(0.0, self.m["seconds"] - elapsed))
                await asyncio.wait({task}, timeout=timeout)
                self.check()
            return task.result()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def references(self) -> list[str]:
        return list(
            dict.fromkeys(c["reference"] for c in self.m["conditions"] if c.get("reference"))
        )

    def limits(self, rubric: Obj) -> Obj:
        keys = {"seconds", "adapter"}
        questions = rubric.get("questions")
        if isinstance(questions, list) and any(
            isinstance(q, dict) and q.get("method") == "judge" for q in questions
        ):
            keys.add("agent_turns")
        return {k: v for k, v in self.m["work_limits"].items() if k in keys}

    def execution(self) -> Obj:
        return {
            "count": self.m["samples"],
            "inputs": self.m["execution_inputs"],
            "scoring": self.rubric,
        }

    def collect(self, kind: WorkKind, scope: str, known: set[str]) -> list[Record]:
        """Refresh each owned record independently, even if a parent is unreadable."""
        reader = Reader(self.root, snapshot=True)
        if kind == "observe":
            return [reader.observation(scope)]
        records: list[Record] = []
        run = None
        if kind == "change":
            with suppress(ReaderError):
                records.append(reader.change(scope))
                run = next((r for r in reader.runs(scope) if r.origin == "construction"), None)
            if not records:
                for rid in known - {scope}:
                    with suppress(ReaderError):
                        candidate = reader.run(rid)
                        if candidate.change == scope and candidate.origin == "construction":
                            run = candidate
                            break
        else:
            with suppress(ReaderError):
                run = reader.run(scope)
        if run:
            records.append(run)
        # The run filter requires a readable run. Match source_run directly instead.
        sources = {scope} if kind == "baseline" else known - {scope}
        if run:
            sources.add(run.id)
        if sources:
            records.extend(
                o for o in reader.observations() if o.source_run in sources or o.id in known
            )
        return records

    async def refresh(
        self, kind: WorkKind, scope: str, signaled: tuple[str, ...] = ()
    ) -> list[Record]:
        known = set(self.last_read).union(signaled)
        return await asyncio.to_thread(self.collect, kind, scope, known)

    def reconcile(self, kind: WorkKind, records: list[Record]) -> Run | None:
        """Keep a completed alternative available from its first successful sample."""
        # Scans omit unreadable records. Retain the last readable version for the
        # report, but confirm settlement only from the current snapshot.
        self.last_read.update((r.id, r) for r in records)
        records = list(self.last_read.values())
        usage = self.report["usage"]["loam"]
        for rec in records:
            usage[rec.id] = [u.model_dump() for u in rec.usage]
        if kind == "observe":
            return None
        run = next((r for r in records if isinstance(r, Run)), None)
        if run and run.limitation and run.limitation not in self.report["limitations"]:
            self.report["limitations"].append(run.limitation)
        observations = [o.id for o in records if isinstance(o, Observation)]
        if kind == "change":
            primary = self.last_read.get(self.trial["change"])
            self.trial.update(
                runs=[run.id] if run else [],
                observations=observations,
                diagnostics=[d.model_dump() for r in records for d in r.diagnostics],
                usage={r.id: usage[r.id] for r in records},
            )
            if (
                isinstance(primary, Change)
                and primary.outcome == "completed"
                and run
                and successful(run)
            ):
                self.trial["outcome"] = "completed"
                if primary.id not in self.report["alternatives"]:
                    self.report["alternatives"].append(primary.id)
        else:
            self.report["baseline"]["observations"] = observations
        return run

    @staticmethod
    def pending(
        owned: set[str], live: Iterable[str], records: list[Record]
    ) -> tuple[list[str], list[str]]:
        """Activity can outlast publication. Require a readable terminal record as well."""
        finished = {r.id for r in records if not r.unfinished}
        return [rid for rid in live if rid in owned], sorted(owned - finished)

    async def settle(self, kind: WorkKind, scope: str) -> None:
        """Stop acknowledges a signal. Pending terminal writes may still be live."""
        interruptions = self.report["interruptions"]
        signaled: tuple[str, ...] = ()
        try:
            async with asyncio.timeout(2):
                reply = await self.client.stop(self.project, scope)
            if kind == "change":
                signaled = tuple(reply["signaled"])
            async with asyncio.timeout(self.settle_seconds):
                while True:
                    live = [x["id"] for x in await self.client.activity(self.project)]
                    records = await self.refresh(kind, scope, signaled)
                    self.reconcile(kind, records)
                    # Loam may continue attached scoring after a standalone Execute stops.
                    owned = {scope}
                    if kind == "change":
                        owned.update(signaled)
                        owned.update(self.last_read)
                    active, unfinished = self.pending(owned, live, records)
                    if not active:
                        if unfinished:
                            interruptions.append(
                                f"Stop of {scope} unconfirmed. No readable final record for "
                                f"{', '.join(unfinished)}."
                            )
                        return
                    self.report["active"] = active
                    self.publish("stopping")
                    await asyncio.sleep(self.poll)
        except (HTTPError, Refused, ReaderError, OSError) as exc:
            interruptions.append(f"Stop of {scope} unconfirmed: {type(exc).__name__}")
        # Preserve partial evidence even when the service could not confirm cancellation.
        try:
            async with asyncio.timeout(2):
                self.reconcile(kind, await self.refresh(kind, scope, signaled))
        except (ReaderError, OSError, TimeoutError) as exc:
            interruptions.append(f"Evidence refresh for {scope} failed: {type(exc).__name__}")

    async def follow(self, kind: WorkKind, scope: str, phase: str) -> Run | None:
        """Follow ownership edges, ignoring unrelated executions and independent scoring."""
        self.last_read.clear()
        self.scope = kind, scope
        self.report["active"] = [scope]
        self.publish(phase)
        while True:
            self.check()
            live = {
                x["id"]: x for x in await self.interruptible(self.client.activity(self.project))
            }
            records = await self.interruptible(self.refresh(kind, scope))
            self.check()
            run = self.reconcile(kind, records)
            active, unfinished = self.pending({scope, *self.last_read}, live, records)
            self.report["active"] = active
            self.publish(live[active[0]]["phase"] if active else kind)
            if not active:
                if unfinished:
                    raise HaltError(
                        "failure",
                        f"No live owner or readable final record for {', '.join(unfinished)}.",
                    )
                self.scope = None
                return run
            await self.interruptible(asyncio.sleep(self.poll))

    async def reductions(self, run_id: str, observations: list[str], rubric: Obj) -> list[Obj]:
        values = await self.interruptible(
            asyncio.to_thread(evidence, self.root, rubric, run_id, observations)
        )
        for item in values:
            if item["missing"]:
                note = f"{run_id}: {item['question']['id']} missing {item['missing']} of {item['total']} answers."
                if note not in self.report["limitations"]:
                    self.report["limitations"].append(note)
        return values

    async def benchmark(self) -> None:
        self.check()
        self.publish("baseline")
        result = await self.client.execute(
            self.project,
            {
                "change": self.basis,
                "execution": self.execution(),
                "limits": self.limits(self.rubric),
            },
        )
        b = self.report["baseline"] = {"run": result["id"], "observations": [], "evidence": []}
        run = await self.follow("baseline", result["id"], "baseline")
        if not run or not successful(run):
            raise HaltError(
                "failure",
                "The baseline produced no completed sample. "
                + (run.limitation if run and run.limitation else ""),
            )
        self.baseline = b["evidence"] = await self.reductions(
            run.id, b["observations"], self.rubric
        )
        problem = baseline_error(self.m, self.baseline)
        if problem:
            raise HaltError("failure", problem)

    async def extra(self, requests: list[Obj]) -> list[str]:
        observed = []
        for req in requests:
            self.check()
            try:
                result = await self.client.observe(
                    self.project,
                    {
                        "subjects": req["subjects"],
                        "rubric": req["rubric"],
                        "limits": self.limits(req["rubric"]),
                    },
                )
            except Refused as exc:
                self.report["limitations"].append(f"Optional observation declined: {exc}")
                continue
            self.report.setdefault("observations", []).append(result["id"])
            await self.follow("observe", result["id"], "observing")
            observed.append(result["id"])
        if observed:
            await self.reconsider(observed)
        return observed

    async def reconsider(self, observed: list[str]) -> None:
        """Attach only explicit new observations that touch a previous try."""
        reader = Reader(self.root, snapshot=True)
        new = set(observed)
        for t in self.report["tries"]:
            if t["outcome"] != "completed":
                continue
            run_id = t["runs"][0]
            related = await self.interruptible(asyncio.to_thread(reader.observations, run=run_id))
            touched = [o.id for o in related if o.id in new]
            if not touched:
                continue
            t["observations"].extend(touched)
            # Include this try's independent questions, never a later try's additions.
            rubric = t["rubric"]
            for oid in t["observations"]:
                if oid in self.report["observations"]:
                    observation = await self.interruptible(
                        asyncio.to_thread(reader.observation, oid)
                    )
                    extra = observation.rubric.model_dump(mode="json")
                    rubric = extend(
                        rubric,
                        {
                            "add_questions": extra["questions"],
                            "add_summaries": extra["summaries"],
                        },
                    )
            values = await self.reductions(run_id, t["observations"], rubric)
            interpretation = await self.think(
                "interpreter",
                {
                    "actual": t["change"],
                    "run": run_id,
                    "evidence": values,
                    "rubric": rubric,
                    "reconsidering": t["number"],
                    "new_observations": touched,
                    "references": self.references(),
                },
            )
            interpretation["reason"] = (
                "New observations " + ", ".join(touched) + ". " + interpretation["lesson"]
            )
            await self.record_assessment(t, values, interpretation)
        self.halt_if_attained()

    def halt_if_attained(self) -> None:
        if attained := self.report["attainment"]:
            raise HaltError(
                "target", f"All required conditions hold on try {attained['try_number']}."
            )

    async def record_assessment(self, t: Obj, values: list[Obj], interpretation: Obj) -> None:
        interpretation["scope_files"] = await self.interruptible(
            asyncio.to_thread(scope_files, self.reader, t["runs"][0])
        )
        assessment = assess(self.m, values, self.baseline, interpretation)
        t["assessments"].append(assessment)
        attained = self.report["attainment"]
        if not attained and assessment["verdict"] == "met":
            self.report["attainment"] = {"try_number": t["number"], "assessment": assessment}
        self.report.update(
            last_assessment=assessment, verdict="met" if attained else assessment["verdict"]
        )

    async def attempt(self) -> None:
        m = self.m
        refs = list(dict.fromkeys([*m["references"], *([m["donor"]] if m["donor"] else [])]))
        proposal = await self.think(
            "proposer",
            {
                "basis": self.basis,
                "references": refs,
                "methods": self.methods,
            },
        )
        if proposal.get("stop_reason"):
            raise HaltError("strategic", proposal["stop_reason"])
        parent = proposal.get("basis", self.basis)
        if parent is None and m["start"] is not None:
            raise HaltError(
                "failure", "The proposed fresh root is outside the authorized starting lineage."
            )
        try:
            self.rubric = extend(self.rubric, proposal)
        except Refused as exc:
            self.report["limitations"].append(f"Optional rubric extension declined: {exc}")
        observations = await self.extra(proposal.get("observe") or [])
        instruction = proposal["instruction"]
        if self.first and self.first not in instruction:
            instruction = self.first + "\n" + instruction
        self.check()
        trials = self.report["tries"]
        self.trial = t = {
            "number": len(trials) + 1,
            "started_at": now(),
            "ended_at": None,
            "basis": parent,
            "references": refs,
            "prescription": instruction,
            "reason": proposal["reason"],
            "rubric": self.rubric,
            "change": None,
            "runs": [],
            "observations": [],
            "outcome": None,
            "diagnostics": [],
            "lesson": None,
            "assessments": [],
            "usage": {},
        }
        trials.append(t)
        self.publish("submitting")
        request = {
            "parent": parent,
            "references": refs,
            "source": {"kind": "instruction", "instruction": instruction},
            "context": m["context"],
            "inputs": m["inputs"],
            "controls": m["controls"],
            "summary": None,
            "rubric": self.rubric,
            "execution": self.execution(),
            "limits": m["work_limits"],
        }
        try:
            result = await self.client.change(self.project, request)
        except Refused as exc:
            t.update(outcome="refused", diagnostics=exc.errors, ended_at=now(), lesson=str(exc))
            return
        t["change"] = result["id"]
        run = await self.follow("change", result["id"], "construction")
        done = t["outcome"] == "completed"
        if done:
            self.basis = t["change"]
            self.first = None
        t["outcome"] = "completed" if done else "failed"
        values = await self.reductions(run.id, t["observations"], t["rubric"]) if run else []
        context = {
            "actual": t["change"],
            "run": run.id if run else None,
            "evidence": values,
            "previous_observations": observations,
            "references": self.references(),
        }
        interpretation = await self.think("interpreter", context)
        t.update(lesson=interpretation["lesson"], ended_at=now())
        if done:
            await self.record_assessment(t, values, interpretation)
            self.halt_if_attained()

    async def run(self) -> None:
        r = self.report
        r["started_at"] = now()
        try:
            self.check()
            entries = await self.interruptible(self.client.equipment(self.project))
            description = await self.interruptible(
                self.client.describe(self.reader.project.adapter)
            )
            self.methods = description.get("methods", [])
            self.resource = resource_server(entries)
            self.guidance = [
                e["guidance"]
                for e in entries
                if e.get("effect") == "read" and isinstance(e.get("guidance"), str)
            ]
            if any(c.get("relative") for c in self.m["conditions"]):
                await self.benchmark()
            while len(r["tries"]) < self.m["max_tries"]:
                self.trial = {}
                await self.attempt()
            raise HaltError("budget", "Try budget exhausted.")
        except HaltError as exc:
            r.update(stop_reason=exc.code, explanation=str(exc))
        except Refused as exc:
            r.update(stop_reason="failure", explanation=f"Loam declined this request: {exc}")
        except Exception as exc:
            diagnostic = record_bug(exc, "worker", {"project": self.project})
            r.update(
                stop_reason="failure", explanation=f"{type(exc).__name__}. Diagnostic {diagnostic}."
            )
        finally:
            if self.scope:
                try:
                    await self.settle(*self.scope)
                except Exception as exc:
                    # Cleanup must not prevent final publication or replace the original reason.
                    diagnostic = record_bug(exc, "settle", {"project": self.project})
                    note = f"Stop of {self.scope[1]} unconfirmed: {type(exc).__name__}."
                    if diagnostic:
                        note += f" Diagnostic {diagnostic}."
                    r["interruptions"].append(note)
            if self.trial and not self.trial["ended_at"]:
                t = self.trial
                t["ended_at"] = now()
                if not t["outcome"]:
                    t["outcome"] = "failed" if r["stop_reason"] == "failure" else "stopped"
            r.update(ended_at=now(), active=[])
            self.scope = None
            self.publish("ended")


if __name__ == "__main__":
    asyncio.run(Search(Path(sys.argv[1]), sys.argv[2]).run())
    os.close(int(sys.argv[3]))
