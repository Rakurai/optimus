"""Forms for the start, change and stop actions, and the request check behind `change`.

A form's `fields` is one self-contained JSON Schema. Plugin schemas are embedded whole under
`$defs` and their local references are rewritten to point there, so every `$ref` resolves
inside the form.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError, best_match
from pydantic import JsonValue

from clo.core.iteration_store import UnknownBranchError, read_history, read_iteration
from clo.core.plugin_discovery import describe_plugin, installed_plugins
from clo.core.project_store import load_record
from clo.models.caller import ChangeRequest, Form, SchemaRequest, StartRequest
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
        "deadline_seconds": 900,
    }.items()
}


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
                if not value.startswith("#"):
                    raise FormError(f"Plugin schema has a non-local $ref '{value}'.")
                out[key] = f"#/$defs/{prefix}{value[1:]}"
            else:
                out[key] = _rewrite_refs(value, prefix)
        return out
    if isinstance(node, list):
        return [_rewrite_refs(item, prefix) for item in node]
    return node


def _check_refs(root: dict[str, Any]) -> None:
    def resolve(ref: str) -> None:
        node: JsonValue = root
        for part in unquote(ref[1:]).split("/")[1:] if ref != "#" else []:
            key = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and key in node:
                node = node[key]
            elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
                node = node[int(key)]
            else:
                raise FormError(f"The form schema has a dangling $ref '{ref}'.")

    def walk(node: JsonValue) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "$ref" and isinstance(value, str):
                    resolve(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(root)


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
            if key in properties and properties[key] != merged:
                raise FormError(
                    f"Plugin configuration and execution controls both define '{key}' differently."
                )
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


def _change_fields(
    branch: str, description: DomainDescription
) -> dict[str, Any]:
    fields: dict[str, Any] = ChangeRequest.model_json_schema()
    props = fields["properties"]
    props["branch"] = {"type": "string", "const": branch}
    props["instruction"] = {
        "type": "string",
        "minLength": 1,
        "description": "What the operator wants changed.",
    }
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
    try:
        Draft202012Validator.check_schema(fields)
    except SchemaError as e:
        raise FormError(f"The change form schema is invalid: {e.message}") from e
    _check_refs(fields)
    return fields


def _dump(models: list[Any]) -> list[Any]:
    return [m.model_dump(mode="json", exclude_none=True) for m in models]


def _change_defaults(root: Path, branch: str, declared: list[InputDeclaration]) -> dict[str, Any]:
    record = load_record(root)
    entry = next((b for b in record.branches if b.name == branch), None)
    if entry is None:
        raise UnknownBranchError(branch)
    defaults: dict[str, Any] = {"branch": branch}
    items = read_history(root, branch).items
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


def build_form(root: Path, request: SchemaRequest) -> Form:
    """The form for `request.action` in the project at `root` (unused by `start`)."""
    root = root.resolve()
    match request.action:
        case "start":
            return _start_form()
        case "stop":
            return _stop_form(root)
        case "change":
            if request.branch is None:
                raise FormRequestError("branch", "A change form needs 'branch'.")
            record = load_record(root)
            description = describe_plugin(record.plugin.plugin)
            return Form(
                action="change",
                fields=_change_fields(request.branch, description),
                defaults=_change_defaults(root, request.branch, description.inputs),
                limits=dict(LIMITS),
                inputs=description.inputs,
                row_kinds=description.row_kinds,
            )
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
    request: ChangeRequest,
    declared: list[InputDeclaration],
    kinds: list[RowKind],
    root: Path,
) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not request.instruction.strip():
        errors["instruction"] = "Describe the change to make."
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
    for field, message in _operator_errors(request, form.inputs, form.row_kinds, root).items():
        errors.setdefault(field, message)
    return errors
