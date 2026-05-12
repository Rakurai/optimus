"""Repair Order Workflow - Executors.

Pipeline: PDF → Images → OCR Text → Structured JSON
"""

import base64
import io
import json
import os
from dataclasses import dataclass, field

import fitz  # pymupdf
import pytesseract
from agent_framework import WorkflowContext, executor
from PIL import Image

from .utils import get_openai_client_from_project

# ---------------------------------------------------------------------------
# Message Types
# ---------------------------------------------------------------------------


@dataclass
class RepairOrderPDF:
    """Input message: path to a repair order PDF."""

    file_path: str
    order_id: str = ""


@dataclass
class ExtractedImages:
    """Images extracted from a PDF as base64-encoded PNGs."""

    order_id: str
    images_b64: list[str] = field(default_factory=list)
    page_count: int = 0


@dataclass
class OCRResult:
    """Raw text extracted from images via OCR."""

    order_id: str
    pages_text: list[str] = field(default_factory=list)
    full_text: str = ""


@dataclass
class RepairOrderJSON:
    """Structured JSON output parsed from OCR text."""

    order_id: str
    data: dict = field(default_factory=dict)
    raw_json: str = ""


# ---------------------------------------------------------------------------
# Executor 1: Extract Images from PDF
# ---------------------------------------------------------------------------


@executor(id="extract_images_from_pdf")
async def extract_images_from_pdf(msg: RepairOrderPDF, ctx: WorkflowContext[ExtractedImages]) -> None:
    """Convert each page of a repair order PDF into a PNG image.

    Uses PyMuPDF (fitz) to render pages at 300 DPI for OCR quality.
    """
    order_id = msg.order_id or os.path.splitext(os.path.basename(msg.file_path))[0]
    images_b64 = []

    doc = fitz.open(msg.file_path)
    for page_num in range(len(doc)):
        page = doc[page_num]
        # Render at 300 DPI (default is 72, so scale factor = 300/72 ≈ 4.17)
        pix = page.get_pixmap(dpi=300)
        img_bytes = pix.tobytes("png")
        images_b64.append(base64.b64encode(img_bytes).decode("utf-8"))

    doc.close()

    result = ExtractedImages(
        order_id=order_id,
        images_b64=images_b64,
        page_count=len(images_b64),
    )
    print(f"[extract_images] {order_id}: extracted {result.page_count} page(s)")
    await ctx.send_message(result)


# ---------------------------------------------------------------------------
# Executor 2: OCR - Extract Text from Images
# ---------------------------------------------------------------------------


@executor(id="extract_text_from_images")
async def extract_text_from_images(msg: ExtractedImages, ctx: WorkflowContext[OCRResult]) -> None:
    """Extract text from page images using Tesseract OCR.

    Decodes each base64 page image and runs pytesseract for text extraction.
    """
    pages_text = []
    for i, img_b64 in enumerate(msg.images_b64):
        img_bytes = base64.b64decode(img_b64)
        image = Image.open(io.BytesIO(img_bytes))
        page_text = pytesseract.image_to_string(image)
        pages_text.append(page_text)
        print(f"[ocr] {msg.order_id} page {i + 1}: {len(page_text)} chars extracted")

    full_text = "\n\n---PAGE BREAK---\n\n".join(pages_text)

    await ctx.send_message(
        OCRResult(
            order_id=msg.order_id,
            pages_text=pages_text,
            full_text=full_text,
        )
    )


# ---------------------------------------------------------------------------
# Executor 3: Generate Structured JSON from OCR Text
# ---------------------------------------------------------------------------

# Load the extraction schema from the data directory
_SCHEMA_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "data", "repair-orders", "extraction_schema.json"
)
with open(_SCHEMA_PATH) as _f:
    REPAIR_ORDER_SCHEMA = json.load(_f)

_PROMPT_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "repair-orders", "system_prompt.txt")


def _load_system_prompt() -> str:
    with open(_PROMPT_PATH) as f:
        return f.read().strip()


@executor(id="dummy_generate_json")
async def dummy_generate_json_from_text(msg: OCRResult, ctx: WorkflowContext[RepairOrderJSON, str]) -> None:
    """Fallback executor when no Azure OpenAI endpoint is configured.

    Returns a placeholder result with the raw OCR text preserved.
    """
    print(f"[generate_json] {msg.order_id}: dummy executor (no AZURE_OPENAI_ENDPOINT set)")
    data = {
        "doc_id": msg.order_id,
        "sections": [],
        "_note": "Dummy output — set AZURE_OPENAI_ENDPOINT to enable real extraction",
        "_ocr_text_length": len(msg.full_text),
    }
    await ctx.yield_output(json.dumps(data, indent=2))


@executor(id="generate_json_from_text")
async def generate_json_from_text(msg: OCRResult, ctx: WorkflowContext[RepairOrderJSON, str]) -> None:
    """Use an AI model to parse OCR text into a structured JSON object.

    Sends the extracted text along with the target schema to GPT-5.1-mini and
    requests a JSON-only response.
    """
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4o")
    client = get_openai_client_from_project()

    schema_str = json.dumps(REPAIR_ORDER_SCHEMA, indent=2)

    response = client.chat.completions.create(
        model=deployment,
        messages=[
            {
                "role": "system",
                "content": _load_system_prompt(),
            },
            {
                "role": "user",
                "content": (
                    f"## Target Schema\n```json\n{schema_str}\n```\n\n"
                    f"## OCR Text\n```\n{msg.full_text}\n```\n\n"
                    "Extract the repair order data and return as JSON."
                ),
            },
        ],
        max_completion_tokens=4096,
        temperature=0.0,
    )

    raw_json = response.choices[0].message.content or "{}"
    # Strip markdown fences if the model adds them despite instructions
    raw_json = raw_json.strip()
    if raw_json.startswith("```"):
        raw_json = raw_json.split("\n", 1)[1]
    if raw_json.endswith("```"):
        raw_json = raw_json.rsplit("```", 1)[0]
    raw_json = raw_json.strip()

    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        data = {"error": "Failed to parse JSON", "raw": raw_json}

    print(f"[generate_json] {msg.order_id}: extracted {len(data)} top-level fields")

    await ctx.yield_output(json.dumps(data, indent=2))
