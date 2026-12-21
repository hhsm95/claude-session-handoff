"""Load the Codex hook from the local or installed plugin directory."""

import importlib
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    importlib.import_module("session_handoff.codex_hook").main()
