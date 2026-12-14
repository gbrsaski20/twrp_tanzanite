#!/usr/bin/env python3
"""Buat varian image recovery yang bisa boot dengan kernel GKI + SuSFS/KSU.

Masalah: recovery di vendor_boot tidak bawa kernel. Kernel dari boot.img.
Kalau boot.img diganti kernel GKI lain (mis. Scarlet 5.10.276 + SuSFS),
modul .ko di ramdisk recovery (5.10.226/209/247) ditolak: vermagic + CRC
simbol beda. Dua tempat memaksa insmod modul itu saat init:

  - system/bin/load-touch-module.sh : insmod 6 modul touch
  - lib/modules/modules.load(.recovery) : daftar 184 modul untuk modprobe

TWRP sebenarnya punya KernelModuleLoader (kernel_module_loader.cpp) yang
juga mencari modul di /vendor/lib/modules dan /vendor_dlkm — modul ROM yang
sudah cocok dengan kernel yang jalan. Tapi modul ramdisk dipaksa duluan.

Patch ini (in-place, tanpa build ulang):
  1. load-touch-module.sh -> cek cocok tidaknya modul ramdisk dengan uname;
     kalau tidak cocok, skip ramdisk dan pakai modul /vendor/lib/modules.
  2. modules.load / modules.load.recovery -> DIBIARKAN (dipakai first-stage
     init; mengosongkannya merusak boot kernel stok).
  3. init rc -> append service susfs_gki_boot yang panggil loader di atas
     setelah boot, sebelum UI butuh touch.

Aman/idempoten. Tidak menyentuh kernel, DTB, tema, mi_ext, crypto.

    python3 patch_susfs_gki.py --img in.img --out out.img
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vbimg2  # noqa: E402

TOUCH = "system/bin/load-touch-module.sh"
MLOAD = "lib/modules/modules.load"
MLOADR = "lib/modules/modules.load.recovery"
INITRC = "init.recovery.mt6789.rc"

TOUCH_NEW = r'''#!/sbin/sh
# GKI/SuSFS-aware touch module loader.
# Modul ramdisk hanya dipakai kalau versinya cocok dengan kernel yang jalan.
# Kalau tidak (kernel GKI custom, mis. Scarlet 5.10.276 + SuSFS), jangan
# paksa insmod — nanti ditolak (vermagic/CRC) dan touch tetap mati. Pakai
# modul dari /vendor/lib/modules ROM yang sudah cocok dengan kernel itu.
set +e

KVER="$(uname -r)"
mod_dir="/lib/modules"

# versi modul ramdisk: baca vermagic dari salah satu .ko
RV=""
if [ -f "$mod_dir/lct_tp.ko" ]; then
  RV="$(strings "$mod_dir/lct_tp.ko" 2>/dev/null | grep -m1 '^vermagic=' | sed 's/^vermagic=//')"
fi

ramdisk_ok=0
case "$RV" in
  *"$KVER"*) ramdisk_ok=1 ;;
esac

# POSIX sh (toybox): tanpa array bash
MOD_LIST="switch_class.ko lct_tp.ko mtk-afe-external.ko xiaomi.ko stub_scp.ko ft3519t.ko"

load_from() {
  d="$1"
  [ -d "$d" ] || return 1
  n=0
  for m in $MOD_LIST; do
    if [ -f "$d/$m" ]; then
      insmod "$d/$m" 2>/dev/null && n=$((n + 1))
    fi
  done
  [ "$n" -gt 0 ]
}

if [ "$ramdisk_ok" = "1" ]; then
  load_from "$mod_dir"
else
  # kernel beda versi: pakai modul vendor ROM (sudah cocok dengan kernel)
  for d in /vendor/lib/modules /vendor/lib/modules/5.10-gki \
           /vendor_dlkm/lib/modules /vendor/lib/modules/1.1; do
    load_from "$d" && break
  done
fi
exit 0
'''

INIT_BLOCK = '''
# --- GKI/SuSFS-aware module loading -----------------------------------------
# Kalau kernel dari boot.img bukan kernel bawaan (GKI custom + SuSFS/KSU),
# modul .ko di ramdisk recovery ditolak. Init rc di bawah memastikan loader
# touch tidak memaksa modul ramdisk (lihat load-touch-module.sh). Modul
# layar/touch/storage diambil dari /vendor ROM yang sudah cocok kernelnya.
on boot
    start susfs_gki_boot

service susfs_gki_boot /system/bin/sh /system/bin/load-touch-module.sh
    user root
    group root
    oneshot
    disabled
    seclabel u:r:recovery:s0
'''


def patch(entries):
    by_name = {e["name"]: e for e in entries}
    changed = []

    # 1. touch loader
    if TOUCH in by_name:
        e = by_name[TOUCH]
        e["body"] = TOUCH_NEW.encode()
        e["vals"][6] = len(e["body"])
        changed.append(TOUCH + " (GKI-aware)")

    # 2. modules.load / modules.load.recovery DIBIARKAN.
    #    File itu dipakai first-stage init untuk modul vendor dasar.
    #    Mengosongkannya berisiko merusak boot dengan kernel stok.
    #    Yang diubah hanya loader touch (dipanggil eksplisit di "on boot").

    # 3. init rc append (idempoten)
    if INITRC in by_name:
        e = by_name[INITRC]
        cur = e["body"].decode(errors="replace")
        if "susfs_gki_boot" not in cur:
            e["body"] = (cur.rstrip("\n") + "\n" + INIT_BLOCK).encode()
            e["vals"][6] = len(e["body"])
            changed.append(INITRC + " (append service)")

    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    frag = [f for f in info["frags"] if f["type"] == 2][0]
    raw = vbimg2.lz4_legacy_decompress(frag["data"])
    entries = vbimg2.cpio_parse(raw)
    changed = patch(entries)
    frag["data"] = vbimg2.lz4_legacy_compress(vbimg2.cpio_build(entries))
    frag["size"] = len(frag["data"])
    vbimg2.build_image(info, info["frags"], args.out)

    print("image : %s -> %s" % (args.img, args.out))
    for c in changed:
        print("  ubah :", c)
    if not changed:
        print("  (tidak ada yang diubah)")


if __name__ == "__main__":
    main()
