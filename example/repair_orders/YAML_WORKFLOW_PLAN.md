# YAML Workflow Representation

Exploring how to represent a graph workflow so that an LLM can understand, navigate, and modify its components.

## The Problem

Today the workflow lives in a single `workflow.py` that uses imperative `WorkflowBuilder` calls, and all executors are packed into one `executors.py`. For an LLM to modify this, it has to:

1. Understand the builder pattern and Python imports
2. Parse a monolithic executor file to find the right function
3. Know how conditions, edges, and message types relate
4. Make edits across multiple coupled locations without breaking things

What we want instead: a structure where each piece of the workflow is **independently addressable** — an LLM can find exactly where to go and edit exactly one thing.

## Core Idea: Separation of Concerns

Three separate concerns, three separate locations:

| Concern | What it answers | Where it lives |
|---------|----------------|----------------|
| **What the workflow IS** | Topology, node names, descriptions, file references | `workflow.yaml` (the manifest) |
| **What each node DOES** | Actual processing logic | One `.py` file per executor in `executors/` |
| **How it gets ASSEMBLED** | Wiring into `WorkflowBuilder` at runtime | `assemble.py` (reads YAML, imports executors, builds graph) |

The YAML is a map. The executor files are the territory. The assembly script walks the map and builds the runtime graph.

## The Manifest: `workflow.yaml`

This is the single source of truth for **structure**. It answers: what nodes exist, what they're called, where their code lives, and how they connect.

```yaml
name: repair_order_extraction
description: Extract structured JSON from repair order PDFs
start: extract_images_from_pdf

nodes:
  extract_images_from_pdf:
    file: executors/extract_images.py
    description: Convert PDF pages to PNG images at 300 DPI
    input: RepairOrderPDF
    output: ExtractedImages

  extract_text_from_images:
    file: executors/extract_text.py
    description: Run Tesseract OCR on each page image
    input: ExtractedImages
    output: OCRResult

  generate_json_from_text:
    file: executors/generate_json.py
    description: Use AI model to parse OCR text into structured JSON
    input: OCRResult
    output: RepairOrderJSON

  dummy_generate_json:
    file: executors/dummy_generate_json.py
    description: Fallback executor when no Azure endpoint is configured
    input: OCRResult
    output: RepairOrderJSON

edges:
  - from: extract_images_from_pdf
    to: extract_text_from_images

  - from: extract_text_from_images
    to: generate_json_from_text
    condition:
      type: env_check
      variable: AZURE_OPENAI_ENDPOINT
      expect: set

  - from: extract_text_from_images
    to: dummy_generate_json
    condition:
      type: env_check
      variable: AZURE_OPENAI_ENDPOINT
      expect: unset
```

Key properties of this manifest:

- **Map by ID** — nodes are keyed by their executor ID, not a list index
- **File references** — each node points to exactly one script file
- **Edges are separate** — they describe the assembly, not the node behavior
- **Self-documenting** — an LLM reads this to understand the full topology before touching anything

## Individual Executor Files

Each node's logic lives in its own file. One executor = one file = one responsibility.

```
executors/
├── __init__.py
├── extract_images.py        ← extract_images_from_pdf
├── extract_text.py          ← extract_text_from_images
├── generate_json.py         ← generate_json_from_text
└── dummy_generate_json.py   ← dummy_generate_json
```

Each file has a predictable structure:

```python
# executors/extract_images.py
"""Convert PDF pages to PNG images."""

from agent_framework import WorkflowContext, executor
from ..types import RepairOrderPDF, ExtractedImages


@executor(id="extract_images_from_pdf")
async def extract_images_from_pdf(msg: RepairOrderPDF, ctx: WorkflowContext[ExtractedImages]) -> None:
    """Convert each page of a repair order PDF into a PNG image."""
    # ... implementation ...
    await ctx.send_message(result)
```

Why individual files matter for LLM editing:

- **Adding a node** = create one new file. The LLM writes a complete, self-contained script.
- **Modifying a node** = open and edit one file. No risk of breaking other nodes.
- **Removing a node** = delete one file. No leftover code elsewhere.
- **Understanding a node** = read one file. Complete context in one place.

## The Assembly Script: `assemble.py`

This is the glue. It reads `workflow.yaml`, imports the executor functions from their individual files, and wires them together using `WorkflowBuilder`.

```python
# assemble.py
"""Assemble the workflow graph from workflow.yaml."""

import importlib
import os

import yaml
from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder


def load_workflow(yaml_path: str = None):
    """Read workflow.yaml and build the runtime graph."""
    if yaml_path is None:
        yaml_path = os.path.join(os.path.dirname(__file__), "workflow.yaml")

    with open(yaml_path) as f:
        spec = yaml.safe_load(f)

    # Import executor functions from their individual files
    executors = {}
    for node_id, node_spec in spec["nodes"].items():
        module_path = node_spec["file"].replace("/", ".").removesuffix(".py")
        mod = importlib.import_module(f".{module_path}", package=__package__)
        # The executor function has the same name as the node ID
        executors[node_id] = getattr(mod, node_id)

    # Build workflow
    start_id = spec["start"]
    builder = WorkflowBuilder(
        start_executor=executors[start_id],
        checkpoint_storage=InMemoryCheckpointStorage(),
    )

    # Wire edges
    for edge in spec["edges"]:
        condition = _resolve_condition(edge.get("condition"))
        builder.add_edge(executors[edge["from"]], executors[edge["to"]], condition=condition)

    return builder.build()


def _resolve_condition(condition_spec):
    """Turn a YAML condition spec into a callable."""
    if condition_spec is None:
        return None

    if condition_spec["type"] == "env_check":
        var = condition_spec["variable"]
        expect_set = condition_spec["expect"] == "set"
        def check(message):
            return bool(os.getenv(var)) == expect_set
        return check

    if condition_spec["type"] == "custom":
        mod_path, func_name = condition_spec["function"].rsplit(".", 1)
        mod = importlib.import_module(f".{mod_path}", package=__package__)
        return getattr(mod, func_name)

    return None
```

The assembly script is the **only place** that knows about `WorkflowBuilder`. Executor files don't import it. The YAML doesn't contain Python. Clean separation.

## Shared Message Types: `types.py`

The dataclass message types that flow between nodes live in one shared file:

```python
# types.py
from dataclasses import dataclass, field


@dataclass
class RepairOrderPDF:
    file_path: str
    order_id: str = ""

@dataclass
class ExtractedImages:
    order_id: str
    images_b64: list[str] = field(default_factory=list)
    page_count: int = 0

@dataclass
class OCRResult:
    order_id: str
    pages_text: list[str] = field(default_factory=list)
    full_text: str = ""

@dataclass
class RepairOrderJSON:
    order_id: str
    data: dict = field(default_factory=dict)
    raw_json: str = ""
```

This is shared because it defines the **contract** between nodes. An LLM adding a new node between two existing ones needs to know what types already exist.

## Complete File Structure

```
repair_orders/
├── workflow.yaml              # The manifest (topology + file references)
├── assemble.py               # Reads YAML, builds WorkflowBuilder graph
├── types.py                  # Shared message dataclasses
├── run.py                    # CLI entry point
├── executors/
│   ├── __init__.py
│   ├── extract_images.py     # Node: extract_images_from_pdf
│   ├── extract_text.py       # Node: extract_text_from_images
│   ├── generate_json.py      # Node: generate_json_from_text
│   └── dummy_generate_json.py# Node: dummy_generate_json
├── conditions/               # Optional: complex condition functions
│   └── routing.py
└── evaluation/               # Eval harness (separate concern)
    └── ...
```

## LLM Operations Mapped to File Edits

| Operation | Files touched | What the LLM does |
|-----------|--------------|-------------------|
| **Add a node** | 1. Create `executors/new_node.py` 2. Add entry in `workflow.yaml` nodes 3. Add edges in `workflow.yaml` edges | Create file, edit YAML |
| **Remove a node** | 1. Delete `executors/old_node.py` 2. Remove from `workflow.yaml` nodes 3. Remove edges referencing it | Delete file, edit YAML |
| **Modify node logic** | 1. Edit `executors/the_node.py` | Edit one file only |
| **Change routing** | 1. Edit `workflow.yaml` edges section | Edit YAML only |
| **Add a condition** | 1. Edit `workflow.yaml` edge condition | Edit YAML only (for env_check) |
| **Add complex condition** | 1. Create `conditions/my_check.py` 2. Reference in YAML edge | Create file, edit YAML |
| **Add new message type** | 1. Add dataclass to `types.py` | Edit one file |

## Key Principle: The YAML Is the Table of Contents

An LLM's first action when asked to modify the workflow should be: **read `workflow.yaml`**. From there it knows:

- Every node that exists and what it does (descriptions)
- Where each node's code lives (file references)
- How nodes connect (edges)
- What conditions control routing

It never needs to grep through code to understand structure. The YAML gives it a complete map, and the file references tell it exactly where to go.

## What the Assembly Script Gives Us

The `assemble.py` script is mechanical. It doesn't contain business logic. This means:

- If the YAML is valid and all referenced files exist, assembly succeeds
- An LLM doesn't need to understand assembly to modify the workflow
- Assembly can validate the YAML (check for missing files, dangling edges, type mismatches)
- The assembly pattern is the same for any workflow — it's reusable

## Edge Cases to Think Through

**What about shared utilities?** (e.g., `get_openai_client_from_project`)
- These stay in `utils.py`. Executor files import from utils. Not represented in YAML.

**What about the `@executor(id=...)` decorator?**
- The ID in the decorator must match the key in `workflow.yaml`. The assembly script uses the YAML key to find the function.

**What if a node needs configuration?** (e.g., model name, temperature)
- Add a `config:` section to the node in YAML. The assembly script passes it to the executor or sets env vars.

**What about fan-in, switch-case, and other edge types?**
- The edges section in YAML can be extended with a `type` field: `direct`, `conditional`, `switch_case`, `fan_in`, `multi_select`.

## Comparison With Current Structure

| Aspect | Current (`executors.py` + `workflow.py`) | Proposed (YAML + individual files) |
|--------|------------------------------------------|-------------------------------------|
| Find a node | Search through 200-line `executors.py` | Open `executors/node_name.py` |
| Understand topology | Read `build_repair_order_workflow()` Python | Read `workflow.yaml` |
| Add a node | Edit `executors.py` (append) + edit `workflow.py` (imports + edges) | Create file + edit YAML |
| Risk of breaking other nodes | High (shared file) | Low (isolated files) |
| LLM context needed | Full `executors.py` + full `workflow.py` | YAML + one executor file |

## Open Questions

1. **Should the YAML also store the message types?** Or is `types.py` sufficient as a reference?
2. **Should edges live on the node (node-centric) or in a separate section?** Separate section makes it easier to see all routing at once. Node-centric makes it easier to reason about one node's connections.
3. **How does this interact with the eval harness?** The eval doesn't care about workflow structure — it just needs the final output. No coupling.
4. **Should `assemble.py` validate before building?** (check files exist, types match, no orphan nodes) — probably yes, cheap safety net.
