# Workflow Modifier: Agent Framework Skills Implementation

Building the workflow update process using the [Agent Framework Skills](https://learn.microsoft.com/en-us/agent-framework/agents/skills?pivots=programming-language-python) system — code-defined skills with `@skill.script` functions and progressive disclosure.

## Architecture

One orchestrator agent with a `SkillsProvider` that exposes 4 skills. Each skill has instructions (loaded on demand) and executable scripts the agent calls to perform actions.

```
User Request: "Add a validation step after JSON extraction"
    │
    ▼
┌─────────────────────────────────────────────────────────┐
│  WorkflowModifier Agent                                  │
│  (orchestrates skills via progressive disclosure)        │
│                                                          │
│  System prompt sees: 4 skill names + descriptions        │
│                                                          │
│  1. load_skill("workflow-planner")                        │
│     → run_skill_script("read_manifest")                  │
│     → run_skill_script("get_node_details", node_id=...)  │
│                                                          │
│  2. load_skill("executor-writer")                        │
│     → run_skill_script("write_executor", {...})          │
│                                                          │
│  3. load_skill("manifest-editor")                        │
│     → run_skill_script("add_node", {...})                │
│     → run_skill_script("add_edge", {...})                │
│                                                          │
│  4. load_skill("workflow-validator")                      │
│     → run_skill_script("validate")                       │
│     → run_skill_script("run_eval")                       │
└─────────────────────────────────────────────────────────┘
```

## Agent: Workflow Planner

**Purpose:** Understand the current workflow and produce a structured change plan.

**When invoked:** User requests a workflow modification (add node, remove node, change routing, etc.)

**Inputs:**
- User's natural language request
- `workflow.yaml` (read via `get_workflow_spec()`)
- Optionally: existing executor files for context

**Outputs:** A structured change plan:

```yaml
change_plan:
  summary: "Add JSON schema validation after extraction"
  nodes_to_add:
    - id: validate_json_schema
      description: Validate extracted JSON against repair order schema
      input: RepairOrderJSON
      output: RepairOrderJSON
      file: executors/validate_schema.py

  nodes_to_remove: []

  edges_to_add:
    - from: generate_json_from_text
      to: validate_json_schema
    - from: validate_json_schema
      to: generate_json_from_text
      condition:
        type: custom
        function: conditions.needs_retry

  edges_to_remove:
    - from: generate_json_from_text
      to: __terminal__  # was previously a terminal node

  files_to_create:
    - executors/validate_schema.py
    - conditions/needs_retry.py

  files_to_modify: []
```

**Key behaviors:**
- Never modifies files directly — only produces a plan
- Validates that referenced node IDs exist (or are being created)
- Detects conflicts (e.g., removing a node that's a target of another edge)
- Flags if message types need to be added to `types.py`

**Agent definition sketch:**

```yaml
# .github/agents/workflow-planner.agent.md
name: Workflow Planner
description: Reads workflow.yaml and plans modifications based on user requests
tools:
  - read_file
  - semantic_search
```

## Skill: Executor Writer

**Purpose:** Create or modify executor Python files based on the change plan.

**When invoked:** After the Workflow Planner produces a plan that requires new/modified executors.

**Inputs:**
- The change plan (nodes_to_add, files_to_create)
- Existing executor files (for style/pattern matching)
- `types.py` (for available message types)
- The `@executor` decorator pattern from `agent_framework`

**Outputs:** New or modified `.py` files containing executor functions.

**Template it follows:**

```python
# executors/{node_id}.py
"""<description from change plan>."""

from agent_framework import WorkflowContext, executor
from ..types import <InputType>, <OutputType>


@executor(id="<node_id>")
async def <node_id>(msg: <InputType>, ctx: WorkflowContext[<OutputType>]) -> None:
    """<description>."""
    # Implementation
    await ctx.send_message(result)
```

**Key behaviors:**
- Follows the existing executor pattern exactly (decorator, async, ctx.send_message)
- Imports types from the shared `types.py`
- If a new message type is needed, adds it to `types.py`
- Keeps executors self-contained (no cross-executor imports)

**Skill definition sketch:**

```yaml
# .github/skills/executor-writer/SKILL.md
name: Executor Writer
description: Creates or modifies workflow executor files following the @executor pattern
inputs:
  - change_plan (from Workflow Planner)
  - existing executor files (for style reference)
outputs:
  - new/modified .py files
```

## Skill: Manifest Editor

**Purpose:** Apply planned changes to `workflow.yaml`.

**When invoked:** After executor files are created/modified. Receives the change plan and updates the YAML.

**Inputs:**
- The change plan (nodes_to_add/remove, edges_to_add/remove)
- Current `workflow.yaml`

**Outputs:** Updated `workflow.yaml`.

**Operations it performs:**

| Plan field | YAML edit |
|-----------|-----------|
| `nodes_to_add` | Add entries under `nodes:` |
| `nodes_to_remove` | Remove entries from `nodes:` |
| `edges_to_add` | Append to `edges:` list |
| `edges_to_remove` | Remove from `edges:` list |

**Key behaviors:**
- Preserves YAML formatting and comments where possible
- Validates that all node IDs referenced in edges exist in nodes
- Validates that `start` node still exists after changes
- Does not modify executor files (that's the Executor Writer's job)

**Skill definition sketch:**

```yaml
# .github/skills/manifest-editor/SKILL.md
name: Manifest Editor
description: Updates workflow.yaml based on a structured change plan
inputs:
  - change_plan
  - current workflow.yaml
outputs:
  - updated workflow.yaml
```

## Skill: Workflow Validator

**Purpose:** Verify the modified workflow assembles correctly and can run.

**When invoked:** After both executor files and YAML have been updated.

**Inputs:**
- Path to `workflow.yaml`

**Outputs:** Pass/fail with diagnostics.

**What it checks:**

1. **YAML valid** — parses without error
2. **All files exist** — every `file` reference in nodes points to a real file
3. **All functions exist** — every `function` reference resolves to an importable callable
4. **All edge node IDs exist** — no dangling references
5. **No orphan nodes** — every node (except start) has at least one inbound edge
6. **Assembly succeeds** — `load_workflow()` returns without exception
7. **Type compatibility** — output type of source matches input type of target (optional, advanced)

**Implementation:** Runs `assemble.py` and catches errors:

```python
from .assemble import load_workflow, get_workflow_spec

def validate_workflow(yaml_path=None) -> dict:
    """Validate the workflow manifest and assembly."""
    errors = []

    # Check 1: YAML parses
    try:
        spec = get_workflow_spec(yaml_path)
    except Exception as e:
        return {"valid": False, "errors": [f"YAML parse error: {e}"]}

    # Check 2-4: References
    for node_id, node_spec in spec["nodes"].items():
        if not Path(node_spec["file"]).exists():
            errors.append(f"Node '{node_id}': file not found: {node_spec['file']}")

    for edge in spec["edges"]:
        if edge["from"] not in spec["nodes"]:
            errors.append(f"Edge references unknown source: {edge['from']}")
        if edge["to"] not in spec["nodes"]:
            errors.append(f"Edge references unknown target: {edge['to']}")

    # Check 5: Assembly
    try:
        workflow = load_workflow(yaml_path)
    except Exception as e:
        errors.append(f"Assembly failed: {e}")

    return {"valid": len(errors) == 0, "errors": errors}
```

**Skill definition sketch:**

```yaml
# .github/skills/workflow-validator/SKILL.md
name: Workflow Validator
description: Validates that workflow.yaml assembles into a runnable graph
inputs:
  - workflow.yaml path
outputs:
  - validation result (pass/fail + error list)
```

## Skill: Eval Runner

**Purpose:** Run the evaluation harness to check whether the workflow change affected extraction quality.

**When invoked:** After validation passes. Optional — only relevant for changes that affect output.

**Inputs:**
- Dataset path (or run workflow on test PDFs to produce one)
- Baseline scores (previous run results for comparison)

**Outputs:** Eval results + regression flag.

```python
from .evaluation import evaluate

result = evaluate(dataset_path="evaluation/eval_dataset.jsonl", mode="local")
# Compare against baseline
```

**Key behaviors:**
- Runs locally by default (no Azure deps needed for quick check)
- Compares against a stored baseline (e.g., `evaluation/baseline.json`)
- Flags regressions: "accuracy dropped from 15% to 12%"
- Doesn't block on regressions — just reports them

## Orchestration: How They Work Together

An orchestrator (the main Copilot agent, or a dedicated "Workflow Modifier" agent) invokes these in sequence:

```
User: "Add a step that validates the JSON output against the schema
       and retries extraction if required fields are missing"

1. [Workflow Planner] reads workflow.yaml
   → produces change_plan with new node + edges

2. [Executor Writer] creates executors/validate_schema.py
   → new file with @executor function

3. [Manifest Editor] updates workflow.yaml
   → adds node entry + new edges

4. [Workflow Validator] runs assembly check
   → pass ✓ (or fail → back to step 2/3 with error context)

5. [Eval Runner] runs local evaluation
   → "accuracy: 15% → 18% (improvement)" ✓
```

If validation fails, the orchestrator can loop back with the error message as context for the relevant skill to fix.

## Alternative: Single Agent With Tool Access

Instead of separate agents/skills, this could also be a single agent with access to specific tools:

```yaml
name: Workflow Modifier
tools:
  - read_file          # read workflow.yaml and executor files
  - create_file        # create new executor files
  - replace_in_file    # edit workflow.yaml
  - run_in_terminal    # run validator and eval
```

The tradeoff:

| Approach | Advantage | Disadvantage |
|----------|-----------|--------------|
| Multi-agent/skill | Each step is focused, testable, reusable | More orchestration complexity |
| Single agent | Simpler, fewer handoffs | Larger context window needed, harder to test steps independently |

For a hackathon, the single agent is probably fine. For production, the multi-skill approach gives better reliability since each step can be validated independently before moving to the next.

## File Layout for Agent/Skill Definitions

```
.github/
├── agents/
│   └── workflow-modifier.agent.md     # Orchestrator agent
├── skills/
│   ├── workflow-planner/
│   │   └── SKILL.md                   # Read YAML, produce change plan
│   ├── executor-writer/
│   │   └── SKILL.md                   # Create/modify executor .py files
│   ├── manifest-editor/
│   │   └── SKILL.md                   # Update workflow.yaml
│   ├── workflow-validator/
│   │   └── SKILL.md                   # Run assembly + checks
│   └── eval-runner/
│       └── SKILL.md                   # Run evaluation harness
```

## Open Questions

1. **Should the change plan be a file or in-memory?** Writing it to a file (e.g., `.copilot-tracking/workflow-changes/plan.yaml`) gives persistence and auditability. In-memory is simpler for single-turn interactions.

2. **How does rollback work?** If eval shows regression, should there be a skill that reverts changes? Or is git sufficient (the user just doesn't commit)?

3. **Should the Executor Writer also handle `types.py`?** Or should that be a separate micro-skill? Adding a new message type is a small edit but affects the contract between nodes.

4. **How much validation is enough?** Type compatibility checking (output of A matches input of B) is valuable but requires parsing Python type annotations from executor files. Worth the complexity?

5. **Should the orchestrator be explicit or implicit?** Explicit = a `.prompt.md` that calls skills in order. Implicit = the main Copilot agent decides which skills to invoke based on context.
