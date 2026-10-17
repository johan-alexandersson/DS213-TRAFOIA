# Credits & acknowledgements

**DS213-TRAFOIA would not exist without the work of others.** It builds directly on the open DS213
firmware effort, the Miniware OEM source and hardware, and community flashing tools. Please support and
star the upstream projects.

## The firmware stands on

- **Miniware / e-Design Co. — the DS213 hardware and OEM firmware.**
  The standalone scope app here is built from Miniware's DS213 application source; the hardware, the
  FPGA bitstream and the stock images are theirs. Official site: <https://www.minidso.com>. The V1.22
  DS213 application source was published by Miniware on the official forum
  (<https://forum.minidso.com/forum.php?mod=viewthread&tid=3357>). We have not located an explicit
  OSI licence grant for the OEM application in the inspected archive or official download post;
  official source availability is established, but this repo does not relicense that material.

- **DS213_ECHO 	— `xjtuecho`.** <https://github.com/xjtuecho/DS213_ECHO>
  The open DS213 firmware project (an enhanced build on the Miniware v1.27 base, under the GPLv3 licence).
  It is the reference and the optional stock-restore image used by the recovery tooling (`recovery/factory_ds213/`),
  and a guidepost for building the OEM app from source. This project would have been far harder without it.
  The upstream GPL text is preserved in `recovery/factory_ds213/COPYING.DS213_ECHO`.
  Source: <https://github.com/xjtuecho/DS213_ECHO>. The legacy recovery binary is no longer bundled;
  `recovery/factory_ds213/README.md` documents a pinned direct-upstream download and checksum.
  An exact corresponding-source revision for that older binary has not yet been verified.
  Linking upstream is not a claim that every binary-redistribution obligation is satisfied.

- **STMicroelectronics — STM32F10x Standard Peripheral Library + CMSIS.**
  Under each firmware tree's `Libraries/`. © STMicroelectronics, under the ST liberty software license.

## Flashing & tooling stands on

- **`dfuload` — the LA104 / DS203 raw-DFU mass-storage writer (`gabonator`).**
  <https://github.com/gabonator/LA104>
  The `recovery/dfuload/` tool (and its `fat12tool`) come from this LA104/DS203 toolchain. It is what
  lets you flash the DS213 over plain USB mass-storage with no special programmer — the backbone of the
  build → flash loop here. The upstream project is MIT-licensed; `recovery/dfuload/LICENSE.LA104` carries
  the exact licence text and copyright.

- **`fat12` — `qihaiyan`.** <https://github.com/qihaiyan/fat12>
  The FAT12 library `dfuload` is based on (per its own `recovery/dfuload/readme.txt`).

## What this repo adds on top

The contributions original to this project are the host control channel and tooling
(`DS213-TRAFOIA/Program/APP/Control.c`, `Decode.c`, and everything under `DS213-TRAFOIA/host/`): the
reserved-sector USB control protocol, the browser GUI, the CLI/`Scope` class, the MCP server, the
auto-set / decode / calibration / screenshot features, and the docs. These are MIT-licensed — see
[`../LICENSE`](../LICENSE).

This is an independent enthusiast project and is **not affiliated with or endorsed by Miniware or any of
the projects above.** All trademarks and copyrights belong to their respective owners.
