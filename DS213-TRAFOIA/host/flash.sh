#!/usr/bin/env bash
# Build + flash scope.
#   flash.sh swd     build, then flash via J-Link SWD (button-free IF SWD-alive).
#   flash.sh probe   just test the J-Link SWD connection (no flash).
#   flash.sh dfu     build, then print the DFU (dfuload) command.
#
# DS213 SWD shares the USB D+/D- lines: SWD needs SWD-alive mode (hold the 2
# centre buttons at power-on); USB control needs the J-Link leads OFF. So 'swd'
# and live USB control cannot run at the same instant.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"          # scope dir
DEV="STM32F103VC"
cd "$ROOT"

case "${1:-swd}" in
  probe)
    command -v JLinkExe >/dev/null || { echo "JLinkExe not found"; exit 1; }
    printf 'qc\n' | JLinkExe -device "$DEV" -if SWD -speed 4000 -autoconnect 1
    ;;
  swd)
    ./build.sh >/dev/null
    command -v JLinkExe >/dev/null || { echo "JLinkExe not found"; exit 1; }
    JLinkExe -device "$DEV" -if SWD -speed 4000 -autoconnect 1 -CommanderScript host/flash_swd.jlink
    ;;
  dfu)
    ./build.sh >/dev/null
    echo "Enter DFU (power off, hold Pause, power on), then run:"
    echo "  $ROOT/../../recovery/dfuload/dfuload /dev/sdb cp $ROOT/build/DS213_GCC.hex"
    echo "(no sudo needed once the udev rule is installed)"
    ;;
  *) echo "usage: flash.sh {swd|probe|dfu}"; exit 2 ;;
esac
