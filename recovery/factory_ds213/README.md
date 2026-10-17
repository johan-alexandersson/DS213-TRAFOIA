# Optional legacy DS213_ECHO recovery image

The custom firmware for this project is **`release/DS213_scope.hex`**. It remains included.
This optional older third-party image is only for restoring a stock-style DS213_ECHO application.
It is downloaded directly from upstream, not redistributed in this repository. Its GPL text is
preserved in `COPYING.DS213_ECHO`; consult upstream for source and licensing details.

Before running any factory-restore procedure, obtain the legacy image at the unchanged path
`recovery/factory_ds213/DS213_ECHO_v20.11.26.hex`. The downloaded image is ignored by git.
The pinned upstream file has the same content as the former bundled image after CRLF/LF
normalization; the checksum below is for the original upstream bytes, with CRLF preserved.

Upstream project: <https://github.com/xjtuecho/DS213_ECHO>
Pinned revision: `ba161ded979e775b8546830cef6f4c0dcd057ee8`
SHA-256: `c8dfb3b609a72608426e2b532ea505654a6c7fee9aa0f0de3f0b57e7d4a7b630`

From the repository root, on Linux:

```bash
curl --fail --location --output recovery/factory_ds213/DS213_ECHO_v20.11.26.hex \
  https://raw.githubusercontent.com/xjtuecho/DS213_ECHO/ba161ded979e775b8546830cef6f4c0dcd057ee8/Release/DS213_ECHO_v20.11.26.hex
printf '%s\n' 'c8dfb3b609a72608426e2b532ea505654a6c7fee9aa0f0de3f0b57e7d4a7b630  recovery/factory_ds213/DS213_ECHO_v20.11.26.hex' | sha256sum --check
```

On Windows PowerShell, from the repository root:

```powershell
$path = 'recovery/factory_ds213/DS213_ECHO_v20.11.26.hex'
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/xjtuecho/DS213_ECHO/ba161ded979e775b8546830cef6f4c0dcd057ee8/Release/DS213_ECHO_v20.11.26.hex' -OutFile $path
if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne 'c8dfb3b609a72608426e2b532ea505654a6c7fee9aa0f0de3f0b57e7d4a7b630') {
    throw 'Recovery image checksum mismatch; do not flash'
}
```

Downloading does **not** flash anything. Review `FLASH_PROCEDURE.md`, confirm DS213 hardware,
and obtain explicit operator approval before any DFU/SWD write. Do not run a recovery script
until all required payloads are present and their provenance/checksums have been checked.
No exact corresponding-source revision for this legacy binary has been independently established;
linking the upstream repository is not a claim that every redistribution obligation is satisfied.
