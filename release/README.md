# DS213 release artifacts

Ready-to-use bits for someone who just wants to flash and run. Full instructions:
[`../docs/INSTALL.md`](../docs/INSTALL.md).

| File | What it is |
|---|---|
| `DS213_scope.hex` | The firmware image. DFU-flash it (see below). |
| `SHA256SUMS.txt` | Checksum for the hex — `sha256sum -c SHA256SUMS.txt`. |
| `run-gui.sh` | Launch the browser GUI in one command. |
| `mcp.json` | Drop-in MCP server config (edit the two absolute paths). |

## Flash (≈2 min)

```bash
# Enter DFU: power OFF, hold Pause, power ON  -> mounts as a small "DFU Disk", e.g. /dev/sdb
../recovery/dfuload/dfuload /dev/sdb cp DS213_scope.hex
# Power-cycle (no buttons) -> the scope boots the new firmware.
```
Remove any J-Link/ST-Link leads before using USB (`error -71` otherwise). A bad app flash is always
recoverable over DFU.

## Run the GUI

```bash
./run-gui.sh            # -> http://127.0.0.1:8213   (PORT=9000 ./run-gui.sh to change port)
```

## MCP (LLM control)

```bash
cd ..  &&  python3 -m venv .venv  &&  .venv/bin/pip install "mcp[cli]" pillow
```
Edit the absolute paths in `mcp.json`, then register it with your MCP client (21 `scope_*` tools).

## Verify

```bash
python3 ../DS213-TRAFOIA/host/ds213ctl.py ping     # -> PONG
python3 ../DS213-TRAFOIA/host/selftest.py          # ~75 live checks
```
