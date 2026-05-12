"""Invoice extractor plugin — reads invoice text and extracts structured fields."""

import json
import sys


def main() -> None:
    data = json.load(sys.stdin)
    text = data.get("text", "")

    result = {
        "vendor": "",
        "amount": "",
        "date": "",
        "invoice_number": "",
    }

    for line in text.splitlines():
        lower = line.lower().strip()
        if lower.startswith("vendor:"):
            result["vendor"] = line.split(":", 1)[1].strip()
        elif lower.startswith("amount:"):
            result["amount"] = line.split(":", 1)[1].strip()
        elif lower.startswith("date:"):
            result["date"] = line.split(":", 1)[1].strip()
        elif lower.startswith("invoice"):
            result["invoice_number"] = line.split(":", 1)[1].strip()

    print(json.dumps(result))


if __name__ == "__main__":
    main()
