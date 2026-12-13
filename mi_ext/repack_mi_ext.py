#!/usr/bin/env python3
"""Patch vendor_boot TWRP tanzanite: suntik perbaikan mi_ext ke ramdisk recovery.

Dipakai untuk menghasilkan image siap-flash tanpa build ulang penuh, dan untuk
memverifikasi bahwa file yang masuk ke ramdisk memang yang diharapkan.

    python3 repack_mi_ext.py --img vendor_boot_twrp.img \
        --tree /path/device/xiaomi/tanzanite --out vendor_boot_twrp_mi_ext.img

File yang diganti/ditambah di fragmen *recovery*:
    system/etc/recovery.fstab
    system/etc/twrp.flags
    init.recovery.mt6789.rc
    system/bin/mi_ext-tool.sh   (baru, mode 0755)
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vbimg2  # noqa: E402

FILES = [
    ("system/etc/recovery.fstab", 0o100644),
    ("system/etc/twrp.flags", 0o100644),
    ("init.recovery.mt6789.rc", 0o100644),
    ("system/bin/mi_ext-tool.sh", 0o100755),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", required=True, help="vendor_boot sumber (TWRP)")
    ap.add_argument("--tree", required=True, help="device tree yang sudah dipatch")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    rec = None
    for f in info["frags"]:
        if f["type"] == 2:  # VENDOR_RAMDISK_TYPE_RECOVERY
            rec = f
    if rec is None:
        raise SystemExit("fragmen recovery tidak ditemukan")

    raw = vbimg2.lz4_legacy_decompress(rec["data"])
    entries = vbimg2.cpio_parse(raw)
    print("entri cpio: %d (%d byte)" % (len(entries), len(raw)))
    idx = {e["name"]: e for e in entries}

    root = os.path.join(args.tree, "recovery", "root")
    for name, mode in FILES:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            raise SystemExit("file tidak ada di tree: %s" % path)
        body = open(path, "rb").read()
        if name in idx:
            e = idx[name]
            e["body"] = body
            e["vals"][1] = mode
            e["vals"][6] = len(body)
            print("  ganti  %-32s %8d byte" % (name, len(body)))
        else:
            e = {"name": name, "body": body,
                 "vals": [0, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0]}
            entries.insert(len(entries) - 1, e)  # sebelum TRAILER!!!
            idx[name] = e
            print("  tambah %-32s %8d byte" % (name, len(body)))

    new_raw = vbimg2.cpio_build(entries)
    new_data = vbimg2.lz4_legacy_compress(new_raw)
    print("cpio %d -> %d byte, lz4 %d -> %d byte" % (len(raw), len(new_raw), len(rec["data"]), len(new_data)))
    rec["data"] = new_data
    rec["size"] = len(new_data)

    size = vbimg2.build_image(info, info["frags"], args.out)
    print("tulis %s (%d byte)" % (args.out, size))


if __name__ == "__main__":
    main()
