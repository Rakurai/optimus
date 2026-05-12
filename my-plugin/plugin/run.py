"""Example plugin entrypoint."""

import json
import sys


def main() -> None:
    data = json.load(sys.stdin)
    # TODO: implement plugin logic
    print(json.dumps(data))  # noqa: T201


if __name__ == "__main__":
    main()
