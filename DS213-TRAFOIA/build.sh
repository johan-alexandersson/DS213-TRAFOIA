#!/usr/bin/env bash
# Build the DS213 factory oscilloscope app from OEM source on Linux.
#
# This is the recommended firmware line (see docs/DESIGN.md): the real factory
# scope, built from source, to be extended with a host/LLM control hook.
#
# Two Windows->Linux ports are needed and handled here:
#   1. Makefile include paths use backslashes      -> fixed in the committed Makefile.
#   2. #include uses different header case than the -> case-fix symlinks, created
#      on-disk filenames (case-insensitive on Win)    idempotently below (not committed).
#
# Usage:  ./build.sh          # build -> build/DS213_GCC.{elf,hex,bin}
#         ./build.sh clean    # remove build/ and generated case-fix symlinks
set -euo pipefail
cd "$(dirname "$0")"

if [ "${1:-}" = "clean" ]; then
  make clean >/dev/null 2>&1 || true
  # Remove only symlinks we may have created under the include trees.
  find Program Libraries -type l -delete 2>/dev/null || true
  echo "cleaned."
  exit 0
fi

command -v arm-none-eabi-gcc >/dev/null || { echo "error: arm-none-eabi-gcc not on PATH"; exit 1; }

# --- Create case-fix symlinks so every #include "X.h" resolves on a case-sensitive FS.
# Scans all sources, and for any included header whose exact-case file is missing but a
# case-insensitive match exists, drops a symlink next to the match. Self-maintaining as
# new includes are added (e.g. when we add the control-hook source).
inc_names=$(grep -rho '#include[[:space:]]*"[^"]*"' --include=*.c --include=*.h Program Libraries \
  | sed 's/.*"\(.*\)"/\1/' | sort -u)
made=0
for n in $inc_names; do
  base=$(basename "$n")
  find Program Libraries -type f -name "$base" | grep -q . && continue   # exact case exists
  match=$(find Program Libraries -type f -iname "$base" | head -1)
  [ -z "$match" ] && continue                                            # std/lib header, ignore
  [ -e "$(dirname "$match")/$base" ] && continue   # case-insensitive disk (macOS): ln -sf would replace the header itself
  ln -sf "$(basename "$match")" "$(dirname "$match")/$base" && made=$((made+1))
done
[ "$made" -gt 0 ] && echo "case-fix symlinks created: $made"

make
echo
echo "artifacts:"
ls -la build/DS213_GCC.elf build/DS213_GCC.hex build/DS213_GCC.bin
