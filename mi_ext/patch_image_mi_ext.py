#!/usr/bin/env python3
"""Patch mi_ext langsung di dalam ramdisk image (vendor_boot TWRP / OrangeFox).

Berbeda dengan pendekatan "ganti file dari device tree", script ini mengedit
isi ramdisk yang SUDAH ADA. Alasannya: image hasil build punya tambahan dari
CI (battfix, crypto A17, crypto-hal-start, pstore-dump, dst) yang tidak ada di
device tree. Menimpa init.recovery.mt6789.rc dengan versi tree akan menghapus
service-service itu.

    python3 patch_image_mi_ext.py --img in.img --out out.img
    python3 patch_image_mi_ext.py --img in.img --out out.img --dry-run

Yang diubah (hanya 4 hal):
    system/etc/recovery.fstab   mount point mi_ext -> /mi_ext
    system/etc/twrp.flags       tambah entri /mi_ext (logical, slotselect)
    init.recovery.mt6789.rc     append service mi_ext_boot (tidak menimpa)
    system/bin/mi_ext-tool.sh   tambah (mode 0755)
"""

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vbimg2  # noqa: E402

FSTAB = "system/etc/recovery.fstab"
FLAGS = "system/etc/twrp.flags"
INITRC = "init.recovery.mt6789.rc"
TOOL = "system/bin/mi_ext-tool.sh"

FSTAB_BLOCK = """# >>> mi_ext fix (HyperOS)
# mi_ext = partisi logical di dalam super (slotted: mi_ext_a/_b).
# Mount point WAJIB /mi_ext: TWRP memakai mount point sebagai nama partisi
# logical. HyperOS sendiri mount di /mnt/vendor/mi_ext lalu bind ke /mi_ext.
# avb=vbmeta & first_stage_mount dipertahankan agar sama dengan fstab ROM.
mi_ext          /mi_ext                     ext4       ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
mi_ext          /mi_ext                     erofs      ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
# <<< mi_ext fix
"""

FLAGS_BLOCK = """# >>> mi_ext fix (HyperOS)
# Partisi logical di super. Flag `logical` wajib: TWRP akan mapping
# mi_ext<slot> lewat liblp, menyiapkan /dev/block/mapper/mi_ext_a dan symlink
# /dev/block/bootdevice/by-name/mi_ext, lalu tahu ukuran partisi sebenarnya.
# Tanpa `logical`, TWRP hanya melihat node mapper yang belum tentu ada.
# Tanpa `flashimg`: entri ini tipe filesystem (Backup_Method=BM_FILES), dan
# TWPartition::Flash_Image menolak BM_FILES ("Cannot flash images to file
# systems"). Target flash tetap /mi_ext_image (tipe emmc) di bawah.
/mi_ext             ext4   /dev/block/mapper/mi_ext                        flags=display="Mi_ext";logical;slotselect;backup=1
# <<< mi_ext fix
"""

INIT_BLOCK = """
# --- mi_ext fix (HyperOS) ----------------------------------------------------
# Siapkan /dev/block/by-name/mi_ext dan /dev/block/bootdevice/by-name/mi_ext
# kalau partisi logical-nya ada. Tanpa ini, zip ROM yang menulis ke
# by-name/mi_ext akan gagal walaupun TWRP sudah mapping partisinya.
service mi_ext_boot /system/bin/sh /system/bin/mi_ext-tool.sh boot
    user root
    group root
    oneshot
    disabled
    seclabel u:r:recovery:s0

on boot
    start mi_ext_boot
"""


def patch_fstab(text):
    text = re.sub(r"# >>> mi_ext fix.*?# <<< mi_ext fix\n\n?", "", text, flags=re.S)
    text = "\n".join(l for l in text.splitlines() if not re.match(r"^mi_ext\s", l)) + "\n"
    idx = text.find("# Userdata")
    if idx == -1:
        return text.rstrip("\n") + "\n\n" + FSTAB_BLOCK
    return text[:idx] + FSTAB_BLOCK + "\n" + text[idx:]


def patch_flags(text):
    if "/mi_ext " in text and "mi_ext fix" in text:
        return text
    text = re.sub(r"# >>> mi_ext fix.*?# <<< mi_ext fix\n\n?", "", text, flags=re.S)
    idx = text.find("# Images")
    if idx == -1:
        return text.rstrip("\n") + "\n\n" + FLAGS_BLOCK
    return text[:idx] + FLAGS_BLOCK + "\n" + text[idx:]


def patch_init(text):
    if "mi_ext_boot" in text:
        return text
    return text.rstrip("\n") + "\n" + INIT_BLOCK


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    rec = next((f for f in info["frags"] if f["type"] == 2), None)
    if rec is None:
        raise SystemExit("fragmen recovery tidak ditemukan")

    raw = vbimg2.lz4_legacy_decompress(rec["data"])
    entries = vbimg2.cpio_parse(raw)
    idx = {e["name"]: e for e in entries}
    print("image      : %s (%d byte, header v%d)" % (args.img, os.path.getsize(args.img), info["header_version"]))
    print("entri cpio : %d" % len(entries))

    for name, fn in ((FSTAB, patch_fstab), (FLAGS, patch_flags), (INITRC, patch_init)):
        if name not in idx:
            raise SystemExit("tidak ada di ramdisk: %s" % name)
        old = idx[name]["body"].decode("utf-8", "replace")
        new = fn(old)
        new = new.replace("\r\n", "\n")
        if new == old:
            print("  tetap   %-30s %7d byte (sudah dipatch)" % (name, len(old)))
            continue
        body = new.encode()
        idx[name]["body"] = body
        idx[name]["vals"][6] = len(body)
        print("  patch   %-30s %7d -> %7d byte" % (name, len(old), len(body)))

    tool_src = os.path.join(HERE, "mi_ext-tool.sh")
    tool = open(tool_src, "rb").read()
    if TOOL in idx:
        idx[TOOL]["body"] = tool
        idx[TOOL]["vals"][1] = 0o100755
        idx[TOOL]["vals"][6] = len(tool)
        print("  ganti   %-30s %7d byte" % (TOOL, len(tool)))
    else:
        e = {"name": TOOL, "body": tool,
             "vals": [0, 0o100755, 0, 0, 1, 0, len(tool), 0, 0, 0, 0, len(TOOL) + 1, 0]}
        entries.insert(len(entries) - 1, e)
        print("  tambah  %-30s %7d byte" % (TOOL, len(tool)))

    if args.dry_run:
        return

    new_raw = vbimg2.cpio_build(entries)
    new_data = vbimg2.lz4_legacy_compress(new_raw)
    print("cpio       : %d -> %d byte" % (len(raw), len(new_raw)))
    print("lz4        : %d -> %d byte" % (len(rec["data"]), len(new_data)))
    rec["data"] = new_data
    rec["size"] = len(new_data)

    size = vbimg2.build_image(info, info["frags"], args.out)
    print("tulis      : %s (%d byte)" % (args.out, size))


if __name__ == "__main__":
    main()
