"""Print the newest bench sign-in code for the address read from stdin."""

import json
import re
import sys


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: read-code.py MAILBOX_FILE", file=sys.stderr)
        return 2
    email = sys.stdin.readline().strip().lower()
    code = None
    try:
        with open(sys.argv[1], encoding="utf-8") as mailbox:
            for line in mailbox:
                mail = json.loads(line)
                if mail["to"].lower() == email:
                    match = re.fullmatch(r"Your .+ sign-in code: ([0-9]{6})", mail["subject"])
                    if match:
                        code = match[1]
    except (OSError, ValueError, KeyError, TypeError):
        print("Could not read the bench mailbox.", file=sys.stderr)
        return 1
    if code is None:
        print("No sign-in code for that address.", file=sys.stderr)
        return 1
    print(code)
    return 0


if __name__ == "__main__":
    sys.exit(main())
