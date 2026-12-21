"""Manages the Claude API key in this computer's credential store. The key itself is never printed.

`python -m app.key set`     Type or paste a key. Nothing is shown on screen. Replaces an earlier key.
`python -m app.key move`    Take the key out of .env and store it safely.
`python -m app.key status`  Say where the key comes from.
`python -m app.key remove`  Delete the stored key.
"""
from __future__ import annotations

import getpass
import os
import sys

from .settings import FILE, KEY, SERVICE, forget_key, move_key_from_file, read_file, store_key, stored_key


def main(arguments: list[str]) -> int:
    command = arguments[0] if len(arguments) == 1 else ""
    if command == "set":
        key = getpass.getpass("Claude API key (hidden): ").strip()
        if not key:
            print("Nothing was entered, so nothing changed.")
            return 1
        store_key(key)
        print(f"Stored in this computer's credential store as '{SERVICE}'. The app uses it at every start.")
    elif command == "move":
        if not move_key_from_file():
            print(f"There is no key in {FILE.name}.")
            return 1
        print(f"Moved from {FILE.name} to this computer's credential store as '{SERVICE}'.")
    elif command == "status":
        in_file = KEY in read_file()
        source = "the terminal" if os.getenv(KEY) else FILE.name if in_file else "the credential store" if stored_key() else None
        print(f"The key comes from {source}." if source else "No key is set. The app runs without Claude.")
        if in_file:
            print(f"{FILE.name} holds the key as plain text. Run: python -m app.key move")
    elif command == "remove":
        print("The stored key was deleted." if forget_key() else "There was no stored key.")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as exc:
        sys.exit(str(exc))
