"""Structural assertions on the iteration workflow graph.

These tests guard the *shape* of edge predicates, not their behavior. Edge
conditions in :mod:`clo.workflow.workflow` are AST-level signals about
which message a downstream executor expects — drift toward duck-typed
predicates (``hasattr(msg, "experiment_plan")``) hides intent and lets
two structurally-similar messages route to the wrong edge. Behavioral
tests covering routing live in ``test_repair_loopback_message_edge.py``,
``test_workflow_executors.py``, and the per-executor suites.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import clo.workflow.workflow as workflow_module


def _read_workflow_source() -> str:
    return Path(inspect.getsourcefile(workflow_module)).read_text()


def _edge_condition_nodes(tree: ast.AST) -> list[tuple[int, ast.AST]]:
    """Find every ``condition=...`` argument on an ``add_edge`` call."""
    out: list[tuple[int, ast.AST]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_edge"):
            continue
        for kw in node.keywords:
            if kw.arg == "condition":
                out.append((node.lineno, kw.value))
    return out


def test_no_hasattr_edges() -> None:
    """Edge ``condition=`` predicates must dispatch on type (``isinstance``),
    never on attribute presence (``hasattr``).

    A ``hasattr`` predicate matches any duck-typed message that happens to
    carry a like-named field — e.g. before this rule, the
    failure_evaluator→memory edge ``hasattr(msg, "failure_analysis")``
    routed both ``FailureEvalOutput`` AND ``RepairRequest`` to memory,
    which the repair-loopback edge had to also catch by ``hasattr`` to
    avoid double-delivery. Both edges now use ``isinstance``.
    """
    tree = ast.parse(_read_workflow_source())
    bad: list[int] = []
    for lineno, predicate in _edge_condition_nodes(tree):
        for sub in ast.walk(predicate):
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == "hasattr"
            ):
                bad.append(lineno)
    assert not bad, (
        "hasattr() inside an add_edge condition — edge predicates must "
        f"use isinstance() on typed message classes. offending lines: {bad}"
    )


def test_no_memory_summarizer_node() -> None:
    """ADR-0008 collapsed memory into the planner Role. The workflow graph
    must not declare a ``memory_summarizer`` node — adapters that need to
    persist memory do so inside their planner ``RoleRunner`` (the default
    adapter projects ``ctx.prior_terminal`` into ``lessons.md`` /
    ``failed_directions.md`` as a deterministic pre-step before the
    planner LLM call).
    """
    source = _read_workflow_source()
    assert "memory_summarizer" not in source, (
        "memory_summarizer must not appear in the workflow graph (ADR-0008)"
    )


def test_iteration_terminal_union_is_exactly_three_types() -> None:
    """ADR-0010: the workflow's output contract is a discriminated union of
    exactly three terminal messages — ``SuccessEvalOutput``,
    ``FailureEvalOutput``, ``AbandonSignal``. Adding a fourth terminal
    without updating the run loop's :func:`build_record` dispatch would
    silently land malformed records; this test makes that drift loud.
    """
    from typing import get_args

    from clo.messages import (
        AbandonSignal,
        FailureEvalOutput,
        IterationTerminal,
        SuccessEvalOutput,
    )

    assert set(get_args(IterationTerminal)) == {
        SuccessEvalOutput,
        FailureEvalOutput,
        AbandonSignal,
    }


def test_every_edge_predicate_uses_isinstance() -> None:
    """Every ``condition=lambda msg: ...`` argument on an ``add_edge`` call
    must mention ``isinstance`` somewhere in its body.

    This is a stronger restatement of ``test_no_hasattr_edges``: it catches
    any new edge predicate that drifts toward ``msg.kind == "..."``,
    ``getattr``, or other ad-hoc dispatch.
    """
    tree = ast.parse(_read_workflow_source())
    bad_predicates: list[tuple[int, str]] = []
    for lineno, predicate in _edge_condition_nodes(tree):
        uses_isinstance = any(
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Name)
            and sub.func.id == "isinstance"
            for sub in ast.walk(predicate)
        )
        if not uses_isinstance:
            bad_predicates.append((lineno, ast.unparse(predicate)))

    assert not bad_predicates, (
        "every add_edge condition must dispatch on isinstance() of a typed "
        f"message class. offending predicates: {bad_predicates}"
    )
