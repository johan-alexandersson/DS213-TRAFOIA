#!/usr/bin/env python3
"""Lightweight invariants for generate_public_gui_screenshot.

Run from the repository root:

  python tools/screenshots/test_generate_public_gui_screenshot.py

These tests are deliberately stdlib-only and avoid launching Playwright.
"""

from __future__ import annotations

import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_public_gui_screenshot as gen  # type: ignore


PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    PASS += int(bool(ok))
    FAIL += int(not ok)


def test_loopback_host_guard() -> None:
    check("127.0.0.1 is loopback", gen._is_loopback_host("127.0.0.1"))
    check("::1 rejected (GUI server is IPv4-only)", not gen._is_loopback_host("::1"))
    check("0.0.0.0 rejected as loopback", not gen._is_loopback_host("0.0.0.0"))
    check("example.com rejected as loopback", not gen._is_loopback_host("example.com"))


def test_port_probe_detects_bound_port() -> None:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    try:
        port = s.getsockname()[1]
        ok_free, detail = gen._probe_port_free("127.0.0.1", port)
        check(
            "probe sees port in use",
            not ok_free,
            f"ok_free={ok_free}, detail={detail!r}",
        )
    finally:
        s.close()


def test_playwright_snippet_waits_for_dom_and_canvas() -> None:
    out = HERE / "dummy.png"
    snippet = gen._build_playwright_snippet("http://127.0.0.1:9999/", out, 1234)
    check("snippet avoids networkidle", "networkidle" not in snippet)
    check("snippet waits for domcontentloaded", 'wait_until="domcontentloaded"' in snippet)
    check(
        "snippet hooks pageerror",
        "page.on(\"pageerror\"" in snippet or "page.on('pageerror'" in snippet,
    )
    check("snippet watches synthetic status", "#status" in snippet and "synthetic" in snippet)
    check("snippet inspects LASTTRACKS", "LASTTRACKS" in snippet)
    check("snippet touches canvas id=scope", "#scope" in snippet)


def main() -> None:  # pragma: no cover
    test_loopback_host_guard()
    test_port_probe_detects_bound_port()
    test_playwright_snippet_waits_for_dom_and_canvas()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":  # pragma: no cover
    main()
