# ADR-0002: Split git_ops into git_ops and experiment_history

## Status

Accepted. The proposed `git_store.py` name never shipped. Git operations stayed in `git_ops.py`.

The split holds: `git_ops` owns Git plumbing and `experiment_history` owns pure derivation. Parts of the body describe mechanisms that no longer exist. The memory file I/O that `memory.py` carried is gone, because the framework keeps no memory side channel (ADR-0013). `satisfies_constraints(metrics, constraints)` is gone, and eligibility is now the adapter-reported constraint statuses on each result. A result is feasible when every status is `passed`, and the best experiment, the measured parent and `clo apply` consider only feasible results (`docs/architecture.md`, Git-Backed Experiment Lineage). `get_experiment_log` lives in `git_ops`.

## Context

`src/clo/core/git_ops.py` (318 LOC) currently mixes four distinct concerns:

1. **Git plumbing** — `run_git()`, branch operations, commit creation.
2. **Commit message parsing** — regex-based extraction of structured metadata from trailers.
3. **Experiment history derivation** — `derive_best_experiment()`, `derive_stall_count()`, constraint satisfaction.
4. **State queries** — `get_experiment_log()`, `get_head_sha()`, `branch_exists()`.

Meanwhile, `isolation.py` (54 LOC) and `memory.py` (49 LOC) are thin wrappers that each serve a single caller. Applying the deletion test: removing either concentrates their logic into the caller without increasing complexity.

The problem: you cannot test experiment derivation logic (best experiment selection, stall detection) without standing up a git repository, because the derivation functions live next to the git subprocess calls.

## Decision

Split into two modules:

### `src/clo/core/git_store.py` — filesystem operations

All git plumbing, worktree lifecycle, and file I/O. Absorbs `isolation.py` and `memory.py`.

Responsibilities:
- `run_git(*args, cwd)` — subprocess wrapper
- Branch operations: `create_branch`, `checkout_branch`, `branch_exists`, `current_branch`, `get_head_sha`
- Worktree lifecycle: `create_worktree`, `remove_worktree`, `cleanup_orphaned_worktrees`, `worktree_context`
- Commit operations: `commit_experiment(...)` — builds structured commit message with trailers
- Raw log retrieval: `get_raw_experiment_commits(branch, cwd) -> list[RawCommit]` — returns commit sha + message pairs

### `src/clo/core/experiment_history.py` — pure derivation logic

All parsing and business logic. Takes data, returns data. No subprocess calls, no I/O.

Responsibilities:
- `parse_commit_message(message: str) -> ExperimentRecord`
- `derive_experiment_log(raw_commits: list[RawCommit]) -> list[ExperimentRecord]`
- `derive_best_experiment(experiments, policy) -> ExperimentRecord | None`
- `derive_stall_count(experiments, policy) -> int`
- `satisfies_constraints(metrics, constraints) -> bool`

### Convenience function at the seam

The outer loop still needs `get_experiment_log(branch, cwd)`. This becomes a composed call:

```python
def get_experiment_log(branch: str, *, cwd: Path) -> list[ExperimentRecord]:
    raw = git_store.get_raw_experiment_commits(branch, cwd=cwd)
    return experiment_history.derive_experiment_log(raw)
```

This can live in `git_store.py` (it depends on both, and callers think of it as "get from git") or as a standalone `get_experiment_log` in whichever module the outer loop imports.

## Consequences

- **Naming**: The implementation kept `git_ops.py` instead of renaming to `git_store.py`. The split is `git_ops.py` (git plumbing, worktree lifecycle, memory I/O, commit operations) + `experiment_history.py` (pure parsing and derivation logic).
- **Locality**: All experiment-reasoning logic (parsing, best-selection, stall counting) lives in one module, testable with plain strings and lists.
- **Leverage**: `experiment_history` functions become the unit test surface for complex logic. No `tmp_path` git repos needed.
- **Deletion**: `isolation.py` and `memory.py` are deleted. Their functions moved into `git_ops.py`.
- **Test split**: `test_git_ops.py` (needs real git) and `test_experiment_history.py` (pure data, fast).
- **No interface change for callers**: `get_experiment_log(branch, cwd)` still works — it internally composes two steps.
