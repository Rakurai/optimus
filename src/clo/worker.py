"""One sequential exploration. Only this process writes its report."""

import asyncio
import os
import sys
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loam.client import Client, Refused
from loam.models import Record, Run
from loam.reader import Reader, ReaderError

from clo.cli import Obj, now, read, record_bug, save
from clo.evidence import assess, baseline_error, evidence, scope_files
from clo.mandate import extend
from clo.reasoning import reason
from clo.session import RESOURCE_SERVER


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
        self.scope: str | None = None
        self.basis = self.m["start"]
        self.rubric = self.m["rubric"]
        self.baseline: list[Obj] = []
        self.trial: Obj = {}
        self.first = self.m["first_idea"]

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

    def reconcile(self, kind: str, entry: Obj) -> tuple[Run | None, list[Record]]:
        """Keep a completed alternative available from its first successful sample."""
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
        if run and run.limitation and run.limitation not in self.report["limitations"]:
            self.report["limitations"].append(run.limitation)
        if kind == "change" and c.outcome == "completed" and run and successful(run):
            entry["outcome"] = "completed"
            if c.id not in self.report["alternatives"]:
                self.report["alternatives"].append(c.id)
        return run, records

    def reconcile_stop(self) -> None:
        if not self.scope:
            return
        if self.trial.get("change") == self.scope:
            self.reconcile("change", self.trial)
        elif self.report["baseline"] and self.report["baseline"]["run"] == self.scope:
            self.reconcile("baseline", self.report["baseline"])
        else:
            self.reconcile("observe", {"observations": [self.scope]})

    async def follow(self, kind: str, entry: Obj) -> Run | None:
        """Follow ownership edges, ignoring unrelated executions and independent scoring."""
        while True:
            self.check()
            live = {
                x["id"]: x for x in await self.interruptible(self.client.activity(self.project))
            }
            run, records = self.reconcile(kind, entry)
            active = [r.id for r in records if r.id in live]
            self.report["active"] = active
            self.publish(live[active[0]]["phase"] if active else kind)
            if not active:
                if any(r.unfinished for r in records):
                    raise HaltError("failure", "Unfinished Loam work has no live owner.")
                self.scope = None
                self.report["active"] = []
                return run
            await self.interruptible(asyncio.sleep(0.25))

    def reductions(self, run_id: str, observations: list[str], rubric: Obj) -> list[Obj]:
        values = evidence(self.root, rubric, run_id, observations)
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
        self.scope = result["id"]
        self.report["active"] = [self.scope]
        b = self.report["baseline"] = {"run": self.scope, "observations": [], "evidence": []}
        self.publish("baseline")
        run = await self.follow("baseline", b)
        if not run or not successful(run):
            raise HaltError(
                "failure",
                "The baseline produced no completed sample. "
                + (run.limitation if run and run.limitation else ""),
            )
        self.baseline = b["evidence"] = self.reductions(run.id, b["observations"], self.rubric)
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
            self.scope = result["id"]
            self.report["active"] = [self.scope]
            self.report.setdefault("observations", []).append(self.scope)
            self.publish("observing")
            await self.follow("observe", {"observations": [result["id"]]})
            observed.append(result["id"])
        if observed:
            await self.reconsider(observed)
        return observed

    async def reconsider(self, observed: list[str]) -> None:
        """Attach only explicit new observations that touch a previous try."""
        new = set(observed)
        for t in self.report["tries"]:
            if t["outcome"] != "completed":
                continue
            run_id = t["runs"][0]
            touched = [o.id for o in self.reader.observations(run=run_id) if o.id in new]
            if not touched:
                continue
            t["observations"].extend(touched)
            # Include this try's independent questions, never a later try's additions.
            rubric = t["rubric"]
            for oid in t["observations"]:
                if oid in self.report["observations"]:
                    extra = self.reader.observation(oid).rubric.model_dump(mode="json")
                    rubric = extend(
                        rubric,
                        {
                            "add_questions": extra["questions"],
                            "add_summaries": extra["summaries"],
                        },
                    )
            values = self.reductions(run_id, t["observations"], rubric)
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
        self.scope = t["change"] = result["id"]
        self.report["active"] = [self.scope]
        self.publish("construction")
        run = await self.follow("change", t)
        c = self.reader.change(t["change"])
        done = bool(c.outcome == "completed" and run and successful(run))
        if done:
            self.basis = c.id
            self.first = None
        t["outcome"] = "completed" if done else "failed"
        values = self.reductions(run.id, t["observations"], t["rubric"]) if run else []
        context = {
            "actual": c.id,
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
                    async with asyncio.timeout(2):
                        await self.client.stop(self.project, self.scope)
                except Exception as exc:
                    r["interruptions"].append(
                        f"Stop of {self.scope} unconfirmed: {type(exc).__name__}"
                    )
                try:
                    self.reconcile_stop()
                except (ReaderError, OSError) as exc:
                    r["interruptions"].append(
                        f"Evidence refresh for {self.scope} failed: {type(exc).__name__}"
                    )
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
