# DS213 SWD recovery via J-Link.
# Writes the FPGA bitstream (0x08070000) + factory app DIRECTLY to flash, bypassing the
# DFU disk (which reports success but never latches the FPGA on this unit).
#
#   .\swd_flash.ps1 -Probe    # verify wiring only: connect, halt, read CPU/flash word
#   .\swd_flash.ps1           # full flash: FPGA bitstream + DS213 v1.27 app, reset & run
#
# Wiring (case open, internal pads): J-Link VTref->3V3, SWDIO->SWD pad (PA13),
# SWCLK->SWC pad (PA14), GND->GND. Power the DS213 from its own USB/battery.
# Do NOT have the scope plugged into the PC USB data lines while attaching.
param([switch]$Probe)

$jlink = "C:\SEGGER\JLink_V946\JLink.exe"
$here  = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = if ($Probe) { "swd_probe.jlink" } else { "swd_flash_factory.jlink" }
$path = Join-Path $here $script

if (-not (Test-Path $jlink)) { Write-Error "J-Link not found at $jlink"; exit 1 }
if (-not (Test-Path $path))  { Write-Error "Script not found: $path"; exit 1 }

Write-Host "Running $script via J-Link..." -ForegroundColor Cyan
& $jlink -CommandFile $path -ExitOnError 1
Write-Host "`nExit code: $LASTEXITCODE"
