"""Optimizer workflow executors.

Each executor is a node in the optimizer graph workflow:
  batch_eval → eval_reasoning → load_history → propose_prompt → evaluate_candidate → promote/reject
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import re
import subprocess
from typing import Any

from agent_framework import WorkflowContext, executor

from ..repair_orders.utils import get_openai_client_from_project
from .messages import (
    BatchEvalResult,
    CandidateEvalResult,
    Diagnosis,
    OptimizeRequest,
    OptimizeResult,
    OptimizerInput,
    PromptCandidate,
)

OPTIMIZER_MODEL = os.getenv("OPTIMIZER_MODEL", "gpt-5.4")

# ---------------------------------------------------------------------------
# Executor 1: Batch Eval — run the extraction workflow on all test documents
# ---------------------------------------------------------------------------

OPTIMIZER_SYSTEM_PROMPT = """\
You are a prompt engineer optimizing a system prompt for a document extraction pipeline.
The pipeline extracts structured JSON from BMW repair order PDFs via OCR + LLM.

You will receive:
1. The current system prompt being optimized
2. A diagnosis of what's going wrong (from an evaluation analyst)
3. History of previous optimization attempts (what was tried, whether it worked)

Your job: propose an improved system prompt that addresses the diagnosed failures.

Respond with ONLY valid JSON matching this schema:
{
  "prompt": "<the full replacement system prompt — must be complete, not a diff>",
  "hypothesis": "<one-sentence theory of what's wrong>",
  "rationale": "<why this change should help, referencing the diagnosis>",
  "targeted_failures": ["<pattern names this change addresses>"]
}

Rules:
- The "prompt" field must be the COMPLETE new system prompt (it replaces the file entirely)
- Do not remove instructions that are working — only add/modify what addresses the diagnosis
- Check the history to avoid re-proposing changes that were already tried and failed
- Keep the prompt concise — longer is not always better
- The prompt should include both extraction instructions AND the JSON schema
"""


@executor(id="batch_eval")
async def batch_eval(msg: OptimizeRequest, ctx: WorkflowContext[BatchEvalResult]) -> None:
    """Run the extraction workflow on all test documents and score against ground truth.

    Discovers PDF/JSON pairs in data_dir, runs process_repair_order() for each,
    then scores with precision/recall via the local evaluation runner.
    """
    from ..repair_orders.evaluation.flatten import prepare_row
    from ..repair_orders.evaluation.harness import evaluate
    from ..repair_orders.workflow import process_repair_order

    data_dir = msg.data_dir or os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "repair-orders")
    data_dir = os.path.abspath(data_dir)

    # Load current prompt
    prompt_file = msg.prompt_file or os.path.join(data_dir, "system_prompt.txt")
    try:
        with open(prompt_file) as f:
            current_prompt = f.read()
    except FileNotFoundError:
        current_prompt = ""

    # Discover PDF/JSON pairs
    pdf_files = sorted(glob.glob(os.path.join(data_dir, "*.pdf")))
    rows: list[dict] = []
    per_document: list[dict[str, Any]] = []

    for pdf_path in pdf_files:
        doc_id = os.path.splitext(os.path.basename(pdf_path))[0]
        gt_path = os.path.join(data_dir, f"{doc_id}.json")

        if not os.path.exists(gt_path):
            continue

        with open(gt_path) as f:
            ground_truth = json.load(f)

        # Run extraction workflow
        result_json_str = await process_repair_order(pdf_path, doc_id)
        try:
            prediction = json.loads(result_json_str) if isinstance(result_json_str, str) else result_json_str
        except (json.JSONDecodeError, TypeError):
            prediction = {}

        row = prepare_row(prediction, ground_truth)
        rows.append(row)
        per_document.append({"doc_id": doc_id})

    # Run local evaluation
    report = evaluate(rows=rows, metrics=["precision", "recall"], percentile=25, percentile_mode="bottom")

    precision = report.get("precision", 0.0)
    recall = report.get("recall", 0.0)
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

    result = BatchEvalResult(
        precision=precision,
        recall=recall,
        f1=f1,
        per_document=per_document,
        failures=report.get("failures", [])[:50],
        per_field=report.get("per_field", {}),
        current_prompt=current_prompt,
        prompt_file=prompt_file,
        data_dir=data_dir,
        branch=msg.branch,
    )

    print(f"[batch_eval] P={precision:.4f} R={recall:.4f} F1={f1:.4f} across {len(per_document)} documents")
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 2: Evaluation Reasoning — diagnose failures via eval_reader_agent
# ---------------------------------------------------------------------------


@executor(id="eval_reasoning")
async def eval_reasoning(msg: BatchEvalResult, ctx: WorkflowContext[Diagnosis]) -> None:
    """Analyze eval output via the eval_reader_agent and produce a structured diagnosis."""
    from ..repair_orders.evaluation.eval_reader_agent import agent

    # Build the eval report as input
    reasoning_input = json.dumps(
        {
            "precision": msg.precision,
            "recall": msg.recall,
            "f1": msg.f1,
            "num_documents": len(msg.per_document),
            "failures": msg.failures[:50],
            "per_field": msg.per_field,
        },
        indent=2,
        default=str,
    )

    session = agent.create_session()
    response = await agent.run(reasoning_input, session=session)
    raw = response.text or "{}"

    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {}

    # The skill produces {"directives": [...]} — map to Diagnosis fields
    directives = parsed.get("directives", [])
    if directives:
        # Build diagnosis summary from directives
        diagnosis_text = "; ".join(d.get("issue", "") for d in directives[:3])
        failure_patterns = [
            {
                "pattern": d.get("issue", ""),
                "frequency": str(d.get("evidence", {}).get("affected_fields", "?")),
                "severity": "high" if d.get("priority", 99) == 1 else "med",
                "category": d.get("target", "unknown"),
            }
            for d in directives
        ]
        root_cause = directives[0].get("action", "") if directives else ""
        priority = directives[0].get("issue", "") if directives else ""
    else:
        # Fallback: try the old diagnosis format or use raw text
        diagnosis_text = parsed.get("diagnosis", raw[:500] if raw else "Failed to parse reasoning output")
        failure_patterns = parsed.get("failure_patterns", [])
        root_cause = parsed.get("root_cause_hypothesis", "Unknown")
        priority = parsed.get("priority", "Unknown")

    result = Diagnosis(
        eval_results=msg,
        diagnosis=str(diagnosis_text),
        failure_patterns=failure_patterns,
        root_cause_hypothesis=str(root_cause),
        priority=str(priority),
        current_prompt=msg.current_prompt,
        prompt_file=msg.prompt_file,
        data_dir=msg.data_dir,
        branch=msg.branch,
    )

    print(f"[eval_reasoning] Diagnosis: {result.diagnosis[:80]}...")
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 3: Load History — read past optimization attempts from git
# ---------------------------------------------------------------------------


@executor(id="load_history")
async def load_history(msg: Diagnosis, ctx: WorkflowContext[OptimizerInput]) -> None:
    """Load the last 5 optimization attempts from the experiment branch git log."""
    history = _load_git_history(msg.branch, max_entries=5)

    result = OptimizerInput(
        current_prompt=msg.current_prompt,
        diagnosis=msg,
        history=history,
        prompt_file=msg.prompt_file,
        data_dir=msg.data_dir,
        branch=msg.branch,
        score_before=msg.eval_results.f1,
    )

    print(f"[load_history] Loaded {len(history)} history entries from {msg.branch}")
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 4: Propose Prompt — LLM generates a new system prompt
# ---------------------------------------------------------------------------


@executor(id="propose_prompt")
async def propose_prompt(msg: OptimizerInput, ctx: WorkflowContext[PromptCandidate]) -> None:
    """Call the optimizer LLM to propose an improved system prompt."""
    client = get_openai_client_from_project()

    # Build history summary for the LLM
    history_summary = [
        {
            "hypothesis": h.get("hypothesis"),
            "accepted": h.get("accepted"),
            "score_delta": h.get("score_delta"),
            "diff_summary": h.get("diff_summary", "")[:500],
        }
        for h in msg.history
    ]

    user_content = json.dumps(
        {
            "current_prompt": msg.current_prompt,
            "diagnosis": {
                "diagnosis": msg.diagnosis.diagnosis,
                "failure_patterns": msg.diagnosis.failure_patterns,
                "root_cause_hypothesis": msg.diagnosis.root_cause_hypothesis,
                "priority": msg.diagnosis.priority,
            },
            "history": history_summary,
        },
        indent=2,
    )

    response = client.chat.completions.create(
        model=OPTIMIZER_MODEL,
        messages=[
            {"role": "system", "content": OPTIMIZER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        max_completion_tokens=4096,
        temperature=0.3,
    )

    raw = response.choices[0].message.content or "{}"
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {
            "prompt": msg.current_prompt,
            "hypothesis": "Failed to parse optimizer output",
            "rationale": "",
            "targeted_failures": [],
        }

    result = PromptCandidate(
        original_prompt=msg.current_prompt,
        candidate_prompt=parsed.get("prompt", msg.current_prompt),
        hypothesis=parsed.get("hypothesis", ""),
        rationale=parsed.get("rationale", ""),
        targeted_failures=parsed.get("targeted_failures", []),
        score_before=msg.score_before,
        prompt_file=msg.prompt_file,
        data_dir=msg.data_dir,
        branch=msg.branch,
        diagnosis_text=msg.diagnosis.diagnosis,
    )

    print(f"[propose_prompt] Hypothesis: {result.hypothesis}")
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 5: Evaluate Candidate — write candidate, re-eval, compare
# ---------------------------------------------------------------------------


@executor(id="evaluate_candidate")
async def evaluate_candidate(msg: PromptCandidate, ctx: WorkflowContext[CandidateEvalResult]) -> None:
    """Write candidate prompt to file, re-run batch eval, and compare to baseline."""
    from ..repair_orders.evaluation.flatten import prepare_row
    from ..repair_orders.evaluation.harness import evaluate
    from ..repair_orders.workflow import process_repair_order

    # Write candidate prompt
    with open(msg.prompt_file, "w") as f:
        f.write(msg.candidate_prompt)

    data_dir = msg.data_dir
    pdf_files = sorted(glob.glob(os.path.join(data_dir, "*.pdf")))
    rows: list[dict] = []

    for pdf_path in pdf_files:
        doc_id = os.path.splitext(os.path.basename(pdf_path))[0]
        gt_path = os.path.join(data_dir, f"{doc_id}.json")

        if not os.path.exists(gt_path):
            continue

        with open(gt_path) as f:
            ground_truth = json.load(f)

        result_json_str = await process_repair_order(pdf_path, doc_id)
        try:
            prediction = json.loads(result_json_str) if isinstance(result_json_str, str) else result_json_str
        except (json.JSONDecodeError, TypeError):
            prediction = {}

        rows.append(prepare_row(prediction, ground_truth))

    report = evaluate(rows=rows, metrics=["precision", "recall"])
    precision = report.get("precision", 0.0)
    recall = report.get("recall", 0.0)
    f1_after = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

    accepted = f1_after > msg.score_before

    if not accepted:
        # Restore original prompt
        with open(msg.prompt_file, "w") as f:
            f.write(msg.original_prompt)

    result = CandidateEvalResult(
        candidate=msg,
        score_after=f1_after,
        subscores={"precision": precision, "recall": recall},
        accepted=accepted,
    )

    print(
        f"[evaluate_candidate] F1: {msg.score_before:.4f} → {f1_after:.4f} "
        f"({'ACCEPTED' if accepted else 'REJECTED'})"
    )
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 6a: Promote — commit the accepted prompt improvement
# ---------------------------------------------------------------------------


@executor(id="promote_prompt")
async def promote_prompt(msg: CandidateEvalResult, ctx: WorkflowContext[None, OptimizeResult]) -> None:
    """Commit the improved prompt to the experiment branch."""
    candidate = msg.candidate
    score_delta = msg.score_after - candidate.score_before

    # Git commit with structured message
    subject = f"optimizer: {candidate.hypothesis} (score: {candidate.score_before:.2f} → {msg.score_after:.2f})"
    body_lines = [
        f"Metrics: {json.dumps({'aggregate': msg.score_after})}",
        f"Diagnosis: {candidate.diagnosis_text}",
        f"Reasoning: {candidate.rationale}",
        f"Targeted: {json.dumps(candidate.targeted_failures)}",
        "Accepted: true",
        f"Score-Delta: {score_delta:+.2f}",
    ]
    message = f"{subject}\n\n" + "\n".join(body_lines)

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    subprocess.run(["git", "add", "-f", candidate.prompt_file], cwd=repo_root, check=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo_root, check=True)

    result = OptimizeResult(
        accepted=True,
        score_before=candidate.score_before,
        score_after=msg.score_after,
        score_delta=score_delta,
        hypothesis=candidate.hypothesis,
        rationale=candidate.rationale,
        targeted_failures=candidate.targeted_failures,
    )

    print(f"[promote] Committed: {subject}")
    await ctx.yield_output(result)


# ---------------------------------------------------------------------------
# Executor 6b: Reject — log rejection and yield result
# ---------------------------------------------------------------------------


@executor(id="reject_prompt")
async def reject_prompt(msg: CandidateEvalResult, ctx: WorkflowContext[None, OptimizeResult]) -> None:
    """Log the rejection (prompt already restored by evaluate_candidate)."""
    candidate = msg.candidate
    score_delta = msg.score_after - candidate.score_before

    result = OptimizeResult(
        accepted=False,
        score_before=candidate.score_before,
        score_after=msg.score_after,
        score_delta=score_delta,
        hypothesis=candidate.hypothesis,
        rationale=candidate.rationale,
        targeted_failures=candidate.targeted_failures,
    )

    print(f"[reject] Rejected: {candidate.hypothesis} (delta: {score_delta:+.4f})")
    await ctx.yield_output(result)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_git_history(branch: str, max_entries: int = 5) -> list[dict[str, Any]]:
    """Parse structured commit messages from the experiment branch."""
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    cmd = [
        "git",
        "log",
        branch,
        f"-{max_entries}",
        "--format=commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%w(0,4,4)%B",
        "--date=iso",
        "-p",
        "--",
        "data/repair-orders/system_prompt.txt",
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, cwd=repo_root)
        if result.returncode != 0:
            return []
        return _parse_git_log(result.stdout)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []


def _parse_git_log(raw: str) -> list[dict[str, Any]]:
    """Parse structured git log output into history entries."""
    if not raw.strip():
        return []

    commits = re.split(r"^commit ([0-9a-f]{40})", raw, flags=re.MULTILINE)
    entries = []

    for i in range(1, len(commits), 2):
        commit_hash = commits[i]
        body = commits[i + 1] if i + 1 < len(commits) else ""
        entry = _parse_commit_body(commit_hash, body)
        if entry:
            entries.append(entry)

    return entries


def _parse_commit_body(commit_hash: str, body: str) -> dict[str, Any] | None:
    """Parse a single commit body into a structured entry."""
    lines = body.strip().splitlines()

    subject = ""
    body_start = 0
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("optimizer:"):
            subject = stripped
            body_start = idx + 1
            break
        if stripped.startswith(("Author:", "Date:")):
            continue
        if stripped and not subject:
            subject = stripped
            body_start = idx + 1
            break

    if not subject:
        return None

    hypothesis_match = re.match(r"optimizer:\s*(.+?)(?:\s*\(score:.*\))?$", subject)
    hypothesis = hypothesis_match.group(1).strip() if hypothesis_match else subject

    score_match = re.search(r"score:\s*([\d.]+)\s*→\s*([\d.]+)", subject)
    score_before = float(score_match.group(1)) if score_match else None
    score_after = float(score_match.group(2)) if score_match else None

    metrics = None
    diagnosis = ""
    reasoning = ""
    targeted: list[str] = []
    accepted = True
    score_delta = None
    diff_lines: list[str] = []
    in_diff = False

    for line in lines[body_start:]:
        stripped = line.strip()

        if stripped.startswith("diff --git") or in_diff:
            in_diff = True
            diff_lines.append(line)
            continue

        if stripped.startswith("Metrics:"):
            with contextlib.suppress(json.JSONDecodeError):
                metrics = json.loads(stripped[len("Metrics:") :].strip())
        elif stripped.startswith("Diagnosis:"):
            diagnosis = stripped[len("Diagnosis:") :].strip()
        elif stripped.startswith("Reasoning:"):
            reasoning = stripped[len("Reasoning:") :].strip()
        elif stripped.startswith("Targeted:"):
            with contextlib.suppress(json.JSONDecodeError):
                targeted = json.loads(stripped[len("Targeted:") :].strip())
        elif stripped.startswith("Accepted:"):
            accepted = stripped[len("Accepted:") :].strip().lower() == "true"
        elif stripped.startswith("Score-Delta:"):
            with contextlib.suppress(ValueError):
                score_delta = float(stripped[len("Score-Delta:") :].strip())

    diff_summary = ""
    if diff_lines:
        change_lines = [
            line for line in diff_lines if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ]
        diff_summary = "\n".join(change_lines[:20])

    return {
        "commit_hash": commit_hash,
        "hypothesis": hypothesis,
        "accepted": accepted,
        "score_before": score_before,
        "score_after": score_after,
        "score_delta": score_delta,
        "metrics": metrics,
        "diagnosis": diagnosis,
        "reasoning": reasoning,
        "targeted": targeted,
        "diff_summary": diff_summary,
    }


def prompt_hash(text: str) -> str:
    """Short hash of prompt text for tracking."""
    return hashlib.sha256(text.encode()).hexdigest()[:8]
