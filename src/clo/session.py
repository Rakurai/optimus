"""Short names in a single conversation. Only decoded references leave this boundary."""

import base64
import mimetypes
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from claude_agent_sdk import create_sdk_mcp_server, tool
from loam.catalog import author_question, authoring_description, authoring_schema
from loam.client import Refused
from loam.models import Question
from loam.reader import Reader
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clo.evidence import scope_files
from clo.mandate import extend

type Obj = dict[str, Any]


class Reply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class Proposal(Reply):
    action: Literal["try", "stop"]
    why: str = Field(min_length=1)
    basis: str | None = None
    change: str | None = None


class Judgment(Reply):
    condition: int
    result: Literal["met", "unmet", "inconclusive"]
    why: str = Field(min_length=1)
    cite: list[str]


class Lesson(Reply):
    lesson: str = Field(min_length=1)


class Interpretation(Lesson):
    judgments: list[Judgment]


class Addition(Reply):
    method: str
    output: str
    parameters: Obj = {}
    summaries: list[Obj] = []
    subjects: list[str] = []


class Session:
    def __init__(self, root: Path, role: str, context: Obj):
        self.reader = Reader(root, snapshot=True)
        self.role = role
        self.methods: list[Obj] = context.get("methods", [])
        self.files: dict[str, str] = {}
        self.ids: dict[str, str] = {}
        self.subjects: dict[str, Obj] = {}
        self.answers: dict[str, str] = {}
        self.citations: set[str] = set()
        self.additions: Obj = {}
        m = context["mandate"]
        self.rubric = context.get("rubric", m["rubric"])
        self.bases: dict[str, str | None] = (
            {"start": m["start"]} if m["start"] else {"scratch": None}
        )
        if m["start"]:
            self.ids["start"] = m["start"]
        for t in context["tries"]:
            if t["change"]:
                label = f"t{t['number']}"
                self.ids[label] = t["change"]
                if t["outcome"] == "completed":
                    self.bases[label] = t["change"]
        if role == "proposer":
            for i, c in enumerate(context["references"], 1):
                self.ids[f"ref{i}"] = c
        self.indices = [i for i, c in enumerate(m["conditions"]) if c["type"] == "interpretive"]
        self.prompt = self.project(context)

    def label(self, prefix: str, value: str) -> str:
        for key, v in self.ids.items():
            if v == value:
                return key
        label = f"{prefix}{1 + sum(k.startswith(prefix) and k[len(prefix) :].isdigit() for k in self.ids)}"
        self.ids[label] = value
        return label

    def file(self, path: str) -> str:
        for key, v in self.files.items():
            if v == path:
                return key
        key = f"f{len(self.files) + 1}"
        self.files[key] = path
        return key

    def source(self, cid: str) -> Obj:
        c = self.reader.change(cid)
        view: Obj = {
            "change": self.label("c", cid),
            "summary": c.summary,
            "diff": [d.model_dump() for d in c.diff],
        }
        if c.artifact:
            p = self.reader.root / c.artifact
            view["artifact"] = (
                [
                    self.file(f.relative_to(self.reader.root).as_posix())
                    for f in p.rglob("*")
                    if f.is_file()
                ]
                if p.is_dir()
                else self.file(c.artifact)
            )
        return view

    def subject(self, kind: str, ident: str) -> str:
        key = self.label({"run": "r", "sample": "s", "output": "u"}[kind], ident)
        self.subjects[key] = {"kind": kind, "id": ident}
        return key

    def run(self, rid: str) -> Obj:
        r = self.reader.run(rid)
        return {
            "run": self.subject("run", rid),
            "requested": r.requested,
            "limitation": r.limitation,
            "samples": [
                {
                    "sample": self.subject("sample", s.id),
                    "outcome": s.outcome,
                    "facts": {k: v for k, v in s.facts.items() if not k.endswith("_id")},
                    "settings": s.submitted.get("seeds", {}),
                }
                for s in r.samples
            ],
            "outputs": [
                {
                    "output": self.subject("output", o.id),
                    "sample": self.subject("sample", o.sample),
                    "file": self.file(o.path),
                }
                for o in r.outputs
            ],
        }

    def evidence(self, items: list[Obj], *, cite: bool = False) -> list[Obj]:
        result = []
        for item in items:
            values = {}
            for aid in item["contributing_ids"]:
                a = self.reader.answer(aid)
                label = self.label("a", aid)
                self.answers[label] = aid
                values[label] = {
                    "subject": self.subject(a.subject.kind, a.subject.id),
                    "value": a.value,
                }
                if cite:
                    self.citations.add(label)
            result.append(
                {
                    "question": item["question"]["id"],
                    "summary": item.get("summary_id"),
                    "value": item["value"],
                    "missing": item["missing"],
                    "answers": values,
                }
            )
        return result

    def observation(self, oid: str) -> Obj:
        obs = self.reader.observation(oid)
        return {
            "observation": self.label("o", oid),
            "outcome": obs.outcome,
            "answers": [
                {
                    "answer": self.label("a", a.id),
                    "question": a.question,
                    "subject": self.subject(a.subject.kind, a.subject.id),
                    "value": a.value if a.unavailable is None else {"unavailable": a.unavailable},
                }
                for a in obs.answers
            ],
        }

    def project(self, ctx: Obj) -> Obj:
        m = ctx["mandate"]
        out = {
            k: m[k]
            for k in ("goal", "scope", "context", "objective", "samples", "max_tries", "controls")
        }
        out.update(
            guidance=ctx["guidance"],
            inputs=m["inputs"],
            execution_inputs=m["execution_inputs"],
            first_idea_pending=ctx["first_idea_pending"],
            rubric=self.rubric,
            conditions=[
                {**c, "reference": self.label("c", c["reference"])} if c.get("reference") else c
                for c in m["conditions"]
            ],
            references=[
                {
                    **self.source(cid),
                    "outputs": [
                        self.file(o.path)
                        for r in self.reader.runs(cid)
                        for o in r.outputs
                        if self.reader.resolve(o.path).present
                    ],
                }
                for cid in ctx["references"]
            ],
            baseline=self.evidence(ctx["baseline"]),
        )
        if m.get("donor"):
            out["donor"] = self.label("c", m["donor"])
        tries = []
        for t in ctx["tries"]:
            trial = {
                key: t[key]
                for key in ("number", "prescription", "lesson", "outcome", "reason")
                if key in t
            }
            trial.update(
                basis=self.label("c", t["basis"]) if t["basis"] else "scratch",
                change=self.label("c", t["change"]) if t["change"] else None,
                runs=[self.run(r) for r in t["runs"]],
                observations=[self.observation(o) for o in t["observations"]],
                diagnostics=[d.get("message") for d in t["diagnostics"]],
            )
            tries.append(trial)
        out["tries"] = tries
        if self.role == "proposer":
            out.update(
                basis=self.source(ctx["basis"]) if ctx["basis"] else "scratch",
                bases=list(self.bases),
                starting_runs=[self.run(r.id) for r in self.reader.runs(m["start"])]
                if m["start"]
                else [],
            )
        else:
            out.update(
                actual=self.source(ctx["actual"]),
                requested_intervention=ctx["requested_intervention"],
                evidence=self.evidence(ctx["evidence"], cite=True),
            )
            if ctx.get("reconsidering"):
                out["reconsidering"] = ctx["reconsidering"]
                out["new_observations"] = [self.label("o", oid) for oid in ctx["new_observations"]]
            if ctx.get("previous_observations"):
                out["earlier"] = [self.observation(o) for o in ctx["previous_observations"]]
            if ctx["run"]:
                rid = ctx["run"]
                out["run"] = self.subject("run", rid)
                self.citations.update(self.file(f) for f in scope_files(self.reader, rid))
            out["citations"] = sorted(self.citations)
        return self.label_paths(out)

    def label_paths(self, data: Obj) -> Obj:
        """Keep bound input and question paths out of the model's message."""

        def project(value: object) -> object:
            if isinstance(value, list):
                return [project(v) for v in value]
            if isinstance(value, dict):
                if value.get("location") in ("external", "project") and isinstance(
                    value.get("path"), str
                ):
                    return self.file(value["path"])
                return {
                    k: self.file(v)
                    if k == "reference" and isinstance(v, str) and Path(v).is_absolute()
                    else project(v)
                    for k, v in value.items()
                }
            return value

        return {key: project(v) for key, v in data.items()}

    def schema(self) -> Obj:
        if self.role == "proposer":
            schema = Proposal.model_json_schema()
            props = schema["properties"]
            props["basis"] = {"type": "string", "enum": list(self.bases)}
            props["change"] = {"type": "string", "minLength": 1}
            schema["anyOf"] = [
                {"properties": {"action": {"const": "stop"}}},
                {"properties": {"action": {"const": "try"}}, "required": ["basis", "change"]},
            ]
            return schema
        if not self.indices:
            return Lesson.model_json_schema()
        schema = Interpretation.model_json_schema()
        props = schema["$defs"]["Judgment"]["properties"]
        props["condition"]["enum"] = self.indices
        if self.citations:
            props["cite"]["items"]["enum"] = sorted(self.citations)
        else:
            props["cite"]["maxItems"] = 0
        return schema

    def decode(self, raw: Obj) -> Obj:
        if self.role == "proposer":
            proposal = Proposal.model_validate(raw)
            if proposal.action == "stop":
                return {"stop_reason": proposal.why}
            if not proposal.change or proposal.basis not in self.bases:
                raise ValueError("Choose a listed basis and specify a change.")
            return {
                "basis": self.bases[proposal.basis],
                "instruction": proposal.change,
                "reason": proposal.why,
                **self.additions,
            }
        parsed = (Interpretation if self.indices else Lesson).model_validate(raw)
        judgments = []
        if isinstance(parsed, Interpretation):
            for j in parsed.judgments:
                if j.condition not in self.indices or not self.citations.issuperset(j.cite):
                    raise ValueError("Unknown condition or citation.")
                judgments.append(
                    {
                        "condition": j.condition,
                        "result": j.result,
                        "rationale": j.why,
                        "files": [self.files[k] for k in j.cite if k in self.files],
                        "answer_ids": [self.answers[k] for k in j.cite if k in self.answers],
                    }
                )
        return {"lesson": parsed.lesson, "judgments": judgments}

    def stage(self, args: Obj) -> None:
        addition = Addition.model_validate(args)
        params = addition.parameters.copy()
        if "reference" in params:
            label = params["reference"]
            if not isinstance(label, str) or label not in self.files:
                raise ValueError("Choose a listed file label as the reference.")
            path = self.files[label]
            params["reference"] = {
                "location": "external" if Path(path).is_absolute() else "project",
                "path": path,
            }
        question = author_question(
            self.methods, addition.method, params, addition.output, uuid4().hex
        )
        target = self.additions.copy()
        question_id = question.id
        questions = [question.model_dump(mode="json")]
        if not addition.subjects:
            current = extend(self.rubric, target)
            for existing in current["questions"]:
                if self.reader.match(question, Question.model_validate(existing)):
                    question_id = existing["id"]
                    questions = []
                    break
        summaries = []
        for choice in addition.summaries:
            if choice.keys() - {"operation", "predicate"}:
                raise ValueError("Supply only the operation and optional predicate.")
            summaries.append({**choice, "id": uuid4().hex, "question": question_id})
        option = {"add_questions": questions, "add_summaries": summaries}
        if addition.subjects:
            if not self.subjects.keys() >= set(addition.subjects):
                raise ValueError("Use listed subject labels.")
            subjects = [self.subjects[k] for k in dict.fromkeys(addition.subjects)]
            if any(s["kind"] != question.scope for s in subjects):
                raise ValueError(f"Use {question.scope} labels for this method.")
            requests = list(target.get("observe", []))
            for i, request in enumerate(requests):
                if request["subjects"] == subjects:
                    requests[i] = {
                        "subjects": subjects,
                        "rubric": extend(request["rubric"], option),
                    }
                    break
            else:
                rubric = extend({"questions": [], "summaries": []}, option)
                requests.append({"subjects": subjects, "rubric": rubric})
            target["observe"] = requests
        else:
            for name, items in option.items():
                target[name] = [*target.get(name, []), *items]
            extend(self.rubric, target)
        self.additions = target

    def servers(self) -> dict[str, Any]:
        schema = Addition.model_json_schema()
        schema["properties"].update(authoring_schema(self.methods))
        if self.subjects:
            schema["properties"]["subjects"]["items"]["enum"] = list(self.subjects)
        else:
            schema["properties"]["subjects"]["maxItems"] = 0

        @tool(
            "add_questions",
            "Stage one output for future tries. For an independent observation only, "
            "supply subject labels of the method's scope. Use file labels for references. "
            + authoring_description(self.methods),
            schema,
        )
        async def add(args: Obj) -> Obj:
            try:
                self.stage(args)
            except (Refused, ValidationError, ValueError) as exc:
                return {"is_error": True, "content": [{"type": "text", "text": f"Fix: {exc}"}]}
            return {"content": [{"type": "text", "text": "Staged."}]}

        @tool("read_file", "Inspect one labelled artifact or image.", {"label": str})
        async def read(args: Obj) -> Obj:
            try:
                p = self.reader.root / self.files[args["label"]]
                mime = mimetypes.guess_type(p)[0] or ""
                if mime.startswith("image/"):
                    return {
                        "content": [
                            {
                                "type": "image",
                                "mimeType": mime,
                                "data": base64.b64encode(p.read_bytes()).decode(),
                            }
                        ]
                    }
                return {"content": [{"type": "text", "text": p.read_text()}]}
            except (KeyError, OSError, UnicodeError):
                return {
                    "is_error": True,
                    "content": [{"type": "text", "text": "File unavailable."}],
                }

        tools = [add] if self.role == "proposer" and self.methods else []
        if self.files:
            tools.append(read)
        return {"optimus": create_sdk_mcp_server("optimus", tools=tools)} if tools else {}
