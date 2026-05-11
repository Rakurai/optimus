# Implementation Spec Template

The coding agent should produce a detailed implementation spec containing the following sections before starting implementation. This template reflects the v1 scope defined in [PRD.md](PRD.md).

## Required sections

1. Final architecture diagram.
2. Module breakdown (deterministic core, agent phases, adapters, CLI, MCP server, models).
3. Interfaces and data models (Pydantic models for all agent phase inputs/outputs, EvaluationResult, Manifest, Policy).
4. CLI command definitions (`init`, `scaffold`, `validate`, `evaluate`, `optimize`, `apply`, `status`, `history`, `show`, `lessons`).
5. Manifest schema (`clo/manifest.json` — identity, runtime, contracts, surface, secrets).
6. Optimization policy schema (`clo/policy.yaml` — objective, promotion, stop conditions, optimizer, secrets, surface constraints).
7. Evaluation result schema (aggregate_metrics, passed, evaluator_version, failure_summary, failure_modes, details).
8. Evaluator command contract (`--plugin-dir`, `--manifest`, `--policy`, `--trace-dir`; stdout JSON; exit codes).
9. Git experiment lineage design (branch namespace `clo/experiments/<run-id>`, commit message format with Git trailers, trailer parsing).
10. Agent phase design (failure analyst, experiment planner, patch proposer, sanity repair, memory summarizer — system prompts, context assembly, Pydantic response models).
11. Experiment History MCP Server implementation plan (4 read-only tools wrapping CLI subcommands via FastMCP).
12. Runtime adapter interface (`validate`, `run_and_evaluate`) and CLI adapter implementation.
13. Candidate isolation strategy (git worktree lifecycle — create, write, validate, evaluate, commit/discard, cleanup).
14. Surface compliance and validation (surface compliance from git diff, syntax validation, adapter validation, sanity repair flow).
15. Promotion gate logic (`constrained_objective`, `threshold`, `weighted_score`).
16. Error handling strategy (validation failure → repair, execution failure → commit as failed, infrastructure failure → abort).
17. Secrets management and redaction implementation.
18. Memory design (lessons.md, failed_directions.md — append-only, committed per experiment, excluded from `clo apply` by default).
19. Logging, progress output, and `--output json` design.
20. Resumability (resume from last commit, orphaned worktree cleanup).
21. Test plan (unit, integration with mock agents, smoke with real LLM).
22. Example target plugin scaffold (`clo scaffold plugin`).
23. Open questions and unresolved decisions.

## Process rule

The coding agent should not start implementation until the spec is reviewed.
