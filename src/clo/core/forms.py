"""Forms for every action, and the request checks behind `change` and `optimize`.

A form's `fields` is one self-contained JSON Schema. Plugin schemas are embedded whole under
`$defs` and their local references are rewritten to point there, so every `$ref` resolves
inside the form.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match
from pydantic import JsonValue

from clo.core.explorations import read_exploration
from clo.core.iteration_store import (
    MalformedIdError,
    UnknownBranchError,
    UnknownIterationError,
    read_history,
    read_iteration,
)
from clo.core.plugin_discovery import describe_plugin, installed_plugins
from clo.core.project_store import load_record
from clo.models.caller import (
    ApplyRequest,
    Assignment,
    BranchRequest,
    ChangeRequest,
    DiscardBranch,
    DiscardExploration,
    Form,
    Iteration,
    Mechanical,
    OptimizeRequest,
    RunRequest,
    SchemaRequest,
    StartRequest,
)
from clo.models.plugin import AnswerValue, DomainDescription, InputDeclaration, RowKind


def _limit(key: str, default: int) -> int:
    name = f"CLO_{key.upper()}"
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got '{raw}'.") from None


LIMITS: dict[str, int] = {
    key: _limit(key, default)
    for key, default in {
        "check_retries": 1,
        "repairs": 1,
        "model_turns": 32,
        "deadline_seconds": 1800,
    }.items()
}


LOCAL_ATTEMPTS = 2
if os.getenv("CLO_INTEGRATION_FALLBACK") == "1":
    # Initial local edit, one local correction, then one Sonnet correction.
    LIMITS["check_retries"] = LOCAL_ATTEMPTS


class FormRequestError(Exception):
    """The schema request cannot be served; `field` names the request key at fault."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


class FormError(Exception):
    """The form cannot be built because a plugin declaration is unusable."""


_EXECUTION_NOTE = "Plugin configuration and execution controls."
_FOLDED = {"type", "properties", "required", "additionalProperties", "title", "description"}
_DROPPED = {"$schema", "$id", "$defs", "definitions"}


def _rewrite_refs(node: JsonValue, prefix: str) -> JsonValue:
    """Point every local `$ref` of a schema embedded at `#/$defs/<prefix>` at the embedded copy."""
    if isinstance(node, dict):
        out: dict[str, JsonValue] = {}
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                out[key] = f"#/$defs/{prefix}{value[1:]}"
            else:
                out[key] = _rewrite_refs(value, prefix)
        return out
    if isinstance(node, list):
        return [_rewrite_refs(item, prefix) for item in node]
    return node


def _controls_schema(
    description: DomainDescription,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The merged controls schema and the embedded plugin schemas it refers to."""
    sources: dict[str, dict[str, Any]] = {
        "configuration": dict(description.configuration),
        "execution_controls": dict(description.execution_controls),
    }
    properties: dict[str, Any] = {}
    required: list[str] = []
    extra: list[dict[str, Any]] = []
    embedded: dict[str, Any] = {}
    closed = False
    open_patterns = False
    for name, source in sources.items():
        if not source:
            continue
        embedded[name] = _rewrite_refs(
            {k: v for k, v in source.items() if k not in {"$schema", "$id"}}, name
        )
        for key, value in (source.get("properties") or {}).items():
            merged = _rewrite_refs(value, name)
            properties[key] = merged
        required += [k for k in source.get("required") or [] if k not in required]
        closed = closed or source.get("additionalProperties") is False
        open_patterns = open_patterns or "patternProperties" in source
        rest = {k: v for k, v in source.items() if k not in _FOLDED | _DROPPED}
        if rest:
            rewritten: Any = _rewrite_refs(rest, name)
            extra.append(rewritten)
    schema: dict[str, Any] = {
        "type": "object",
        "description": _EXECUTION_NOTE,
        "properties": properties,
    }
    if required:
        schema["required"] = required
    if closed and not open_patterns:
        schema["additionalProperties"] = False
    if extra:
        schema["allOf"] = extra
    return schema, embedded


def _inputs_schema(declared: list[InputDeclaration]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for item in declared:
        one: dict[str, Any] = {"type": "string", "minLength": 1}
        if item.media_types:
            one["description"] = f"A local {item.kind}; media types: {', '.join(item.media_types)}."
        properties[item.name] = (
            {"type": "array", "items": one, "minItems": 1} if item.multiple else one
        )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    required = [item.name for item in declared if item.required]
    if required:
        schema["required"] = required
    return schema


MAX_TRIES = 20
DEFAULT_TRIES = 2


def _prune_defs(fields: dict[str, Any]) -> None:
    """Drop `$defs` that nothing reachable from the schema refers to."""
    defs: dict[str, Any] = fields.get("$defs", {})
    used: set[str] = set()
    pending = [{k: v for k, v in fields.items() if k != "$defs"}]
    while pending:
        text = json.dumps(pending.pop())
        for name in re.findall(r"#/\$defs/([^\"/]+)", text):
            if name in defs and name not in used:
                used.add(name)
                pending.append(defs[name])
    fields["$defs"] = {k: v for k, v in defs.items() if k in used}


def _optimize_fields(
    branch: str, description: DomainDescription, source: str | None = None
) -> dict[str, Any]:
    fields = _assignment_fields(OptimizeRequest, branch, description)
    props = fields["properties"]
    if source is None:
        props.pop("source", None)
    else:
        props["source"] = {"type": "string", "const": source}
        fields["required"].append("source")
    props["goal"] = {"type": "string", "minLength": 1, "description": "What to achieve."}
    props["scope"] = {"type": "string", "minLength": 1, "description": "What may be changed."}
    props["max_tries"] = {
        "type": "integer",
        "minimum": 1,
        "maximum": MAX_TRIES,
        "default": DEFAULT_TRIES,
        "description": "The most tries the exploration may make.",
    }
    _prune_defs(fields)
    return fields


def _change_fields(branch: str, description: DomainDescription) -> dict[str, Any]:
    fields = _assignment_fields(ChangeRequest, branch, description)
    fields["properties"]["instruction"] = {
        "type": "string",
        "minLength": 1,
        "description": "What the operator wants changed.",
    }
    return fields


def _assignment_fields(
    model: type[Assignment], branch: str, description: DomainDescription
) -> dict[str, Any]:
    fields: dict[str, Any] = model.model_json_schema()
    props = fields["properties"]
    props["branch"] = {"type": "string", "const": branch}
    props["sample_count"] = {**props["sample_count"], "default": 1}
    props["inputs"] = _inputs_schema(description.inputs)
    controls, embedded = _controls_schema(description)
    props["controls"] = controls
    fields["$defs"] = {**fields.get("$defs", {}), **embedded}
    required: list[str] = fields["required"]
    if description.inputs and any(i.required for i in description.inputs):
        required.append("inputs")
    if controls.get("required"):
        required.append("controls")
    return fields


def _dump(models: list[Any]) -> list[Any]:
    return [m.model_dump(mode="json", exclude_none=True) for m in models]


def _assignment_defaults(
    root: Path, branch: str, declared: list[InputDeclaration]
) -> dict[str, Any]:
    record = load_record(root)
    entry = next((b for b in record.branches if b.name == branch), None)
    if entry is None:
        raise UnknownBranchError(branch)
    defaults: dict[str, Any] = {
        "branch": branch,
        "sample_count": 1,
        "questions": [],
        "summaries": [],
        "inputs": {},
        "controls": {},
    }
    items = [
        i
        for i in read_history(root, branch).items
        if i.kind == "iteration" or i.selected is not None
    ]
    current = read_iteration(root, entry.current) if entry.current is not None else None
    latest = items[0] if items else current
    if latest is not None:
        defaults["questions"] = _dump(latest.questions)
        defaults["summaries"] = _dump(latest.summaries)
    if current is not None:
        names = {d.name for d in declared}
        defaults["sample_count"] = current.sample_count
        defaults["inputs"] = {k: v for k, v in current.inputs.items() if k in names}
        defaults["controls"] = current.controls
    return defaults


def _rename(taken: set[str], name: str, suffix: str) -> str:
    candidate, n = f"{name}-{suffix}", 1
    while candidate in taken:
        n += 1
        candidate = f"{name}-{suffix}-{n}"
    return candidate


def _merge_rubric(
    questions: list[Any], summaries: list[Any], source: Iteration
) -> tuple[list[Any], list[Any]]:
    """The target's rubric plus the source's; a conflicting source ID gets a distinct one."""
    merged_q = list(questions)
    by_id = {q["question_id"]: q for q in merged_q}
    taken = set(by_id)
    renamed: dict[str, str] = {}
    for q in _dump(source.questions):
        qid = q["question_id"]
        if qid in by_id and {**by_id[qid], "question_id": ""} == {**q, "question_id": ""}:
            continue
        if qid in taken:
            renamed[qid] = q["question_id"] = _rename(taken, qid, source.id)
        taken.add(q["question_id"])
        merged_q.append(q)
    merged_s = list(summaries)
    sums = {s["summary_id"]: s for s in merged_s}
    taken = set(sums)
    for s in _dump(source.summaries):
        s["question_id"] = renamed.get(s["question_id"], s["question_id"])
        sid = s["summary_id"]
        if sid in sums and {**sums[sid], "summary_id": ""} == {**s, "summary_id": ""}:
            continue
        if sid in taken:
            s["summary_id"] = _rename(taken, sid, source.id)
        taken.add(s["summary_id"])
        merged_s.append(s)
    return merged_q, merged_s


def _integration_defaults(
    root: Path, target: str, source_id: str, declared: list[InputDeclaration]
) -> dict[str, Any]:
    defaults = _assignment_defaults(root, target, declared)
    source = read_iteration(root, source_id)
    if source.branch == target:
        raise FormRequestError("source", f"'{source_id}' is on '{target}'; pick another branch.")
    if "integrate" not in source.actions:
        raise FormRequestError("source", f"'{source_id}' cannot supply a finding.")
    defaults["questions"], defaults["summaries"] = _merge_rubric(
        defaults["questions"], defaults["summaries"], source
    )
    defaults["source"] = source_id
    return defaults


def _discard_form(root: Path, request: SchemaRequest) -> Form:
    if (request.branch is None) == (request.exploration is None):
        raise FormRequestError("branch", "A discard form needs 'branch' or 'exploration'.")
    if request.branch is not None:
        record = load_record(root)
        if request.branch not in {b.name for b in record.branches}:
            raise UnknownBranchError(request.branch)
        if request.branch == record.default_branch:
            raise FormRequestError("branch", f"'{request.branch}' is the default branch.")
        fields: dict[str, Any] = DiscardBranch.model_json_schema()
        fields["properties"]["branch"] = {"type": "string", "const": request.branch}
        defaults = {"branch": request.branch}
    else:
        exploration = cast("str", request.exploration)
        read_exploration(root, exploration)
        fields = DiscardExploration.model_json_schema()
        fields["properties"]["exploration"] = {"type": "string", "const": exploration}
        defaults = {"exploration": exploration}
    return Form(
        action="discard", fields=fields, defaults=defaults, limits={}, inputs=[], row_kinds=[]
    )


def _existing_iteration(root: Path, iteration: str | None) -> str:
    if iteration is None:
        raise FormRequestError("iteration", "This form needs 'iteration'.")
    try:
        read_iteration(root, iteration)
    except MalformedIdError as e:
        raise FormRequestError("iteration", str(e)) from e
    return iteration


def _branch_form(root: Path, iteration: str) -> Form:
    names = {b.name for b in load_record(root).branches}
    base = f"alt-{iteration}"
    proposal, n = base, 1
    while proposal in names:
        n += 1
        proposal = f"{base}-{n}"
    fields: dict[str, Any] = BranchRequest.model_json_schema()
    props = fields["properties"]
    props["iteration"] = {"type": "string", "const": iteration}
    props["name"] = {**props["name"], "minLength": 1, "not": {"enum": sorted(names)}}
    defaults = {"iteration": iteration, "name": proposal}
    return Form(
        action="branch", fields=fields, defaults=defaults, limits={}, inputs=[], row_kinds=[]
    )


def _run_form(iteration: str) -> Form:
    fields: dict[str, Any] = RunRequest.model_json_schema()
    props = fields["properties"]
    props["iteration"] = {"type": "string", "const": iteration}
    props["count"] = {**props["count"], "default": 1}
    defaults = {"iteration": iteration, "count": 1}
    return Form(
        action="run",
        fields=fields,
        defaults=defaults,
        limits={key: LIMITS[key] for key in ("deadline_seconds", "model_turns")},
        inputs=[],
        row_kinds=[],
    )


def _apply_form(root: Path, exploration: str) -> Form:
    choices = read_exploration(root, exploration).choices
    fields: dict[str, Any] = ApplyRequest.model_json_schema()
    props = fields["properties"]
    props["exploration"] = {"type": "string", "const": exploration}
    props["iteration"] = {**props["iteration"], "enum": choices}
    defaults = {"exploration": exploration}
    return Form(
        action="apply", fields=fields, defaults=defaults, limits={}, inputs=[], row_kinds=[]
    )


def _start_form() -> Form:
    fields: dict[str, Any] = StartRequest.model_json_schema()
    props = fields["properties"]
    props["folder"] = {**props["folder"], "minLength": 1}
    props["name"] = {**props["name"], "minLength": 1}
    props["plugin"] = {**props["plugin"], "enum": installed_plugins()}
    return Form(action="start", fields=fields, defaults={}, limits={}, inputs=[], row_kinds=[])


def _stop_form(root: Path) -> Form:
    load_record(root)
    fields: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}
    return Form(action="stop", fields=fields, defaults={}, limits={}, inputs=[], row_kinds=[])


def _assignment_form(root: Path, request: SchemaRequest) -> Form:
    if request.branch is None:
        raise FormRequestError("branch", f"A {request.action} form needs 'branch'.")
    integrate = request.action == "integrate"
    if integrate and request.source is None:
        raise FormRequestError("source", "An integrate form needs 'source'.")
    record = load_record(root)
    description = describe_plugin(record.plugin.plugin)
    explore = request.action != "change"
    if integrate:
        source = cast("str", request.source)
        try:
            defaults = _integration_defaults(
                root, request.branch, source, description.inputs
            )
        except MalformedIdError as e:
            raise FormRequestError("source", str(e)) from e
    else:
        defaults = _assignment_defaults(root, request.branch, description.inputs)
    fields = (
        _optimize_fields(request.branch, description, request.source if integrate else None)
        if explore
        else _change_fields(request.branch, description)
    )
    limits = dict(LIMITS)
    if explore:
        defaults["max_tries"] = DEFAULT_TRIES
        limits["max_tries"] = MAX_TRIES
    return Form(
        action=request.action,
        fields=fields,
        defaults=defaults,
        limits=limits,
        inputs=description.inputs,
        row_kinds=description.row_kinds,
    )


def build_form(root: Path, request: SchemaRequest) -> Form:
    """The form for `request.action` in the project at `root` (unused by `start`)."""
    root = root.resolve()
    match request.action:
        case "start":
            return _start_form()
        case "stop":
            return _stop_form(root)
        case "branch" | "run":
            iteration = _existing_iteration(root, request.iteration)
            return _branch_form(root, iteration) if request.action == "branch" else _run_form(iteration)
        case "apply":
            if request.exploration is None:
                raise FormRequestError("exploration", "An apply form needs 'exploration'.")
            return _apply_form(root, request.exploration)
        case "discard":
            return _discard_form(root, request)
        case "change" | "explore" | "integrate":
            return _assignment_form(root, request)
        case action:
            raise FormRequestError("action", f"The '{action}' form is not available yet.")


def _schema_errors(fields: dict[str, Any], instance: JsonValue) -> dict[str, str]:
    errors: dict[str, str] = {}

    def add(path: list[Any], message: str) -> None:
        errors.setdefault(".".join(str(p) for p in path) or "request", message)

    for error in Draft202012Validator(fields).iter_errors(instance):
        detail: ValidationError = best_match(error.context) or error if error.context else error
        path = list(detail.absolute_path)
        if detail.validator == "required":
            wanted = cast("list[str]", detail.validator_value)
            present = cast("dict[str, Any]", detail.instance)
            for key in wanted:
                if key not in present:
                    add([*path, key], "is a required property")
        else:
            add(path, detail.message)
    return errors


def _fits(answer_type: str, value: AnswerValue) -> bool:
    if answer_type == "boolean":
        return isinstance(value, bool)
    if answer_type == "text":
        return isinstance(value, str)
    numeric = isinstance(value, int | float) and not isinstance(value, bool)
    return numeric and (answer_type == "float" or isinstance(value, int))


def _operator_errors(
    request: Assignment,
    declared: list[InputDeclaration],
    kinds: list[RowKind],
    root: Path,
) -> dict[str, str]:
    errors: dict[str, str] = {}
    by_kind = {k.kind_id: k for k in kinds}
    seen: set[str] = set()
    answer_types: dict[str, str] = {}
    for i, q in enumerate(request.questions):
        if q.question_id in seen:
            errors[f"questions.{i}.question_id"] = f"Question ID '{q.question_id}' is repeated."
        seen.add(q.question_id)
        answer_types[q.question_id] = q.answer_type
        if q.bounds and None not in (q.bounds.min, q.bounds.max) and q.bounds.min > q.bounds.max:  # type: ignore[operator]
            errors[f"questions.{i}.bounds"] = "The minimum exceeds the maximum."
        if q.kind_id is not None:
            kind = by_kind.get(q.kind_id)
            if kind is None:
                errors[f"questions.{i}.kind_id"] = f"Row kind '{q.kind_id}' is not offered."
            elif (q.answer_type, q.source, q.subject_scope) != (
                kind.answer_type,
                kind.source,
                kind.subject_scope,
            ):
                errors[f"questions.{i}.kind_id"] = (
                    f"The question does not match the type, source and scope of '{q.kind_id}'."
                )
    sums: set[str] = set()
    for i, s in enumerate(request.summaries):
        if s.summary_id in sums:
            errors[f"summaries.{i}.summary_id"] = f"Summary ID '{s.summary_id}' is repeated."
        sums.add(s.summary_id)
        answer_type = answer_types.get(s.question_id)
        if answer_type is None:
            errors[f"summaries.{i}.question_id"] = f"No question '{s.question_id}' in the request."
        elif s.operation == "fraction":
            if not _fits(answer_type, s.predicate.threshold):
                errors[f"summaries.{i}.predicate.threshold"] = (
                    f"The threshold must be a {answer_type} value."
                )
        elif s.operation != "count" and answer_type not in {"integer", "float"}:
            errors[f"summaries.{i}.operation"] = f"'{s.operation}' needs a numeric question."
    for item in declared:
        supplied = request.inputs.get(item.name)
        for path in [supplied] if isinstance(supplied, str) else supplied or []:
            target = Path(path)
            ok = target.is_file() if item.kind == "file" else target.is_dir()
            if not ok:
                errors.setdefault(
                    f"inputs.{item.name}", f"'{path}' is not an existing local {item.kind}."
                )
    if request.reference is not None:
        try:
            read_iteration(root, request.reference)
        except Exception as e:
            errors["reference"] = str(e)
    return errors


def validate_change(root: Path, request: ChangeRequest) -> dict[str, str]:
    """Field errors for a change request; empty means valid.

    Checks the request against the form's JSON Schema, then the operator's fields: questions,
    summaries, input paths and the reference. The plugin's answers are not checked.
    """
    root = root.resolve()
    try:
        form = build_form(root, SchemaRequest(action="change", branch=request.branch))
    except UnknownBranchError as e:
        return {"branch": str(e)}
    errors = _schema_errors(form.fields, request.model_dump(mode="json"))
    if not request.instruction.strip():
        errors.setdefault("instruction", "Describe the change to make.")
    for field, message in _operator_errors(request, form.inputs, form.row_kinds, root).items():
        errors.setdefault(field, message)
    return errors


def validate_optimize(root: Path, request: OptimizeRequest) -> dict[str, str]:
    """Field errors for an exploration request; empty means valid.

    The shared fields are checked as in `validate_change`. The goal and scope must be given and
    `max_tries` is at most `limits.max_tries`. Without a source the branch must not be the
    default. With a source (integration) the target may be the default or empty branch, and the
    source iteration must exist on another branch. The objective and every condition must name
    a summary of the request, and an interpretive condition needs text and an existing reference.
    """
    root = root.resolve()
    action = "explore" if request.source is None else "integrate"
    try:
        form = build_form(
            root, SchemaRequest(action=action, branch=request.branch, source=request.source)
        )
    except UnknownBranchError as e:
        return {"branch": str(e)}
    except (FormRequestError, UnknownIterationError) as e:
        return {getattr(e, "field", "source"): str(e)}
    data = request.model_dump(mode="json")
    for key in ("objective", "source"):
        if data[key] is None:
            del data[key]
    errors = _schema_errors(form.fields, data)
    default = load_record(root).default_branch
    if request.source is None and request.branch == default:
        errors["branch"] = f"Explore on a branch other than '{default}'."
    for key in ("goal", "scope"):
        if not getattr(request, key).strip():
            errors.setdefault(key, f"Give the {key}.")
    if request.max_tries > MAX_TRIES:
        errors["max_tries"] = f"At most {MAX_TRIES} tries."
    ids = {s.summary_id for s in request.summaries}
    if request.objective and request.objective.summary_id not in ids:
        errors["objective.summary_id"] = f"No summary '{request.objective.summary_id}'."
    for i, c in enumerate(request.conditions):
        if isinstance(c, Mechanical):
            if c.summary_id not in ids:
                errors[f"conditions.{i}.summary_id"] = f"No summary '{c.summary_id}'."
        elif not c.text.strip():
            errors[f"conditions.{i}.text"] = "Describe the condition."
        elif c.reference is not None:
            try:
                read_iteration(root, c.reference)
            except Exception as e:
                errors[f"conditions.{i}.reference"] = str(e)
    for field, message in _operator_errors(request, form.inputs, form.row_kinds, root).items():
        errors.setdefault(field, message)
    return errors
