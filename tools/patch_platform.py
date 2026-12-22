#!/usr/bin/env python3
"""patch_platform.py - pindahkan lib/modules ke fragmen platform vendor_boot.

Latar belakang
--------------
vendor_boot v4 punya dua fragmen ramdisk:

  type 1 "platform"  : vendor ramdisk, dimuat saat boot NORMAL (Android/HyperOS)
                       DAN saat boot recovery.
  type 2 "recovery"  : recovery ramdisk, hanya dimuat saat boot recovery.

vendor_boot hasil build TWRP/OrangeFox menaruh seluruh rootfs + lib/modules di
fragmen recovery. Fragmen platform-nya hanya berisi first_stage_ramdisk/system
(e2fsck, linker64, snapuserd, libs) tanpa lib/modules.

Saat boot normal ke Android, bootloader hanya memuat fragmen platform. Tanpa
/lib/modules, first-stage init tidak memuat modul first-stage yang tercantum di
modules.load (mtk_dramc, mtk-scpsys, subpmic, rtc-mt6397, mtk_dramc, ...).
Android tetap bisa boot (storage/driver inti built-in), tetapi suspend/deep
sleep rusak karena driver pengelola daya tidak pernah di-load.

Pembanding: `vendor_boot deepsleep work.img` (AOSP recovery yang deep sleep-nya
bekerja) menaruh lib/modules + first_stage_ramdisk/system/etc/fstab.mt6789 di
fragmen platform.

Perbaikan
---------
Pindahkan `lib/` + `lib/modules/*` (termasuk modules.load, modules.dep,
modules.alias, modules.softdep, modules.load.recovery, dan semua .ko) dari
fragmen recovery ke fragmen platform. Isinya sama persis, hanya lokasinya yang
pindah, sehingga:

  - boot normal mendapat modul first-stage seperti vendor_boot stock;
  - boot recovery tetap mendapat modul yang sama (platform selalu dimuat);
  - tidak ada duplikasi modul antar-fragmen, ukuran image tetap muat di
    partisi vendor_boot 64 MiB.

Catatan: fstab stock (`first_stage_ramdisk/system/etc/fstab.mt6789`) sengaja
TIDAK ditambahkan ke fragmen platform. TWRP mencari fstab berurutan
(/system/etc/fstab.*, /first_stage_ramdisk/system/etc/fstab.*, /fstab.*,
/first_stage_ramdisk/fstab.*); menambah file stock di path ke-2 akan menutupi
fstab TWRP (`first_stage_ramdisk/fstab.mt6789`, yang sudah dipatch mi_ext)
sehingga mi_ext hilang dari daftar partisi recovery.

Idempoten: kalau lib/modules sudah ada di fragmen platform, tidak ada perubahan.
"""

import os
import sys

MOD_DIR = "lib/modules"
MOD_PREFIX = "lib/modules/"


def _is_mod_entry(name):
    return name == MOD_DIR or name.startswith(MOD_PREFIX)


def _ko_count(entries):
    return sum(1 for e in entries
               if e["name"].startswith(MOD_PREFIX) and e["name"].endswith(".ko"))


def move_modules(plat_entries, rec_entries):
    """Pindahkan lib/modules dari fragmen recovery ke fragmen platform.

    Mutasi kedua list di tempat. Mengembalikan list baris log.
    """
    log = []
    plat_names = {e["name"] for e in plat_entries}

    if any(_is_mod_entry(n) for n in plat_names):
        log.append("platform: lib/modules sudah ada di fragmen platform (%d .ko)"
                   % _ko_count(plat_entries))
        return log

    rec_mods = [e for e in rec_entries if _is_mod_entry(e["name"])]
    if not rec_mods:
        log.append("platform: PERINGATAN tidak ada lib/modules di kedua fragmen")
        return log

    # Isi lain di bawah lib/ (kalau ada) tetap di fragmen recovery.
    other_lib = [e for e in rec_entries
                 if e["name"].startswith("lib/") and not _is_mod_entry(e["name"])]

    add = []
    lib_dir = next((e for e in rec_entries if e["name"] == "lib"), None)
    if lib_dir is not None:
        add.append(lib_dir)
    else:
        add.append({"name": "lib", "body": b"",
                    "vals": [0, 0o40755, 0, 0, 1, 0, 0, 0, 0, 0, 0, 4, 0]})
    add.extend(rec_mods)

    # sisipkan sebelum TRAILER!!! (atau di akhir kalau tidak ada trailer)
    pos = len(plat_entries)
    if plat_entries and plat_entries[-1]["name"] == "TRAILER!!!":
        pos -= 1
    plat_entries[pos:pos] = add

    drop = {e["name"] for e in rec_mods}
    if not other_lib:
        drop.add("lib")
    rec_entries[:] = [e for e in rec_entries if e["name"] not in drop]

    log.append("platform: +lib/modules dipindah dari recovery (%d entri, %d .ko)"
               % (len(add), _ko_count(plat_entries)))
    log.append("recovery: lib/modules dihapus (dipakai bersama dari platform)")
    return log


def check_image(info, decompress, parse_cpio):
    """Verifikasi hasil: platform punya lib/modules, recovery tidak.

    Mengembalikan (ok, pesan).
    """
    plat = rec = None
    for f in info["frags"]:
        if f["type"] == 2:
            rec = f
        else:
            plat = f
    if plat is None or rec is None:
        return False, "fragmen platform/recovery tidak lengkap"
    p_ents = parse_cpio(decompress(plat["data"]))
    r_ents = parse_cpio(decompress(rec["data"]))
    p_ko = _ko_count(p_ents)
    r_ko = _ko_count(r_ents)
    p_load = any(e["name"] == "lib/modules/modules.load" for e in p_ents)
    r_mods = any(_is_mod_entry(e["name"]) for e in r_ents)
    ok = p_ko > 0 and p_load and not r_mods
    msg = ("platform %d .ko%s, recovery %d .ko%s"
           % (p_ko, "" if p_load else " (modules.load HILANG!)",
              r_ko, " (masih ada lib/modules!)" if r_mods else ""))
    return ok, msg


def main():
    import argparse
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    import vbimg2

    def decompress(d):
        return vbimg2.lz4_legacy_decompress(d) if d[:4] == b"\x02\x21\x4c\x18" else d

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--img", required=True, help="image vendor_boot TWRP/OF")
    ap.add_argument("--out", default="", help="output (default: timpa --img)")
    ap.add_argument("--check", action="store_true", help="hanya cek")
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    if args.check:
        ok, msg = check_image(info, decompress, vbimg2.cpio_parse)
        print("platform: %s (%s)" % ("OK" if ok else "GAGAL", msg))
        return 0 if ok else 1

    plat = rec = None
    for f in info["frags"]:
        if f["type"] == 2:
            rec = f
        else:
            plat = f
    if plat is None or rec is None:
        sys.exit("fragmen platform/recovery tidak ditemukan")
    plat_entries = vbimg2.cpio_parse(decompress(plat["data"]))
    rec_entries = vbimg2.cpio_parse(decompress(rec["data"]))
    for line in move_modules(plat_entries, rec_entries):
        print(line)
    frags = [
        {"name": plat["name"], "type": plat["type"],
         "data": vbimg2.lz4_legacy_compress(vbimg2.cpio_build(plat_entries), 9)},
        {"name": rec["name"], "type": rec["type"],
         "data": vbimg2.lz4_legacy_compress(vbimg2.cpio_build(rec_entries), 9)},
    ]
    out = args.out or args.img
    size = vbimg2.build_image(info, frags, out)
    print("hasil   : %s (%d byte, sisa %d)" % (out, size, 67108864 - size))
    if size > 67108864:
        sys.exit("GAGAL: image melebihi partisi vendor_boot 64 MiB")
    ok, msg = check_image(vbimg2.parse_image(out), decompress, vbimg2.cpio_parse)
    print("cek     : %s (%s)" % ("OK" if ok else "GAGAL", msg))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
