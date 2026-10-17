#!/usr/bin/env python3
"""Developer checks for this repo.

Runs the layout check (working tree) and the device-free host tests. This script does not
flash hardware or run the live self-test.

Usage:
    python3 tools/checks/dev_checks.py
"""
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(REPO_ROOT, os.pardir, os.pardir))


def run(cmd: list[str], **kwargs) -> int:
    print("+", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=REPO_ROOT, **kwargs)
    return proc.returncode


def main() -> int:
    # 1. Layout check on the working tree
    rc = run([sys.executable, ".githooks/layout_check.py"])
    if rc != 0:
        return rc

    # 2. Device-free host tests only (no flashing, no live hardware required)
    rc = run([sys.executable, "DS213-TRAFOIA/host/test_wire.py"])
    if rc != 0:
        return rc
    rc = run([sys.executable, "tools/screenshots/test_generate_public_gui_screenshot.py"])
    if rc != 0:
        return rc
    return run([sys.executable, "tools/checks/test_factory_payloads.py"])


if __name__ == "__main__":
    raise SystemExit(main())
