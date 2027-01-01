"""Short names in a single conversation. Only decoded references leave this boundary."""

import asyncio
import base64
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from claude_agent_sdk import create_sdk_mcp_server, tool
from loam.catalog import author_question, authoring_description, authoring_schema
from loam.client import Refused
from loam.models import Output, Question, Summary
from loam.reader import Reader, ReaderError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clo.evidence import (
    artifact_files,
    available_outputs,
    inspection_type,
    retained_path,
    scope_files,
    unsupported_media,
)
from clo.mandate import extend

type Obj = dict[str, Any]

RESOURCE_SERVER = "comfyui"
RESOURCE_MARKER = "COMFY_OPT_RESOURCE_TOOLS"
RESOURCE_ADVICE = {
    "node_info": "check a node or a loader's choices",
    "list_local_models": "check filenames in the relevant model folder",
    "read_guide": "clarify an unfamiliar technique",
    "search_templates": "find a relevant example by operation",
    "inspect_template": "check an example's dependencies",
}


def resource_tools(server: object) -> list[str]:
    """Known read tools that the server's marker advertises, in a fixed order."""
    env = server.get("env") if isinstance(server, dict) else None
    marker = env.get(RESOURCE_MARKER) if isinstance(env, dict) else None
    if not isinstance(marker, str):
        return []
    advertised = {name.strip() for name in marker.split(",")}
    return [name for name in RESOURCE_ADVICE if name in advertised]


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
        self.media_types: dict[str, str] = {}
        self.ids: dict[str, str] = {}
        self.subjects: dict[str, Obj] = {}
        self.targets: dict[str, str] = {}
        self.answers: dict[str, str] = {}
        self.citations: set[str] = set()
        self.additions: Obj = {}
        server = context.get("resource_server") if role == "proposer" else None
        self.resource_tools = resource_tools(server)
        self.resource_server: Obj | None = server if self.resource_tools else None
        m = context["mandate"]
        self.rubric = context.get("rubric", m["rubric"])
        self.question_ids = {q["id"] for q in self.rubric["questions"]}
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

    def output_file(self, output: Output) -> str:
        label = self.file(output.path)
        self.media_types[label] = output.media_type
        return label

    def inspect(self, label: str) -> tuple[Path, str]:
        path = self.files[label]
        p = Path(path)
        if not p.is_absolute():
            p = retained_path(self.reader, path)
        if not p.is_file():
            raise FileNotFoundError
        mime = inspection_type(p, self.media_types.get(label, ""))
        if not mime:
            raise ValueError("Cannot inspect this file. Choose a still or text file up to 5 MiB.")
        return p, mime

    def source(self, cid: str) -> Obj:
        c = self.reader.change(cid)
        view: Obj = {
            "change": self.label("c", cid),
            "summary": c.summary,
            "diff": [d.model_dump() for d in c.diff],
        }
        if not c.diff:
            view["no_recorded_change"] = True
        if c.artifact:
            paths = artifact_files(self.reader, c.artifact)
            view["artifact"] = (
                self.file(c.artifact) if paths == [c.artifact] else [self.file(f) for f in paths]
            )
        return view

    def subject(self, kind: str, ident: str) -> str:
        key = self.label({"run": "r", "sample": "s", "output": "u"}[kind], ident)
        self.subjects[key] = {"kind": kind, "id": ident}
        return key

    def run(self, rid: str, owner: str) -> Obj:
        r = self.reader.run(rid)
        available = available_outputs(self.reader, rid)
        view: Obj = {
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
                    "file": self.output_file(o) if o.id in available else None,
                    "media_type": o.media_type,
                }
                for o in r.outputs
            ],
        }

        self.targets[view["run"]] = owner
        for sample in view["samples"]:
            self.targets[sample["sample"]] = owner
        for output in view["outputs"]:
            self.targets[output["output"]] = (
                f"{owner} output (file {output['file'] or 'unavailable'})"
            )
        return view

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

    def retrospective(self, assessment: Obj) -> list[Obj]:
        """Compact definitions, values and coverage of a reassessment, by label."""
        return [
            {
                "question": self.label("q", item["question"]["id"]),
                **Question.model_validate(item["question"]).model_dump(
                    exclude={"id"}, exclude_none=True
                ),
                "summary": (item.get("summary") or {}).get("operation"),
                "predicate": (item.get("summary") or {}).get("predicate"),
                "value": item["value"],
                "available": item["available"],
                "total": item["total"],
            }
            for item in assessment["evidence"]
            if item.get("question") and item["question"]["id"] not in self.question_ids
        ]

    def observation(self, oid: str) -> Obj:
        obs = self.reader.observation(oid)
        return {
            "observation": self.label("o", oid),
            "outcome": obs.outcome,
            "answers": [
                {
                    "answer": self.label("a", a.id),
                    "question": a.question
                    if a.question in self.question_ids
                    else self.label("q", a.question),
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
                        self.output_file(output)
                        for r in self.reader.runs(cid)
                        for output in available_outputs(self.reader, r.id).values()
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
                runs=[self.run(r, f"try {t['number']}") for r in t["runs"]],
                observations=[self.observation(o) for o in t["observations"]],
                diagnostics=[d.get("message") for d in t["diagnostics"]],
            )
            if t["change"] and not self.reader.change(t["change"]).diff:
                trial["no_recorded_change"] = True
            if self.role == "proposer" and len(t.get("assessments", [])) > 1:
                latest = t["assessments"][-1]
                trial["lesson"] = latest["lesson"]
                trial["retrospective"] = self.retrospective(latest)
            tries.append(trial)
        out["tries"] = tries
        if self.role == "proposer":
            out.update(
                basis=self.source(ctx["basis"]) if ctx["basis"] else "scratch",
                bases=list(self.bases),
                starting_runs=[
                    self.run(r.id, "starting change") for r in self.reader.runs(m["start"])
                ]
                if m["start"]
                else [],
            )
            out["orientation"] = self.orientation(ctx, tries)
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
            out["limits"] = self.limits(ctx)
        if self.media_types:
            out["uninspectable_media"] = [
                label for label, mime in self.media_types.items() if unsupported_media(mime)
            ]
        return self.label_paths(out)

    def orientation(self, ctx: Obj, tries: list[Obj]) -> Obj:
        """Compact recorded facts about the chosen basis. Nothing here is parsed from a graph."""
        basis = ctx["basis"]
        label = next((k for k, v in self.bases.items() if v == basis), "scratch")
        made = next((t for t in tries if basis and t["change"] == self.label("c", basis)), None)
        unknown = []
        if basis and not self.reader.change(basis).diff:
            unknown.append("The basis records no change from its parent.")
        if made is not None and not made.get("lesson"):
            unknown.append("No independent lesson is recorded for this basis.")
        movies = [k for k, mime in self.media_types.items() if unsupported_media(mime)]
        if movies:
            unknown.append(f"Motion and sound are unestablished. Movies {', '.join(movies)}.")
        return {
            "basis": label,
            "produced_by": made["prescription"] if made else "starting change"
            if basis
            else "scratch",
            "independent_lesson": made.get("lesson") if made else None,
            "tries_left": ctx["mandate"]["max_tries"] - len(ctx["tries"]),
            "unknown": unknown,
        }

    def limits(self, ctx: Obj) -> list[str]:
        """What the interpreter cannot establish, so it cites only listed evidence."""
        limits = []
        if not self.citations:
            limits.append("No file or answer is citable. Judge only from the listed evidence.")
        if not self.reader.change(ctx["actual"]).diff:
            limits.append("The recorded diff is empty. The requested edit is unconfirmed.")
        movies = [k for k, mime in self.media_types.items() if unsupported_media(mime)]
        if movies:
            limits.append(
                f"Movies {', '.join(movies)} cannot be inspected. Motion and sound are unestablished."
            )
        return limits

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

    async def stage(self, args: Obj) -> str:
        addition = Addition.model_validate(args)
        params = addition.parameters.copy()
        if "reference" in params:
            label = params["reference"]
            if not isinstance(label, str) or label not in self.files:
                raise ValueError("Choose a listed file label as the reference.")
            try:
                await asyncio.to_thread(self.inspect, label)
            except (ReaderError, OSError) as exc:
                raise ValueError("Reference file unavailable.") from exc
            path = self.files[label]
            params["reference"] = {
                "location": "external" if Path(path).is_absolute() else "project",
                "path": path,
            }
        question = author_question(
            self.methods, addition.method, params, addition.output, uuid4().hex
        )
        metric = f"{addition.method}.{addition.output}"
        unchanged = "No change. If your selections are complete, finish the proposal now."
        if not addition.subjects:
            current = extend(self.rubric, self.additions)
            updated = self.include(current, question, addition.summaries)
            if updated == current:
                return f"{metric} is already included in the upcoming try and future tries. {unchanged}"
            for key in ("questions", "summaries"):
                self.additions[f"add_{key}"] = updated[key][len(self.rubric[key]) :]
            return f"{metric} is included in the upcoming try and future tries."

        labels = sorted(set(addition.subjects))
        if not self.subjects.keys() >= set(labels):
            raise ValueError("Use listed subject labels.")
        subjects = [self.subjects[k] for k in labels]
        if any(s["kind"] != question.scope for s in subjects):
            raise ValueError(f"Use {question.scope} labels for this method.")
        targets = ", ".join(f"{key} {self.targets.get(key, '')}" for key in labels)
        requests = self.additions.get("observe", [])
        for request in requests:
            if request["subjects"] == subjects:
                updated = self.include(request["rubric"], question, addition.summaries)
                if updated == request["rubric"]:
                    return f"{metric} is already staged only for earlier subjects {targets}. {unchanged}"
                request["rubric"] = updated
                break
        else:
            rubric = self.include({"questions": [], "summaries": []}, question, addition.summaries)
            self.additions.setdefault("observe", []).append(
                {"subjects": subjects, "rubric": rubric}
            )
        return (
            f"{metric} is staged only for earlier subjects {targets}. "
            "The upcoming try is unchanged. Omit subjects to include this metric in upcoming tries."
        )

    def include(self, rubric: Obj, question: Question, choices: list[Obj]) -> Obj:
        """Reuse matching definitions within this selection, including default predicates."""
        question_id = question.id
        questions = [question.model_dump(mode="json")]
        for existing in rubric["questions"]:
            if self.reader.match(question, Question.model_validate(existing)):
                question_id = existing["id"]
                questions = []
                break
        summaries = []
        for choice in choices:
            if choice.keys() - {"operation", "predicate"}:
                raise ValueError("Supply only the operation and optional predicate.")
            summaries.append({**choice, "id": uuid4().hex, "question": question_id})
        updated = extend(rubric, {"add_questions": questions, "add_summaries": summaries})
        retained = list(rubric["summaries"])
        for item in updated["summaries"][len(retained) :]:
            candidate = Summary.model_validate(item)
            if not any(
                other["question"] == question_id
                and self.reader.match_summary(candidate, Summary.model_validate(other))
                for other in retained
            ):
                retained.append(item)
        updated["summaries"] = retained
        return updated

    def read_file(self, label: str) -> Obj:
        p, mime = self.inspect(label)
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
        return {"content": [{"type": "text", "text": p.read_text(encoding="utf-8")}]}

    def servers(self) -> dict[str, Any]:
        schema = Addition.model_json_schema()
        schema["properties"].update(authoring_schema(self.methods))
        if self.subjects:
            schema["properties"]["subjects"]["items"]["enum"] = list(self.subjects)
            schema["properties"]["subjects"]["description"] = (
                "Only for earlier results. Choose the subject to score. "
                + ", ".join(f"{key} = {value}" for key, value in self.targets.items())
            )
        else:
            schema["properties"]["subjects"]["maxItems"] = 0

        parameters = schema["properties"]["parameters"]["properties"]
        if "reference" in parameters:
            parameters["reference"]["description"] = (
                "File label (f…) for comparison. To score an earlier output, put its "
                "output label (u…) in subjects."
            )
            if self.files:
                parameters["reference"]["enum"] = list(self.files)

        @tool(
            "add_questions",
            "Omit subjects to stage one output for the upcoming try and future tries. "
            "Supplying subject labels scores only those earlier subjects and leaves upcoming "
            "tries unchanged. Use file labels for references. "
            + authoring_description(self.methods),
            schema,
        )
        async def add(args: Obj) -> Obj:
            try:
                message = await self.stage(args)
            except (Refused, ValidationError, ValueError) as exc:
                return {"is_error": True, "content": [{"type": "text", "text": f"Fix: {exc}"}]}
            return {"content": [{"type": "text", "text": message}]}

        @tool("read_file", "Inspect one labelled artifact or image.", {"label": str})
        async def read(args: Obj) -> Obj:
            try:
                return await asyncio.to_thread(self.read_file, args["label"])
            except (KeyError, OSError, ReaderError, UnicodeError):
                return {
                    "is_error": True,
                    "content": [{"type": "text", "text": "File unavailable."}],
                }
            except ValueError as exc:
                return {"is_error": True, "content": [{"type": "text", "text": str(exc)}]}

        tools = [add] if self.role == "proposer" and self.methods else []
        if self.files:
            tools.append(read)
        servers: dict[str, Any] = (
            {"optimus": create_sdk_mcp_server("optimus", tools=tools)} if tools else {}
        )
        if self.resource_server:
            servers[RESOURCE_SERVER] = self.resource_server
        return servers

    def permissions(self, servers: dict[str, Any]) -> list[str]:
        """Allow our own tools by server and external reads only by exact name."""
        allowed = ["mcp__optimus__*"] if "optimus" in servers else []
        allowed.extend(f"mcp__{RESOURCE_SERVER}__{name}" for name in self.resource_tools)
        return allowed
