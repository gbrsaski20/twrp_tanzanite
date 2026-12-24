#!/usr/bin/env python3
"""Patch bq25960_charger.ko so bq25960_suspend_noirq never aborts suspend.

Problem (Aetherium 5.10.260 + OrangeFox vendor_boot on tanzanite):
  bq25960_suspend_noirq() calls the TI charger suspend path and, when the
  charger reports an interrupt pending, returns -EBUSY ("Aborting suspend,
  an interrupt was detected while suspending"). The kernel then increments
  suspend_stats.fail and deep sleep never happens.

Fix:
  In bq25960_suspend_noirq(), the branch that bails out on a pending IRQ is
  a single `cbz w8, <ret0>` at file offset 0x3bdc:
      0x34000128  cbz w8, +0x24   (jump to the "return 0" epilogue)
  Replace it with an unconditional branch to the same epilogue:
      0x14000009  b   +0x24
  Result: the function always falls through to `return 0`, so the driver
  stays bound (fast-charge path intact) but no longer blocks system suspend.

The module is unsigned; size and vermagic are unchanged, so the kernel
loads it as-is. Original file MD5: 24602221b0b5bb275443b85861ec0c49
Patched  file MD5: a5a8bb10468876f99515b3d31656d692

Usage:
  python tools/patch_bq25960.py <bq25960_charger.ko> [-o bq25960_patched.ko]
"""
import argparse
import hashlib
import sys
from pathlib import Path

OFFSET = 0x3BDC
ORIG_WORD = 0x34000128  # cbz w8, +0x24
PATCH_WORD = 0x14000009  # b   +0x24
ORIG_MD5 = "24602221b0b5bb275443b85861ec0c49"
PATCHED_MD5 = "a5a8bb10468876f99515b3d31656d692"


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ko", help="path to original bq25960_charger.ko")
    ap.add_argument("-o", "--output", help="output path (default: <ko>.patched)")
    args = ap.parse_args()

    src = Path(args.ko)
    data = bytearray(src.read_bytes())

    if md5(data) == PATCHED_MD5:
        print(f"already patched: {src} (md5 {PATCHED_MD5})")
        return 0
    if md5(data) != ORIG_MD5:
        print(f"WARNING: unexpected md5 {md5(data)} (known original {ORIG_MD5}); "
              f"checking instruction word anyway", file=sys.stderr)

    if len(data) < OFFSET + 4:
        print(f"ERROR: {src} too small", file=sys.stderr)
        return 1

    word = int.from_bytes(data[OFFSET:OFFSET + 4], "little")
    if word != ORIG_WORD:
        print(f"ERROR: word at 0x{OFFSET:x} is 0x{word:08x}, expected 0x{ORIG_WORD:08x}",
              file=sys.stderr)
        return 1

    data[OFFSET:OFFSET + 4] = PATCH_WORD.to_bytes(4, "little")
    out = Path(args.output) if args.output else src.with_suffix(".patched.ko")
    out.write_bytes(data)
    print(f"patched: {src} -> {out}")
    print(f"  offset 0x{OFFSET:x}: 0x{ORIG_WORD:08x} -> 0x{PATCH_WORD:08x}")
    print(f"  md5: {md5(data)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
