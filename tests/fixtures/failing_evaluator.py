"""Evaluator that exits with non-zero code."""

import sys


def main() -> None:
    print("Something went wrong", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
