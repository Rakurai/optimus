"""Repair Order Workflow - Graph Builder & Runner.

Builds the workflow graph from workflow.yaml via assemble.py.

Graph topology (defined in workflow.yaml):
    extract_images_from_pdf → extract_text_from_images →
        (if AZURE_OPENAI_ENDPOINT set)     → generate_json_from_text
        (if AZURE_OPENAI_ENDPOINT not set) → dummy_generate_json_from_text
"""

import asyncio
import os
import sys
from typing import Any

from dotenv import load_dotenv

from .assemble import load_workflow
from .executors import RepairOrderPDF

load_dotenv()


# ---------------------------------------------------------------------------
# Build the workflow graph
# ---------------------------------------------------------------------------


def build_repair_order_workflow():
    """Construct the repair order processing graph from workflow.yaml."""
    return load_workflow()


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


async def process_repair_order(pdf_path: str, order_id: str = "") -> Any:
    """Process a single repair order PDF through the workflow."""
    workflow = build_repair_order_workflow()

    order_id = order_id or os.path.splitext(os.path.basename(pdf_path))[0]
    input_msg = RepairOrderPDF(file_path=pdf_path, order_id=order_id)

    print(f"{'=' * 60}")
    print(f"Processing: {pdf_path}")
    print(f"Order ID:   {order_id}")
    print(f"{'=' * 60}")

    result = None
    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type"):
            if event.type == "executor_invoked":
                print(f"  → Executor: {event.executor_id}")
            elif event.type == "output":
                result = event.data

    return result


async def main():
    """Entry point — accepts PDF path(s) as CLI arguments or uses default."""
    # Default to the sample repair order PDF
    default_pdf = os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "repair-orders", "201414.pdf")

    if len(sys.argv) < 2:
        print(f"No PDF path provided — using default: {default_pdf}")
        pdf_paths = [default_pdf]
    else:
        pdf_paths = sys.argv[1:]

    for pdf_path in pdf_paths:
        if not os.path.exists(pdf_path):
            print(f"ERROR: File not found: {pdf_path}")
            continue

        result = await process_repair_order(pdf_path)

        if result:
            print(f"\n{'─' * 60}")
            print("EXTRACTED JSON:")
            print(f"{'─' * 60}")
            try:
                parsed = json.loads(result) if isinstance(result, str) else result
                print(json.dumps(parsed, indent=2))
            except (json.JSONDecodeError, TypeError):
                print(result)
        else:
            print("\nNo output received from workflow.")

        print()


if __name__ == "__main__":
    asyncio.run(main())
