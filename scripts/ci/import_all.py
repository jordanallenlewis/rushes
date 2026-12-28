"""Check the installed package on the oldest Python, including its executable entry point."""

import importlib
import sys
from pathlib import Path

import rushes


def main() -> None:
    root = Path(rushes.__file__).parent
    for path in sorted(root.rglob("*.py")):
        name = ".".join(path.relative_to(root.parent).with_suffix("").parts).removesuffix(".__init__")
        if name != "rushes.__main__":
            importlib.import_module(name)

    # Importing __main__ runs the command and exits.
    sys.argv = ["rushes", "--version"]
    importlib.import_module("rushes.__main__")


if __name__ == "__main__":
    main()
