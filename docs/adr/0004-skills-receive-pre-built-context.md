# ADR-0004: Skills receive pre-built context, not JSON strings

## Status

Superseded by ADR-0013. There are no skills; the conversation uses built-in file tools and learns of prior experiments only from the released projection in its opening turn (`docs/architecture.md`, The Iteration and Seams).

## Context

Skills use `@skill.script()` decorators (agent_framework pattern). Currently, scripts receive raw string parameters that require deserialization on every call:

```python
@patch_validator.script(name="validate_surface_compliance", ...)
def validate_surface_compliance_script(
    worktree_path: str, manifest_json: str, baseline_ref: str
) -> str:
    import json
    manifest = Manifest.model_validate(json.loads(manifest_json))
    ...
```

Problems:

1. **Repeated deserialization** — every script call re-parses the same manifest/policy JSON.
2. **Type unsafety** — the LLM must produce valid JSON strings as tool call arguments; one typo → parse error.
3. **Large arguments** — the full manifest/policy JSON inflates token usage in tool call arguments.
4. **Coupling** — each script imports core functions directly (`check_syntax`, `get_experiment_log`), creating tight coupling across the skill/core seam.

The PRD (§10) says skills are "bundled directly with the agents that need them" and scripts return strings. But it doesn't mandate that scripts receive their context as raw JSON from the LLM.

## Decision

Skills receive typed context via closure at construction time. The skill factory pattern:

```python
def build_patch_validator(*, worktree_path: Path, manifest: Manifest, baseline_ref: str) -> Skill:
    patch_validator = Skill(
        name="patch-validator",
        description="...",
        content="...",
    )

    @patch_validator.script(name="validate_syntax", description="...")
    def validate_syntax(file_path: str) -> str:
        # worktree_path and manifest are closed over — not passed by the LLM
        target = worktree_path / file_path
        errors = check_syntax(target)
        ...

    @patch_validator.script(name="validate_surface_compliance", description="...")
    def validate_surface_compliance() -> str:
        # No arguments needed — manifest and baseline_ref are in scope
        changed_files = get_diff_stat(cwd=worktree_path, baseline=baseline_ref)
        errors = check_surface_compliance(changed_files, manifest.surface, None)
        ...

    return patch_validator
```

### What the LLM sees

Before: `validate_surface_compliance(worktree_path: str, manifest_json: str, baseline_ref: str)`
After: `validate_surface_compliance()` — zero arguments, the LLM just calls it.

The LLM passes only the information it **decides** (e.g., which file to check syntax on, which experiment to look up). Context that's constant for the entire iteration (manifest, policy, worktree path, branch, repo path) is injected.

### Compatibility with @skill.script()

The `@skill.script()` decorator works on any callable. Closures are valid. The agent_framework introspects the function signature to generate the tool schema — fewer parameters means a simpler schema for the LLM.

## Consequences

- **Simpler LLM tool calls**: Skills expose only the decisions the agent needs to make (file path, experiment ID, query string). Context is pre-wired.
- **No deserialization per call**: Manifest/policy parsed once at skill construction, reused across all script calls in the iteration.
- **Smaller token usage**: Tool schemas show fewer parameters. No JSON payloads in arguments.
- **Skill factories**: Each agent module (or executor) calls `build_patch_validator(...)` with the iteration's context. Skills are constructed per-iteration, which is fine — they're lightweight.
- **Test ergonomics**: Skills are tested by calling `build_*(test_context)` and then invoking scripts directly. No JSON string construction in tests.
- **Import coupling stays**: Scripts still import core functions (`check_syntax`, `get_experiment_log`). This is acceptable — skills ARE the integration layer between agents and core logic. The coupling is intentional and narrow (specific function imports, not broad module dependencies).
