"""Run the whole regression suite:  python tests/run_all.py

No pytest, no network, no real Telegram chat and no real database — every test
builds a temporary SQLite file and a fake Telegram client.
"""
import importlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = ["test_flow", "test_tick", "test_calendar"]


def main() -> int:
    failed = []
    for name in MODULES:
        # a separate process per module: each keeps its own RESULTS list and
        # its own freshly imported copy of the bot package
        rc = subprocess.call([sys.executable, os.path.join(HERE, name + ".py")])
        if rc != 0:
            failed.append(name)
    print()
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print("all suites passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
