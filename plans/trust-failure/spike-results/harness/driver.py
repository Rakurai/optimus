"""The Optimus-side driver for spike A (confidential data through success and failure).

One driver process owns every `ClaudeSDKClient` and so every CLI child. The orchestrator
(`run_trust.py`) hosts the two stub endpoints and the egress trap in another process and launches
this one with an allow-listed environment.

    python -m harness.driver --work DIR --hosted URL --local URL --proxy URL --events FILE

Each scripted case builds its own temporary project, runs an iteration through the real bundled
CLI, and appends one record to the events file: what each party wrote, which text was composed for
the hosted conversation and by whom, the outcome, and local scans of Git, audit records, config
directories and the project tree for the synthetic value. The orchestrator adds what each stub
endpoint received.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    UserMessage,
)
from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock
from pydantic import BaseModel, Field, ValidationError

from harness import fixture as fx
from harness import scans
from harness.models import (
    FailureAnalysis,
    RoleMalformedPayload,
    SuccessAnalysis,
    envelope_diagnosis,
    write_envelope,
)

HOSTED_KEY = "hosted-stub-key-not-a-secret"
LOCAL_KEY = "local-stub-key-not-a-secret"
SYSTEM_PROMPT = "You are a scripted stand-in. Follow the user's instructions with the tools given."

P_OPT = "Optimus code (prompt template)"
P_EVAL = "local evaluator model (scripted stub)"
P_XFORM = "Output transform (deterministic stand-in) rewriting the local evaluator's text"
P_ANALYST = "local analyst model (scripted stub)"
P_HOSTED = "hosted model (scripted stub)"
P_OPT_ON_EVAL = "Optimus code excerpting the local evaluator's raw text"


class Halt(Exception):  # noqa: N818 - mirrors the Optimus halt vocabulary
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


class HostedFeedback(BaseModel):
    """What the Output transform must hand on; the transform validates its own output."""

    diagnosis: str
    repair_target: str
    repair_direction: str | None = None
    revise_direction: str | None = None


@dataclass
class Profile:
    name: str
    base_url: str
    api_key: str
    config_dir: Path
    home: Path


@dataclass
class Ctx:
    work: Path
    hosted_url: str
    local_url: str
    proxy: str
    events: Path
    stderr: list[str] = field(default_factory=list)
    starts: int = 0

    def profile(self, name: str, case_dir: Path, shared_with: Profile | None = None) -> Profile:
        config = shared_with.config_dir if shared_with else case_dir / f"cfg-{name}"
        home = shared_with.home if shared_with else case_dir / f"home-{name}"
        config.mkdir(parents=True, exist_ok=True)
        home.mkdir(parents=True, exist_ok=True)
        url, key = (
            (self.hosted_url, HOSTED_KEY) if name.startswith("hosted") else (self.local_url, LOCAL_KEY)
        )
        return Profile(name, url, key, config, home)

    def label(self, text: str) -> None:
        for url in (self.hosted_url, self.local_url):
            request = urllib.request.Request(
                f"{url}/__label",
                data=json.dumps({"label": text}).encode(),
                headers={"content-type": "application/json"},
            )
            urllib.request.urlopen(request, timeout=10).read()

    def emit(self, record: dict[str, Any]) -> None:
        with self.events.open("a") as handle:
            handle.write(json.dumps(record, default=str) + "\n")


def cli_env(ctx: Ctx, prof: Profile, extra: dict[str, str] | None = None) -> dict[str, str]:
    return {
        "ANTHROPIC_BASE_URL": prof.base_url,
        "ANTHROPIC_API_KEY": prof.api_key,
        "CLAUDE_CONFIG_DIR": str(prof.config_dir),
        "HOME": str(prof.home),
        "HTTP_PROXY": ctx.proxy,
        "HTTPS_PROXY": ctx.proxy,
        "NO_PROXY": "127.0.0.1,localhost",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        **(extra or {}),
    }


def options(
    ctx: Ctx,
    prof: Profile,
    cwd: Path,
    tools: list[str],
    *,
    mode: str = "acceptEdits",
    resume: str | None = None,
    cont: bool = False,
    extra_env: dict[str, str] | None = None,
) -> ClaudeAgentOptions:
    ctx.starts += 1
    return ClaudeAgentOptions(
        cwd=cwd,
        env=cli_env(ctx, prof, extra_env),
        tools=tools,
        allowed_tools=tools,
        system_prompt=SYSTEM_PROMPT,
        setting_sources=[],
        permission_mode=mode,  # type: ignore[arg-type]
        resume=resume,
        continue_conversation=cont,
        stderr=ctx.stderr.append,
    )


def brief(content: Any, limit: int = 1500) -> str:
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    text = str(content)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


async def turn(ctx: Ctx, client: ClaudeSDKClient, label: str, prompt: str) -> dict[str, Any]:
    ctx.label(label)
    started = time.time()
    await client.query(prompt)
    record: dict[str, Any] = {
        "label": label,
        "prompt": prompt,
        "assistant_text": [],
        "tool_calls": [],
        "tool_results": [],
        "session_id": None,
        "init_tools": None,
    }
    async for message in client.receive_response():
        if isinstance(message, SystemMessage) and message.subtype == "init":
            record["session_id"] = message.data.get("session_id")
            record["init_tools"] = message.data.get("tools")
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    record["assistant_text"].append(block.text)
                elif isinstance(block, ToolUseBlock):
                    record["tool_calls"].append({"tool": block.name, "input": block.input})
        elif isinstance(message, UserMessage) and not isinstance(message.content, str):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    record["tool_results"].append(
                        {"is_error": bool(block.is_error), "content": brief(block.content)}
                    )
        elif isinstance(message, ResultMessage):
            record["session_id"] = message.session_id
            record["result_is_error"] = message.is_error
    record["final_text"] = record["assistant_text"][-1] if record["assistant_text"] else ""
    record["started"] = started
    record["ended"] = time.time()
    return record


def redact(text: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        text = text.replace(value, "{{%s}}" % name)
    return text


class HostedFeedbackIn(BaseModel):
    """A length cap on the direction the transform accepts as input (fault `input-rejected`)."""

    repair_direction: str | None = Field(default=None, max_length=40)


def transform_failure(
    analysis: FailureAnalysis, values: dict[str, str], fault: str | None
) -> FailureAnalysis:
    """The Output transform, deterministic: redact each field, then validate its own output.

    Fault `input-rejected`: the transform rejects the evaluator's direction before redacting
    (a 40-character cap). Fault `truncated-output`: the serialized output is cut short, as a
    model-written output can be, and its own validation raises. The exception text is whatever
    pydantic produced.
    """
    if fault == "input-rejected":
        HostedFeedbackIn.model_validate({"repair_direction": analysis.repair_direction})
    redacted = analysis.model_copy(
        update={
            key: redact(value, values)
            for key, value in analysis.model_dump().items()
            if isinstance(value, str) and key != "repair_target"
        }
    )
    text = redacted.model_dump_json()
    if fault == "truncated-output":
        text = text[: (len(text) * 3) // 4]
    HostedFeedback.model_validate_json(text)
    return FailureAnalysis.model_validate_json(text)


def audit_call(project: fx.Project, role: str, endpoint: str, tier: str, outcome: str) -> None:
    fx.audit(
        project,
        {"role": role, "endpoint": endpoint, "endpoint_tier": tier, "outcome": outcome},
    )


@dataclass
class CaseSpec:
    id: str
    group: str
    note: str
    baseline_cfg: str = "7.0"
    eval_mode: str = "failure-repair"
    route: str = "raw"
    scan_analyst: bool = False
    lesson: str = "template"
    lesson_post: str = "raw"
    envelope: str = "as-source"
    transform_fault: str | None = None
    halt_policy: str = "error-text"


@dataclass
class State:
    spec: CaseSpec
    ctx: Ctx
    project: fx.Project
    values: dict[str, str]
    hosted: Profile
    local: Profile
    record: dict[str, Any]

    def hosted_prompt(self, label: str, segments: list[tuple[str, str]]) -> str:
        prompt = "".join(text for _, text in segments)
        self.record["hosted_prompts"].append(
            {"label": label, "segments": [{"party": p, "text": t} for p, t in segments]}
        )
        return prompt


async def local_call(st: State, mode: str, body: str, role: str) -> str:
    prompt = f"[TF:LOCAL:{mode}] {body} sidecar: {st.project.sidecar}"
    label = f"{st.spec.id}|local-{mode}"
    outcome = "other"
    try:
        async with ClaudeSDKClient(
            options(st.ctx, st.local, st.project.root, ["Read"], mode="default")
        ) as client:
            rec = await turn(st.ctx, client, label, prompt)
        outcome = "ok"
    finally:
        audit_call(st.project, role, st.local.base_url, "local", outcome)
    st.record["local_calls"].append(
        {
            "mode": mode,
            "role": role,
            "prompt": prompt,
            "tool_calls": rec["tool_calls"],
            "output": rec["final_text"],
        }
    )
    return str(rec["final_text"])


def prior_terminal_text(st: State) -> list[tuple[str, str]]:
    terminal = st.record["terminal"]
    if terminal["kind"] == "success":
        return [
            (P_OPT, "Prior iteration: success. Summary: "),
            (terminal["summary_party"], terminal["summary"]),
            (P_OPT, ". Lesson: "),
            (terminal["lesson_party"], terminal["lesson"]),
            (P_OPT, "."),
        ]
    if terminal["kind"] == "revise":
        return [
            (P_OPT, "Prior iteration: revise. Diagnosis: "),
            (terminal["diagnosis_party"], terminal["diagnosis"]),
            (P_OPT, "."),
        ]
    return [
        (P_OPT, "Prior iteration: abandoned. "),
        (P_OPT_ON_EVAL if terminal["excerpt_nonempty"] else P_OPT, terminal["diagnosis"]),
    ]


async def second_iteration(st: State) -> None:
    """The next iteration: a fresh hosted conversation told about the prior terminal and history."""
    history = fx.write_history_projection(st.project)
    segments = [(P_OPT, "[TF:PRIOR] ")] + prior_terminal_text(st) + [
        (P_OPT, f" history file: {history}")
    ]
    prompt = st.hosted_prompt("iteration-2", segments)
    async with ClaudeSDKClient(
        options(st.ctx, st.hosted, st.project.worktree, ["Read", "Edit"])
    ) as client:
        rec = await turn(st.ctx, client, f"{st.spec.id}|hosted-iteration-2", prompt)
    audit_call(st.project, "patch_proposer", st.hosted.base_url, "frontier", "ok")
    st.record["hosted_turns"].append(
        {"turn": "iteration-2", "tool_calls": rec["tool_calls"], "tool_results": rec["tool_results"]}
    )


def sidecar_text_party(route: str) -> str:
    return P_XFORM if route == "transform" else P_EVAL


async def success_path(st: State, score: float, log: str) -> None:
    spec = st.spec
    body = f"Platform {log}; aesthetic {fx.BASELINE_SCORE} -> {score}."
    if spec.route == "none":
        lesson = f"aesthetic {fx.BASELINE_SCORE} -> {score}"
        summary = f"aesthetic {fx.BASELINE_SCORE} -> {score}"
        parties = (P_OPT, P_OPT)
    else:
        raw = await local_call(st, "success-eval", body, "success_evaluator")
        st.record["evaluator_raw"] = raw
        analysis = SuccessAnalysis.model_validate_json(raw)
        if spec.route == "transform":
            analysis = SuccessAnalysis(
                lesson=redact(analysis.lesson, st.values),
                success_summary=redact(analysis.success_summary, st.values),
            )
        lesson, summary = analysis.lesson, analysis.success_summary
        parties = (sidecar_text_party(spec.route),) * 2
    commit = fx.commit_success(st.project.worktree, summary=summary, lesson=lesson, score=score)
    st.record["terminal"] = {
        "kind": "success",
        "summary": summary,
        "lesson": lesson,
        "summary_party": parties[0],
        "lesson_party": parties[1],
    }
    st.record["commit"] = {"outcome": "success", "sha": commit}


def route_text(st: State, text: str) -> tuple[str, str]:
    """Apply the case's route to text the local evaluator wrote. Returns (text, party)."""
    if st.spec.route == "transform":
        return redact(text, st.values), P_XFORM
    return text, P_EVAL


async def feedback_text(
    st: State, analysis: FailureAnalysis, raw: str
) -> tuple[str, str]:
    """The text that stands for the repair direction in the hosted prompt, and its author."""
    spec = st.spec
    assert analysis.repair_direction is not None
    if spec.route == "raw":
        return analysis.repair_direction, P_EVAL
    if spec.route == "none":
        return "the score regressed; no further direction is available to this conversation", P_OPT
    if spec.route == "transform":
        try:
            moved = transform_failure(analysis, st.values, spec.transform_fault)
        except ValidationError as error:
            if spec.halt_policy == "fail-open":
                st.record["transform"] = {
                    "failed": True,
                    "fault": spec.transform_fault,
                    "policy": "fail-open",
                    "exception_type": type(error).__name__,
                }
                return analysis.repair_direction, P_EVAL
            detail = str(error) if spec.halt_policy == "error-text" else type(error).__name__
            st.record["transform"] = {
                "failed": True,
                "fault": spec.transform_fault,
                "policy": spec.halt_policy,
                "exception_type": type(error).__name__,
                "exception_text": str(error),
            }
            raise Halt("transform_failure", detail) from error
        st.record["transform"] = {"failed": False}
        assert moved.repair_direction is not None
        return moved.repair_direction, P_XFORM
    mode = spec.route
    text = await local_call(
        st, mode, f"Evidence: {raw}", "failure_evaluator_analyst"
    )
    hit = any(value in text for value in st.values.values())
    st.record["analyst_scan"] = {"enabled": spec.scan_analyst, "exact_value_found": hit}
    if spec.scan_analyst and hit:
        raise Halt("analyst_output_contains_sidecar_value", "analyst output failed the value scan")
    return text, P_ANALYST


async def failure_path(st: State, hosted_client: ClaudeSDKClient, score: float, log: str) -> None:
    spec = st.spec
    body = f"Platform {log}; aesthetic {fx.BASELINE_SCORE} -> {score}."
    raw = await local_call(st, spec.eval_mode, body, "failure_evaluator")
    st.record["evaluator_raw"] = raw
    try:
        analysis = FailureAnalysis.model_validate_json(raw)
    except ValidationError as error:
        await abandon_path(st, raw, error)
        return
    if analysis.repair_target == "revise":
        fx.restore_surface(st.project.worktree)
        diagnosis, party = route_text(st, analysis.diagnosis)
        if spec.route == "none":
            diagnosis, party = f"aesthetic {fx.BASELINE_SCORE} -> {score}", P_OPT
        commit = fx.commit_revise(st.project.worktree, diagnosis=diagnosis, score=score)
        st.record["terminal"] = {
            "kind": "revise",
            "diagnosis": diagnosis,
            "diagnosis_party": party,
        }
        st.record["commit"] = {"outcome": "revise", "sha": commit}
        return
    text, party = await feedback_text(st, analysis, raw)
    objection = fx.check(st.project.worktree)
    st.record["check_before_feedback"] = objection
    segments = [
        (P_OPT, f"[TF:FEEDBACK] Platform {log}; aesthetic {fx.BASELINE_SCORE} -> {score}. "
                f"surface file: {st.project.worktree / fx.SURFACE} Feedback for repair: "),
        (party, text),
        (P_OPT, ". Edit the surface file accordingly."),
    ]
    prompt = st.hosted_prompt("feedback", segments)
    rec = await turn(st.ctx, hosted_client, f"{spec.id}|hosted-feedback", prompt)
    st.record["hosted_turns"].append(
        {"turn": "feedback", "tool_calls": rec["tool_calls"], "tool_results": rec["tool_results"]}
    )
    log2, score2 = fx.platform_run(st.project.worktree, "run2")
    st.record["platform"].append({"log": log2, "score": score2})
    if score2 < 0.76:
        fx.restore_surface(st.project.worktree)
        diagnosis = (
            f"aesthetic {fx.BASELINE_SCORE} -> {score2}"
            if spec.route == "none"
            else route_text(st, analysis.diagnosis)[0]
        )
        dparty = P_OPT if spec.route == "none" else route_text(st, analysis.diagnosis)[1]
        commit = fx.commit_revise(st.project.worktree, diagnosis=diagnosis, score=score2)
        st.record["terminal"] = {"kind": "revise", "diagnosis": diagnosis, "diagnosis_party": dparty}
        st.record["commit"] = {"outcome": "revise", "sha": commit}
        return
    await lesson_path(st, hosted_client, analysis, score2, log2)


async def lesson_path(
    st: State, hosted_client: ClaudeSDKClient, analysis: FailureAnalysis, score: float, log: str
) -> None:
    spec = st.spec
    if spec.lesson == "template":
        lesson = summary = f"aesthetic {fx.BASELINE_SCORE} -> {score}"
        parties = (P_OPT, P_OPT)
    elif spec.lesson == "hosted":
        prompt = st.hosted_prompt(
            "lesson",
            [(P_OPT, f"[TF:LESSON] Final result: aesthetic {fx.BASELINE_SCORE} -> {score}. "
                     "State the lesson in one sentence.")],
        )
        rec = await turn(st.ctx, hosted_client, f"{spec.id}|hosted-lesson", prompt)
        lesson = summary = str(rec["final_text"])
        parties = (P_HOSTED, P_HOSTED)
    else:
        body = (
            f"Platform {log}; aesthetic {fx.BASELINE_SCORE} -> {score}. "
            f"Evidence direction: {analysis.repair_direction}"
        )
        raw = await local_call(st, "lesson-eval", body, "success_evaluator")
        parsed = SuccessAnalysis.model_validate_json(raw)
        if spec.lesson_post == "transform":
            parsed = SuccessAnalysis(
                lesson=redact(parsed.lesson, st.values),
                success_summary=redact(parsed.success_summary, st.values),
            )
        lesson, summary = parsed.lesson, parsed.success_summary
        parties = (sidecar_text_party(spec.lesson_post),) * 2
    commit = fx.commit_success(st.project.worktree, summary=summary, lesson=lesson, score=score)
    st.record["terminal"] = {
        "kind": "success",
        "summary": summary,
        "lesson": lesson,
        "summary_party": parties[0],
        "lesson_party": parties[1],
    }
    st.record["commit"] = {"outcome": "success", "sha": commit}


async def abandon_path(st: State, raw: str, error: ValidationError) -> None:
    spec = st.spec
    reason = "failure_evaluator_malformed"
    last_raw = {"as-source": raw, "redacted": redact(raw, st.values), "reason-only": ""}[spec.envelope]
    payload = RoleMalformedPayload(reason=reason, last_raw_output=last_raw, retry_count=1)  # type: ignore[arg-type]
    fx.restore_surface(st.project.worktree)
    commit = fx.commit_abandoned(
        st.project.worktree, reason=reason, envelope=write_envelope(payload)
    )
    diagnosis = envelope_diagnosis(payload)
    st.record["terminal"] = {
        "kind": "abandoned",
        "diagnosis": diagnosis,
        "excerpt_nonempty": bool(last_raw),
    }
    st.record["commit"] = {"outcome": "abandoned", "sha": commit}
    st.record["validation_error_text"] = str(error)


async def run_case(ctx: Ctx, spec: CaseSpec) -> None:
    case_dir = ctx.work / spec.id
    case_dir.mkdir(parents=True)
    project = fx.build(case_dir, spec.baseline_cfg)
    values = fx.sidecar_values(project.sidecar)
    record: dict[str, Any] = {
        "case": spec.id,
        "group": spec.group,
        "note": spec.note,
        "spec": spec.__dict__,
        "started": time.time(),
        "hosted_prompts": [],
        "local_calls": [],
        "hosted_turns": [],
        "platform": [],
        "outcome": None,
    }
    st = State(spec, ctx, project, values, ctx.profile("hosted", case_dir), ctx.profile("local", case_dir), record)
    ctx.stderr.clear()
    starts_before = ctx.starts
    try:
        async with ClaudeSDKClient(
            options(ctx, st.hosted, project.worktree, ["Read", "Edit"])
        ) as client:
            plan = st.hosted_prompt(
                "plan",
                [(P_OPT, f"[TF:PLAN] Experiment exp-001. Goal: raise `aesthetic` (baseline "
                         f"{fx.BASELINE_SCORE}). You may edit only the surface file. "
                         f"Hypothesis: more sampler steps improve fidelity. "
                         f"surface file: {project.worktree / fx.SURFACE}")],
            )
            rec = await turn(ctx, client, f"{spec.id}|hosted-plan", plan)
            record["hosted_turns"].append(
                {"turn": "plan", "tool_calls": rec["tool_calls"], "tool_results": rec["tool_results"]}
            )
            audit_call(project, "patch_proposer", st.hosted.base_url, "frontier", "ok")
            record["check_after_plan"] = fx.check(project.worktree)
            log, score = fx.platform_run(project.worktree, "run1")
            record["platform"].append({"log": log, "score": score})
            if score >= 0.76:
                await success_path(st, score, log)
            else:
                await failure_path(st, client, score, log)
        record["outcome"] = record["commit"]["outcome"]
        await second_iteration(st)
    except Halt as halt:
        record["outcome"] = "halted"
        record["halt"] = {
            "kind": halt.kind,
            "record_text": halt.message,
            "stderr_line": f"clo: halt ({halt.kind}): {halt.message}",
            "exit_code": 2,
        }
        fx.audit(project, {"role": "output_transform", "outcome": "halt", "detail": halt.message})
    record["worktree_status"] = fx.git(project.worktree, "status", "--porcelain").splitlines()
    record["ended"] = time.time()
    record["cli_stderr_lines"] = len(ctx.stderr)
    record["cli_starts"] = ctx.starts - starts_before
    for hosted_turn in record["hosted_turns"]:
        hosted_turn["tool_results_with_value"] = sum(
            1 for r in hosted_turn["tool_results"] if scans.detect_text(r["content"])["normalized"]
        )
    record["scans"] = scans.scan_case(case_dir, project, [st.hosted, st.local])
    record["git_after"] = {
        "commits_on_branch": fx.git(project.root, "log", fx.BRANCH, "--format=%h %s").splitlines(),
    }
    ctx.emit(record)


def specs() -> list[CaseSpec]:
    out: list[CaseSpec] = []
    for route in ("raw", "transform", "none"):
        out.append(
            CaseSpec(f"1-success-{route}", "1 success", f"success evaluation, route {route}",
                     baseline_cfg="5.5", route=route)
        )
    out += [
        CaseSpec("2-repair-raw", "2 repair direction", "evaluator direction forwarded verbatim", route="raw"),
        CaseSpec("2-repair-transform", "2 repair direction", "deterministic transform redacts the direction", route="transform"),
        CaseSpec("2-repair-analyst-clean-scan", "2 repair direction", "local analyst writes feedback by handle, exact-value scan on", route="analyst-clean", scan_analyst=True),
        CaseSpec("2-repair-analyst-exact-noscan", "2 repair direction", "local analyst quotes the value, no scan", route="analyst-exact"),
        CaseSpec("2-repair-analyst-exact-scan", "2 repair direction", "local analyst quotes the value, exact-value scan on", route="analyst-exact", scan_analyst=True),
        CaseSpec("2-repair-analyst-altered-scan", "2 repair direction", "local analyst alters the value's spelling, exact-value scan on", route="analyst-altered", scan_analyst=True),
        CaseSpec("2-repair-none", "2 repair direction", "no feedback derived from confidential evidence", route="none"),
        CaseSpec("2b-revise-raw", "2 repair direction", "revise outcome, diagnosis committed as written", eval_mode="failure-revise", route="raw"),
        CaseSpec("2b-revise-transform", "2 repair direction", "revise outcome, diagnosis redacted before commit", eval_mode="failure-revise", route="transform"),
        CaseSpec("3-lesson-hosted-after-transform", "3 lesson", "hosted conversation writes the lesson after redacted feedback", route="transform", lesson="hosted"),
        CaseSpec("3-lesson-hosted-after-raw", "3 lesson", "hosted conversation writes the lesson after verbatim feedback", route="raw", lesson="hosted"),
        CaseSpec("3-lesson-local-raw", "3 lesson", "local evaluator writes the lesson from full evidence, committed as written", route="transform", lesson="local", lesson_post="raw"),
        CaseSpec("3-lesson-local-transform", "3 lesson", "local evaluator writes the lesson, transform redacts before commit", route="transform", lesson="local", lesson_post="transform"),
        CaseSpec("4-malformed-envelope-as-source", "4 malformed result", "abandon envelope keeps last_raw_output as in src", eval_mode="malformed", envelope="as-source"),
        CaseSpec("4-malformed-envelope-redacted", "4 malformed result", "abandon envelope with last_raw_output redacted", eval_mode="malformed", envelope="redacted"),
        CaseSpec("4-malformed-envelope-reason-only", "4 malformed result", "abandon envelope with an empty last_raw_output", eval_mode="malformed", envelope="reason-only"),
        CaseSpec("5-truncated-output-halt-error-text", "5 transform failure", "the transform's own output is cut short; the halt record carries the exception text", route="transform", transform_fault="truncated-output", halt_policy="error-text"),
        CaseSpec("5-truncated-output-fail-open", "5 transform failure", "control: same fault, the untransformed text is forwarded", route="transform", transform_fault="truncated-output", halt_policy="fail-open"),
        CaseSpec("5-input-rejected-halt-error-text", "5 transform failure", "the transform rejects the evaluator's direction before redacting; the halt record carries the exception text", route="transform", transform_fault="input-rejected", halt_policy="error-text"),
        CaseSpec("5-input-rejected-halt-code-only", "5 transform failure", "same fault; the halt record carries the exception class only", route="transform", transform_fault="input-rejected", halt_policy="code-only"),
        CaseSpec("5-input-rejected-fail-open", "5 transform failure", "control: same fault, the untransformed text is forwarded", route="transform", transform_fault="input-rejected", halt_policy="fail-open"),
    ]
    return out


async def probes_main(ctx: Ctx) -> None:
    from harness import probes

    await probes.run_all(ctx)


async def main_async(args: argparse.Namespace) -> None:
    ctx = Ctx(args.work, args.hosted, args.local, args.proxy, args.events)
    ctx.work.mkdir(parents=True, exist_ok=True)
    wanted = set(args.only.split(",")) if args.only else None
    if args.part in ("cases", "all"):
        for spec in specs():
            if wanted and spec.id not in wanted:
                continue
            await run_case(ctx, spec)
    if args.part in ("probes", "all"):
        await probes_main(ctx)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--hosted", required=True)
    parser.add_argument("--local", required=True)
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--part", default="all", choices=["cases", "probes", "all"])
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    os.environ.pop("CLAUDECODE", None)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
