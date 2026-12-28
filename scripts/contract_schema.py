"""Emit JSON Schema for a caller or plugin contract type from this checkout."""

import argparse
import json
import sys

from pydantic import TypeAdapter

from clo.models import caller, plugin


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface", choices=["caller", "plugin"])
    parser.add_argument("name", help="Type name, for example History or ObservationRequest")
    args = parser.parse_args()
    module = caller if args.interface == "caller" else plugin
    if args.name.startswith("_") or args.name not in vars(module):
        parser.error(f"Unknown {args.interface} type {args.name}")
    json.dump(TypeAdapter(vars(module)[args.name]).json_schema(), sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
