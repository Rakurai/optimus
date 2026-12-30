"""One sequential exploration. Only this process writes its report."""

import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from loam.client import Client, Refused
from loam.models import Record, Run
from loam.reader import Reader

from clo.cli import Obj, now, read, save
from clo.evidence import assess, baseline_error, evidence
from clo.mandate import extend
from clo.reasoning import reason


class HaltError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def successful(run: Run) -> bool:
    return any(s.outcome == "completed" for s in run.samples)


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
        self.scope: str | None = None
        self.basis = self.m["start"]
        self.rubric = self.m["rubric"]
        self.baseline: list[Obj] = []
        self.trial: Obj = {}
        self.first = self.m["first_idea"]

    def publish(self, phase: str) -> None:
        if self.scope and not self.report["active"]:
            self.report["active"] = [self.scope]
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
            exploration=self.report["id"],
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
                        "diagnostics",
                        "runs",
                        "observations",
                    )
                }
                for t in self.report["tries"]
            ],
        )
        task = asyncio.create_task(reason(self.root, self.report, role, context))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.15)
                self.check()
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def limits(self, rubric: Obj) -> Obj:
        keys = {"seconds", "adapter"}
        if any(q.get("method") == "judge" for q in rubric["questions"]):
            keys.add("agent_turns")
        return {k: v for k, v in self.m["work_limits"].items() if k in keys}

    def execution(self) -> Obj:
        return {
            "count": self.m["samples"],
            "inputs": self.m["execution_inputs"],
            "scoring": self.rubric,
        }

    async def follow(self, kind: str, entry: Obj) -> Run | None:
        """Follow ownership edges, ignoring unrelated executions and independent scoring."""
        while True:
            self.check()
            live = {x["id"]: x for x in await self.client.activity(self.project)}
            records: list[Record] = []
            run = None
            if kind == "change":
                c = self.reader.change(entry["change"])
                records.append(c)
                run = next((r for r in self.reader.runs(c.id) if r.origin == "construction"), None)
                entry["runs"] = [run.id] if run else []
            elif kind == "baseline":
                run = self.reader.run(entry["run"])
            if run:
                records.append(run)
                for o in self.reader.observations(run=run.id):
                    if o.source_run == run.id and o.id not in entry["observations"]:
                        entry["observations"].append(o.id)
            records.extend(self.reader.observation(oid) for oid in entry["observations"])
            for rec in records:
                self.report["usage"]["loam"][rec.id] = [u.model_dump() for u in rec.usage]
            if self.trial:
                self.trial["diagnostics"] = [d.model_dump() for r in records for d in r.diagnostics]
                self.trial["usage"] = {r.id: self.report["usage"]["loam"][r.id] for r in records}
            active = [r.id for r in records if r.id in live]
            self.report["active"] = active
            self.publish(live[active[0]]["phase"] if active else kind)
            if not active:
                if any(r.unfinished for r in records):
                    raise HaltError("failure", "Unfinished Loam work has no live owner.")
                self.scope = None
                self.report["active"] = []
                return run
            await asyncio.sleep(0.25)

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
        self.scope = result["id"]
        b = self.report["baseline"] = {"run": self.scope, "observations": [], "evidence": []}
        self.publish("baseline")
        run = await self.follow("baseline", b)
        if not run or not successful(run):
            raise HaltError("failure", "The baseline produced no completed sample.")
        self.baseline = b["evidence"] = evidence(self.root, self.rubric, run.id, b["observations"])
        problem = baseline_error(self.m, self.baseline)
        if problem:
            raise HaltError("failure", problem)

    def source(self, cid: str) -> Obj:
        c = self.reader.change(cid)
        return {
            "id": cid,
            "artifact": c.artifact,
            "summary": c.summary,
            "diff": [d.model_dump() for d in c.diff],
            "controls": c.controls,
            "rubric": c.rubric.model_dump(),
            "references": c.references,
        }

    async def extra(self, requests: list[Obj]) -> list[Obj]:
        observed = []
        for req in requests:
            self.check()
            result = await self.client.observe(
                self.project,
                {
                    "subjects": req["subjects"],
                    "rubric": req["rubric"],
                    "limits": self.limits(req["rubric"]),
                },
            )
            self.scope = result["id"]
            self.report.setdefault("observations", []).append(self.scope)
            self.publish("observing")
            await self.follow("observe", {"observations": [result["id"]]})
            observed.append(self.reader.observation(result["id"]).model_dump())
        if observed:
            await self.reconsider(observed)
        return observed

    async def reconsider(self, observed: list[Obj]) -> None:
        """Attach only explicit new observations that touch a previous try."""
        new = {o["id"] for o in observed}
        for t in self.report["tries"]:
            if t["outcome"] != "completed":
                continue
            run_id = t["runs"][0]
            touched = [o.id for o in self.reader.observations(run=run_id) if o.id in new]
            if not touched:
                continue
            t["observations"].extend(touched)
            values = evidence(self.root, self.rubric, run_id, t["observations"])
            interpretation = await self.think(
                "interpreter",
                {
                    "actual": self.source(t["change"]),
                    "run": self.reader.run(run_id).model_dump(),
                    "evidence": values,
                    "reconsidering": t["number"],
                    "new_observations": touched,
                    "references": [
                        self.source(c["reference"])
                        for c in self.m["conditions"]
                        if c.get("reference")
                    ],
                },
            )
            interpretation["reason"] = (
                "New observations " + ", ".join(touched) + ". " + interpretation["lesson"]
            )
            self.record_assessment(t, values, interpretation)

    def record_assessment(self, t: Obj, values: list[Obj], interpretation: Obj) -> None:
        assessment = assess(self.m, values, self.baseline, interpretation)
        t["assessments"].append(assessment)
        self.report.update(last_assessment=assessment, verdict=assessment["verdict"])
        if assessment["verdict"] == "met":
            raise HaltError("target", "All required conditions hold on this try.")

    async def attempt(self) -> None:
        m = self.m
        refs = list(dict.fromkeys([*m["references"], *([m["donor"]] if m["donor"] else [])]))
        proposal = await self.think(
            "proposer",
            {
                "basis": self.source(self.basis) if self.basis else None,
                "references": [self.source(cid) for cid in refs],
                "rubric": self.rubric,
            },
        )
        if proposal.get("stop_reason"):
            raise HaltError("strategic", proposal["stop_reason"])
        parent = proposal.get("basis") or self.basis
        self.rubric = extend(self.rubric, proposal)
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
            "context": "\n".join((m["goal"], m["scope"], m["context"])),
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
        self.scope = t["change"] = result["id"]
        self.publish("construction")
        run = await self.follow("change", t)
        c = self.reader.change(t["change"])
        done = bool(c.outcome == "completed" and run and successful(run))
        if done:
            self.basis = c.id
            self.first = None
            self.report["alternatives"].append(c.id)
        t["outcome"] = "completed" if done else "failed"
        if run and run.limitation:
            self.report["limitations"].append(run.limitation)
        values = evidence(self.root, self.rubric, run.id, t["observations"]) if run else []
        context = {
            "actual": self.source(c.id),
            "run": run.model_dump() if run else None,
            "evidence": values,
            "previous_observations": observations,
            "references": [
                self.source(x["reference"]) for x in m["conditions"] if x.get("reference")
            ],
        }
        interpretation = await self.think("interpreter", context)
        t.update(lesson=interpretation["lesson"], ended_at=now())
        if done:
            self.record_assessment(t, values, interpretation)

    async def run(self) -> None:
        r = self.report
        r["started_at"] = now()
        try:
            self.check()
            entries = await self.client.equipment(self.project)
            self.guidance = [e["guidance"] for e in entries if e.get("guidance")]
            if any(c.get("relative") for c in self.m["conditions"]):
                await self.benchmark()
            while len(r["tries"]) < self.m["max_tries"]:
                self.trial = {}
                await self.attempt()
            raise HaltError("budget", "Try budget exhausted.")
        except HaltError as exc:
            r.update(stop_reason=exc.code, explanation=str(exc))
        except Exception as exc:
            r.update(stop_reason="failure", explanation=f"{type(exc).__name__}: {exc}")
        finally:
            if self.scope:
                try:
                    await self.client.stop(self.project, self.scope)
                except Exception as exc:
                    r["interruptions"].append(f"Stop of {self.scope} unconfirmed: {exc}")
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
