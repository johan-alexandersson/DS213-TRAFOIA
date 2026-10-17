#!/usr/bin/env python3
"""Generate a public, device-free DS213 GUI screenshot.

This script:

- Starts the DS213 browser GUI (host/gui.py) in **--synthetic** mode bound to
  127.0.0.1 on a chosen port (default 8213).
- Uses a real headless browser (Playwright) to capture a PNG of the **page
  content only** (no desktop/window chrome).
- Saves the resulting image to docs/screenshots/public-gui.png under the repo
  root by default.

The captured view is **synthetic only** (no hardware attached). Waveforms and
measurements are the SyntheticBackend demo signal and MUST NOT be treated as
real device data.

Typical usage (from the repo root):

  uv run --with playwright --with pillow \
    python tools/screenshots/generate_public_gui_screenshot.py

You must have Playwright and a browser runtime installed in the uv environment
first, for example:

  uv run --with playwright playwright install chromium

This script never talks to a real device and never binds anything other than
127.0.0.1.
"""

from __future__ import annotations

import argparse
import errno
import ipaddress
import socket
import subprocess
import sys
import textwrap
import time
from contextlib import closing
from pathlib import Path
from typing import Optional, Tuple
from urllib.error import URLError
from urllib.request import urlopen


def _repo_root() -> Path:
    # tools/screenshots/ -> tools -> repo root
    return Path(__file__).resolve().parents[2]


def _is_loopback_host(host: str) -> bool:
    """Accept only 127.0.0.1: the GUI server uses IPv4 sockets.

    Reject hostnames, non-loopback addresses and IPv6 rather than promising
    transport support that the GUI server does not implement.
    """
    return host == "127.0.0.1"


def _probe_port_free(host: str, port: int) -> Tuple[bool, Optional[str]]:
    """Best-effort check that (host, port) is not already in use.

    We use a non-listening bind attempt instead of connect() so we never talk
    to an existing service. This is a race but closes the common case where a
    long-lived daemon already occupies the chosen port.
    """

    try:
        # We only ever call this for literal loopback hosts enforced above.
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
        return True, None
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            return False, "address already in use"
        return False, str(e)


def _pick_free_port(host: str) -> int:
    """Ask the OS for an ephemeral free TCP port on `host`.

    The socket is closed immediately; callers should bind/use the port soon
    after to avoid races.
    """

    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def wait_for_http(url: str, timeout: float = 30.0, interval: float = 0.5) -> None:
    """Wait until an HTTP GET on `url` returns 200 or timeout elapses."""
    deadline = time.monotonic() + timeout
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=5) as resp:  # type: ignore[arg-type]
                if getattr(resp, "status", 200) == 200:
                    return
        except Exception as e:  # URLError, ConnectionRefusedError, etc.
            last_err = e
        time.sleep(interval)
    msg = f"Timed out waiting for {url!r} to become ready"
    if last_err is not None:
        msg += f" (last error: {last_err})"
    raise RuntimeError(msg)

def _build_playwright_snippet(url: str, output: Path, wait_ms: int = 4000) -> str:
    """Return the Python source used under ``uv run -c`` for the capture.

    The snippet deliberately:

    - avoids Playwright's "networkidle" wait state (the GUI polls APIs),
    - waits for the DS213 header status to report the synthetic backend,
    - waits for at least one non-empty frame to be drawn (LASTTRACKS),
    - samples the scope canvas pixels to ensure something was rendered, and
    - records any ``pageerror`` events and fails the capture if they fire.
    """

    template = textwrap.dedent(
        """
        from playwright.sync_api import sync_playwright

        url = __URL__
        output = __OUTPUT__
        wait_ms = __WAIT_MS__

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            errors = []
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 720})

                def _on_page_error(exc):
                    errors.append(str(exc))

                page.on("pageerror", _on_page_error)

                # The GUI polls its backend continuously, so network-idle is the
                # *wrong* readiness signal. Wait for DOM content, then for the
                # synthetic backend + a non-empty canvas frame.
                page.goto(url, wait_until="domcontentloaded")

                page.wait_for_function(
                    "() => {"
                    "const status = document.querySelector('#status');"
                    "if (!status) return false;"
                    "const text = (status.textContent || '').toLowerCase();"
                    "if (!text.includes('synthetic')) return false;"
                    "const tracks = (typeof LASTTRACKS !== 'undefined' ? LASTTRACKS : null);"
                    "if (!tracks) return false;"
                    "const names = Object.keys(tracks);"
                    "if (!names.length) return false;"
                    "if (!names.some((n) => (tracks[n] || []).length > 0)) return false;"
                    "const canvas = document.querySelector('#scope');"
                    "if (!canvas) return false;"
                    "const ctx = canvas.getContext('2d');"
                    "if (!ctx) return false;"
                    "try {"
                    "const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;"
                    "let acc = 0;"
                    "for (let i = 0; i < data.length; i += 80) {"
                    "acc |= data[i] | data[i+1] | data[i+2] | data[i+3];"
                    "if (acc) break;"
                    "}"
                    "if (!acc) return false;"
                    "} catch (e) {"
                    "return false;"
                    "}"
                    "return true;"
                    "}",
                    timeout=15000,
                )

                # Give the UI a short extra window for any final polish.
                page.wait_for_timeout(wait_ms)

                if errors:
                    raise RuntimeError("pageerror events during capture: " + " | ".join(errors))

                page.screenshot(path=output, full_page=True)
            finally:
                browser.close()
        """
    )

    return (
        template.replace("__URL__", repr(url))
        .replace("__OUTPUT__", repr(str(output)))
        .replace("__WAIT_MS__", str(int(wait_ms)))
    )


def capture_with_playwright(url: str, output: Path, wait_ms: int = 4000) -> None:
    """Open `url` in a headless browser and capture a page-only PNG via uv.

    This spawns a separate `uv run --with playwright` process so that the
    Playwright dependency and its browser runtime live in an isolated
    environment, independent of the interpreter running this script.
    """
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    snippet = _build_playwright_snippet(url, output, wait_ms=wait_ms)

    try:
        subprocess.run(
            [
                "uv",
                "run",
                "--with",
                "playwright",
                "python",
                "-c",
                snippet,
            ],
            check=True,
            cwd=str(_repo_root()),
        )
    except FileNotFoundError as e:  # uv not installed
        raise SystemExit(
            "uv is not available on PATH. Install uv and the Playwright "
            "runtime in this environment, then rerun this script."
        ) from e
    except subprocess.CalledProcessError as e:
        raise SystemExit(
            "uv/playwright screenshot capture failed; see the error output "
            "above for details."
        ) from e


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Generate a synthetic DS213 browser GUI screenshot using the "
            "built-in --synthetic backend."
        )
    )
    ap.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address for gui.py (default: 127.0.0.1)",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=8213,
        help="Port for gui.py and screenshot URL (default: 8213)",
    )
    ap.add_argument(
        "--output",
        help=(
            "Output PNG path (default: docs/screenshots/public-gui.png under "
            "the repo root)"
        ),
    )
    ap.add_argument(
        "--wait-ms",
        type=int,
        default=4000,
        help="Extra time to let the GUI render before capturing (ms)",
    )

    args = ap.parse_args(argv)

    repo = _repo_root()
    gui_py = repo / "DS213-TRAFOIA" / "host" / "gui.py"
    if not gui_py.is_file():
        ap.error(f"Cannot find gui.py at {gui_py}")

    if not _is_loopback_host(args.host):
        ap.error(
            "--host must be 127.0.0.1 (the GUI server is IPv4-only); "
            f"got {args.host!r}"
        )

    if args.port < 0 or args.port > 65535:
        ap.error("--port must be between 0 and 65535")

    host = args.host
    port = int(args.port)
    if port == 0:
        port = _pick_free_port(host)
    else:
        ok, detail = _probe_port_free(host, port)
        if not ok:
            raise SystemExit(
                f"Refusing to reuse or capture an existing service on {host}:{port} "
                f"({detail or 'port not free'}). Choose a free port or use --port 0."
            )

    output = Path(args.output) if args.output else repo / "docs" / "screenshots" / "public-gui.png"

    url = f"http://{host}:{port}/"

    server_proc: Optional[subprocess.Popen[bytes]] = None
    try:
        # Prefer the system "python3" for gui.py so we match the firmware-host
        # tooling's supported interpreter, even when this script itself is run
        # under a different Python (e.g. `uv run`).
        py_for_gui = sys.executable
        try:
            proc = subprocess.run(
                ["python3", "--version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            py_for_gui = "python3"
        except Exception:
            # Fall back to the current interpreter if python3 is unavailable.
            py_for_gui = sys.executable

        # Start the real GUI in synthetic mode, loopback-only, on a port we have
        # already probed as free.
        server_proc = subprocess.Popen(
            [
                py_for_gui,
                str(gui_py),
                "--synthetic",
                "--host",
                host,
                "--port",
                str(port),
            ],
            cwd=str(gui_py.parent),
            stdout=sys.stderr,
            stderr=sys.stderr,
        )

        wait_for_http(url, timeout=30.0, interval=0.5)
        capture_with_playwright(url, output, wait_ms=args.wait_ms)
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except Exception:
                server_proc.kill()

    rel = output.relative_to(repo) if output.is_absolute() and str(output).startswith(str(repo)) else output
    print(f"Wrote screenshot to {rel}")
    print("NOTE: synthetic backend only; waveforms and measurements are demo data.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
