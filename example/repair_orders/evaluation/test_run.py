"""Test run — run the workflow on 2 PDFs and evaluate locally."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from src.graph_workflows.repair_orders.workflow import process_repair_order
from src.graph_workflows.repair_orders.evaluation.flatten import prepare_row
from src.graph_workflows.repair_orders.evaluation import evaluate

DATA_DIR = Path(__file__).resolve().parents[4] / "data" / "repair-orders"
PDFS = [DATA_DIR / "201414.pdf", DATA_DIR / "344098.pdf"]


async def main():
    rows = []
    for pdf in PDFS:
        gt_path = pdf.with_suffix(".json")
        with open(gt_path) as f:
            gt_dict = json.load(f)

        print(f"Running workflow on {pdf.stem}...")
        result = await process_repair_order(str(pdf), pdf.stem)

        if result is None:
            print(f"  SKIP: workflow returned None")
            continue

        if isinstance(result, str):
            predicted = json.loads(result)
        else:
            predicted = result

        rows.append(prepare_row(predicted, gt_dict))

    print(f"\nBuilt {len(rows)} eval rows")

    # Run eval via the unified evaluate() entry point
    report = evaluate(
        rows=rows,
        metrics=["precision", "recall"],
        percentile=25,
        percentile_mode="bottom",
    )

    print("\n--- Evaluation Report (lowest 25% fields) ---")
    print(json.dumps(report, indent=2))

    report_path = Path(__file__).parent / "latest_report.json"
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nReport saved to {report_path}")


if __name__ == "__main__":
    asyncio.run(main())
