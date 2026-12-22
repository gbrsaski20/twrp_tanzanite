#!/usr/bin/env python3
"""patch_deepsleep.py - kembalikan cmdline + bootconfig stock di vendor_boot.

Kenapa perlu:
    vendor_boot hasil build TWRP/OrangeFox (mkbootimg dari manifest minimal)
    hanya membawa cmdline `bootopt=64S3,32N2,64N2` dan bootconfig kosong.
    vendor_boot stok/AOSP tanzanite (yang deep sleep-nya bekerja) membawa
    parameter hemat daya di header:

        rcu_nocbs=all rcutree.enable_rcu_lazy=1
        sysctl.kernel.sched_pelt_multiplier=4 rcupdate.rcu_expedited=1
        cgroup.memory=nokmem log_buf_len=1024K
        bootconfig buildvariant=userdebug
        + bootconfig: androidboot.serialconsole=0

    Tanpa parameter itu, setelah recovery di-flash HP tetap boot tetapi
    tidak pernah masuk deep sleep (baterai terkuras saat layar mati).

Yang dilakukan:
    - header cmdline (offset 28, 2048 byte) di-merge dengan cmdline stock:
      cmdline stock dipakai utuh, token tambahan dari image dipertahankan.
    - bootconfig di-merge dengan bootconfig stock (androidboot.serialconsole=0).
    - fragmen ramdisk, DTB, dan tabel fragmen tidak disentuh.

Pemakaian:
    python3 tools/patch_deepsleep.py --img vendor_boot.img
    python3 tools/patch_deepsleep.py --img in.img --out out.img
    python3 tools/patch_deepsleep.py --img vendor_boot.img --check
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vbimg2  # noqa: E402

CMDLINE_OFFSET = 28
CMDLINE_SIZE = 2048

# Cmdline vendor_boot stok tanzanite (identik dengan vendor_boot deepsleep work.img).
STOCK_CMDLINE = (
    "bootopt=64S3,32N2,64N2 "
    "rcu_nocbs=all rcutree.enable_rcu_lazy=1 log_buf_len=1024K "
    "sysctl.kernel.sched_pelt_multiplier=4 cgroup.memory=nokmem "
    "rcupdate.rcu_expedited=1 rcu_nocbs=all rcutree.enable_rcu_lazy=1 "
    "bootconfig buildvariant=userdebug"
)
STOCK_BOOTCONFIG = "androidboot.serialconsole=0\n"

# Token yang wajib ada supaya deep sleep bekerja (dipakai --check).
REQUIRED_TOKENS = (
    "rcu_nocbs=all",
    "rcutree.enable_rcu_lazy=1",
    "sysctl.kernel.sched_pelt_multiplier=4",
    "cgroup.memory=nokmem",
    "rcupdate.rcu_expedited=1",
    "bootconfig",
)
REQUIRED_BOOTCONFIG = ("androidboot.serialconsole=0",)


def get_cmdline(info):
    hdr = info["header"]
    raw = bytes(hdr[CMDLINE_OFFSET:CMDLINE_OFFSET + CMDLINE_SIZE])
    return raw.split(b"\0", 1)[0].decode("latin1")


def merge_cmdline(current, stock=STOCK_CMDLINE):
    """Cmdline stock utuh + token tambahan dari cmdline image (tanpa duplikat)."""
    out = stock.split()
    have = set(out)
    for tok in current.split():
        if tok not in have:
            out.append(tok)
            have.add(tok)
    s = " ".join(out)
    if len(s.encode("latin1")) >= CMDLINE_SIZE:
        raise SystemExit("cmdline terlalu panjang (%d byte)" % len(s))
    return s


def merge_bootconfig(current, stock=STOCK_BOOTCONFIG):
    if isinstance(current, (bytes, bytearray)):
        cur = bytes(current).decode("utf-8", "replace")
    else:
        cur = current or ""
    lines = [l.strip() for l in cur.splitlines() if l.strip()]
    have = set(lines)
    for l in stock.splitlines():
        l = l.strip()
        if l and l not in have:
            lines.append(l)
            have.add(l)
    if not lines:
        return b""
    return ("\n".join(lines) + "\n").encode()


def apply_deepsleep(info):
    """Mutasi info (header + bootconfig) in-place. Mengembalikan log."""
    log = []
    old_cmd = get_cmdline(info)
    new_cmd = merge_cmdline(old_cmd)
    if new_cmd == old_cmd:
        log.append("deepsleep: cmdline sudah benar")
    else:
        log.append("deepsleep: cmdline ditambah parameter stock")
        log.append("deepsleep:   lama: %s" % old_cmd)
        log.append("deepsleep:   baru: %s" % new_cmd)

    old_bc = info.get("bootconfig", b"")
    new_bc = merge_bootconfig(old_bc)
    if new_bc == old_bc:
        log.append("deepsleep: bootconfig sudah benar")
    else:
        log.append("deepsleep: bootconfig %r -> %r" % (old_bc, new_bc))

    body = new_cmd.encode("latin1")
    info["header"][CMDLINE_OFFSET:CMDLINE_OFFSET + CMDLINE_SIZE] = (
        body + b"\0" * (CMDLINE_SIZE - len(body))
    )
    info["bootconfig"] = new_bc
    return log


def check_image(info):
    cmd = get_cmdline(info)
    toks = set(cmd.split())
    missing = [t for t in REQUIRED_TOKENS if t not in toks]
    bc = info.get("bootconfig", b"").decode("utf-8", "replace")
    bcl = set(l.strip() for l in bc.splitlines())
    missing_bc = [l for l in REQUIRED_BOOTCONFIG if l not in bcl]
    return missing, missing_bc


def main():
    ap = argparse.ArgumentParser(description="Pulihkan cmdline/bootconfig stock (deep sleep)")
    ap.add_argument("--img", required=True, help="vendor_boot image")
    ap.add_argument("--out", default="", help="output (default: in-place)")
    ap.add_argument("--check", action="store_true", help="hanya periksa, jangan tulis")
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    print("image   : %s (%d byte, header v%d)"
          % (args.img, os.path.getsize(args.img), info["header_version"]))
    print("cmdline : %s" % get_cmdline(info))
    print("bootcfg : %r" % info.get("bootconfig", b""))

    if args.check:
        missing, missing_bc = check_image(info)
        if missing or missing_bc:
            print("STATUS  : BELUM LENGKAP (kurang cmdline=%s bootconfig=%s)"
                  % (missing, missing_bc))
            return 1
        print("STATUS  : OK (parameter deep sleep lengkap)")
        return 0

    log = apply_deepsleep(info)
    for l in log:
        print("  %s" % l)

    out = args.out or args.img
    size = vbimg2.build_image(info, info["frags"], out)
    print("tulis   : %s (%d byte)" % (out, size))

    chk = vbimg2.parse_image(out)
    missing, missing_bc = check_image(chk)
    ok = not missing and not missing_bc
    print("cmdline : %s" % get_cmdline(chk))
    print("bootcfg : %r" % chk.get("bootconfig", b""))
    print("verifikasi: %s" % ("OK" if ok else "GAGAL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
