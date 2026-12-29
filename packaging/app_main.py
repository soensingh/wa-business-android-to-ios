"""Entry point of the packaged desktop app: opens the guided move in a window."""
import sys

from wamigrate.cli import main

if __name__ == "__main__":
    args = sys.argv[1:]
    # Finder passes nothing (or a -psn_ argument on old macOS); default to the app window.
    if not args or args[0].startswith("-psn"):
        args = ["app"]
    sys.exit(main(args))
