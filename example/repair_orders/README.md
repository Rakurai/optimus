# Repair Order Workflow

A graph workflow that extracts structured JSON from scanned repair order PDFs using OCR and an LLM.

## Workflow Graph

```mermaid
graph LR
    A[extract_images_from_pdf] --> B[extract_text_from_images]
    B -->|AZURE_OPENAI_ENDPOINT set| C[generate_json_from_text]
    B -->|No endpoint configured| D[dummy_generate_json_from_text]
```

### Pipeline

1. **extract_images_from_pdf** — Renders each PDF page as a 300 DPI PNG using PyMuPDF.
2. **extract_text_from_images** — Runs Tesseract OCR on each page image to produce raw text.
3. **generate_json_from_text** — Sends OCR text + schema to GPT-5.1-mini to extract structured fields.
4. **dummy_generate_json_from_text** — Fallback that returns a placeholder when no Azure endpoint is configured.

## Prerequisites

### System Dependencies

```bash
# macOS
brew install tesseract

# Ubuntu/Debian
sudo apt-get install tesseract-ocr
```

### Python Dependencies

From the repo root:

```bash
# Option A: uv (recommended)
uv sync

# Option B: pip
pip install -e .
```

Key packages:

| Package | Purpose |
|---------|---------|
| `agent-framework` | Workflow graph runtime (WorkflowBuilder, executor, edges) |
| `pymupdf` | PDF → image rendering |
| `pytesseract` | Python wrapper for Tesseract OCR |
| `pillow` | Image handling |
| `openai` | Azure OpenAI client (for JSON extraction) |
| `python-dotenv` | Load `.env` variables |

## Configuration

Copy the env template and fill in your values (only needed for the real JSON extraction executor):

```bash
cp .env.template .env
```

Required environment variables for the LLM executor:

| Variable | Description | Default |
|----------|-------------|---------|
| `AZURE_AI_PROJECT_ENDPOINT` | Azure AI Foundry project endpoint (primary) | _(required)_ |
| `AZURE_OPENAI_DEPLOYMENT_NAME` | Deployment name for chat & extraction | `gpt-4o` |

The workflow uses `AIProjectClient` to authenticate via `DefaultAzureCredential` (Azure CLI login or managed identity). The project client returns a pre-configured OpenAI client — no separate endpoint or API version needed.

```bash
# Login to Azure first
az login
```

**Alternative (direct endpoint):** If you prefer to use the Azure OpenAI endpoint directly instead of the AI Project client, set these additional variables:

| Variable | Description | Default |
|----------|-------------|---------|
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI resource URL | _(none — triggers dummy executor)_ |
| `AZURE_OPENAI_API_VERSION` | API version | `2024-12-01-preview` |

If neither `AZURE_AI_PROJECT_ENDPOINT` nor `AZURE_OPENAI_ENDPOINT` is set, the workflow automatically routes to the dummy executor so you can still test PDF→OCR without Azure credentials.

## Running

```bash
cd src/graph_workflows/repair_orders

# Use the default sample PDF (data/repair-orders/201414.pdf)
python workflow.py

# Or specify one or more PDFs
python workflow.py ../../../data/repair-orders/201414.pdf
python workflow.py ../../../data/repair-orders/344098.pdf ../../../data/repair-orders/629903.pdf
```

### Expected Output

```
No PDF path provided — using default: .../data/repair-orders/201414.pdf
============================================================
Processing: .../data/repair-orders/201414.pdf
Order ID:   201414
============================================================
  → Executor: extract_images_from_pdf
[extract_images] 201414: extracted 6 page(s)
  → Executor: extract_text_from_images
[ocr] 201414 page 1: 2847 chars extracted
[ocr] 201414 page 2: 1203 chars extracted
...
  → Executor: generate_json_from_text (or dummy_generate_json)
[generate_json] 201414: extracted 4 top-level fields

────────────────────────────────────────────────────────────
EXTRACTED JSON:
────────────────────────────────────────────────────────────
{ ... }
```

## File Structure

```
repair_orders/
├── README.md          # This file
├── executors.py       # @executor-decorated functions + message dataclasses
└── workflow.py        # Graph builder (WorkflowBuilder + edges) and CLI runner
```

## Schema

The extraction schema is defined in [`data/repair-orders/extraction_schema.json`](../../../data/repair-orders/extraction_schema.json). It describes the full structure of a parsed repair order including header (customer, vehicle, advisor), content (jobs, labor, parts), and footer (totals).
