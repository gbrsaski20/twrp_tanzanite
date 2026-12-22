#!/usr/bin/env python3
"""patch_platform.py - isi fragmen platform vendor_boot dengan payload stock.

Latar belakang
--------------
vendor_boot v4 punya dua fragmen ramdisk:

  type 1 "platform"  : vendor ramdisk, dimuat saat boot NORMAL (Android/HyperOS)
                       DAN saat boot recovery.
  type 2 "recovery"  : recovery ramdisk, hanya dimuat saat boot recovery.

vendor_boot hasil build TWRP/OrangeFox menaruh seluruh rootfs + lib/modules di
fragmen recovery. Fragmen platform-nya hanya berisi first_stage_ramdisk/system
(e2fsck, linker64, snapuserd, libs) tanpa lib/modules, tanpa fstab first-stage.

Tanpa payload stock (lib/modules 5.10.236), first-stage init tidak memuat modul
first-stage yang tercantum di modules.load (mtk_dramc, mtk-scpsys, subpmic,
rtc-mt6397, ...). Android tetap bisa boot karena driver inti built-in, tetapi
suspend/deep sleep rusak (DevCheck: deep sleep 0%). Modul TWRP di fragmen
recovery juga beda build (5.10.226 vs 5.10.236 stock; 3 modul beda CRC
__versions: bq25960_charger, ft3519t, xiaomi) sehingga tidak bisa diandalkan
untuk boot normal.

Pembanding: `vendor_boot deepsleep work.img` (AOSP recovery yang deep sleep-nya
bekerja di beberapa ROM/kernel) menaruh lib/modules stock (212 .ko, 5.10.236)
+ first_stage_ramdisk/system/etc/fstab.mt6789 di fragmen platform.

Temuan pstore (MTK tanzanite)
-----------------------------
Berbeda dengan asumsi awal (boot normal hanya memuat fragmen platform), pstore
dari device membuktikan vendor_boot OFox dengan platform 24 entri tanpa fstab
tetap berhasil mount semua partisi sampai `init second stage`. Artinya pada
MTK tanzanite, bootloader/generic init juga memuat fragmen recovery saat boot
normal, sehingga fstab first-stage yang aktif adalah
`first_stage_ramdisk/fstab.mt6789` milik TWRP (sudah dipatch mi_ext & teruji).

Perbaikan
---------
Fragmen platform diisi payload stock dari `tools/stock_platform.pack`
(cpio lz4: lib/modules/* stock + fsck.f2fs dkk), **tanpa** fstab stock:

  - lib/modules/* stock (212 .ko + modules.load/dep/alias/softdep/
    modules.load.recovery) -> modul first-stage persis seperti vendor_boot AOSP;
  - fsck.f2fs / resize.f2fs / defrag.f2fs / dump.f2fs / linker_hwasan64 stock.
  - fstab stock sengaja dilewati: menaruhnya di
    `/first_stage_ramdisk/system/etc/fstab.mt6789` akan menimpa fstab TWRP
    karena AOSP GetFstabPath() memeriksa path itu lebih dulu.

Modul ekstra milik TWRP (flashlight.ko, flashlights-mt6789-o7.ko,
mtk-afe-external.ko) ikut dipertahankan di platform. lib/modules dihapus dari
fragmen recovery karena sudah tersedia dari platform (platform selalu dimuat,
termasuk saat recovery) -> tidak ada duplikasi, ukuran image tetap muat di
partisi vendor_boot 64 MiB.

Idempoten: menjalankan ulang menghasilkan isi yang sama.

Catatan: `move_modules()` (dipakai repack_vendor_boot.py) hanya memindahkan
lib/modules dari fragmen recovery ke platform, untuk build dengan modul kernel
custom / basis A17.
"""

import os
import sys

MOD_DIR = "lib/modules"
MOD_PREFIX = "lib/modules/"
PACK_NAME = "stock_platform.pack"
# modul khusus TWRP/OFox yang tidak ada di set stock (torch/audio recovery)
TWRP_EXTRA_MODS = (
    "lib/modules/flashlight.ko",
    "lib/modules/flashlights-mt6789-o7.ko",
    "lib/modules/mtk-afe-external.ko",
)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PACK_PATH = os.path.join(HERE, PACK_NAME)


def _is_mod_entry(name):
    return name == MOD_DIR or name.startswith(MOD_PREFIX)


def _ko_count(entries):
    return sum(1 for e in entries
               if e["name"].startswith(MOD_PREFIX) and e["name"].endswith(".ko"))


def _load_pack():
    import vbimg2
    raw = vbimg2.lz4_legacy_decompress(open(PACK_PATH, "rb").read())
    ents = vbimg2.cpio_parse(raw)
    if ents and ents[-1]["name"] == "TRAILER!!!":
        ents = ents[:-1]
    return ents


def _dir_entry(name):
    return {"name": name, "body": b"",
            "vals": [0, 0o40755, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name) + 1, 0]}


# ---------------------------------------------------------------------------
# Mode utama (brand_image.py / CI): payload stock ke fragmen platform
# ---------------------------------------------------------------------------
def _is_dir(e):
    return (e["vals"][1] & 0o170000) == 0o040000


def apply_stock(plat_entries, rec_entries):
    """Ganti isi fragmen platform dengan payload stock + modul ekstra TWRP.

    Mutasi kedua list di tempat. Mengembalikan list baris log.
    """
    log = []
    pack = _load_pack()
    pack_names = {e["name"] for e in pack}

    # entri non-payload milik TWRP platform (e2fsck, linker64, snapuserd, libs)
    keep = [e for e in plat_entries
            if e["name"] != "TRAILER!!!"
            and e["name"] not in pack_names
            and e["name"] not in TWRP_EXTRA_MODS
            and not (e["name"] == "lib" or e["name"].startswith("lib/"))]

    # modul ekstra TWRP/OFox: cari di platform lama maupun recovery
    extras = {}
    for e in list(plat_entries) + list(rec_entries):
        n = e["name"]
        if n in TWRP_EXTRA_MODS and n not in pack_names and n not in extras:
            extras[n] = e
    extra_list = [extras[n] for n in TWRP_EXTRA_MODS if n in extras]

    # gabungkan: semua DIRECTORY dulu (kernel initramfs butuh parent dir sudah
    # ada sebelum file), baru file; dedupe nama. Tanpa duplikat entri dir.
    dirs, files, seen = [], [], set()

    def push(e):
        if e["name"] in seen:
            return
        seen.add(e["name"])
        (dirs if _is_dir(e) else files).append(e)

    # Fstab stock sengaja TIDAK disuntik ke platform: di MTK tanzanite bootloader
    # memuat fragmen recovery juga saat boot normal, sehingga fstab first-stage
    # tetap diambil dari `first_stage_ramdisk/fstab.mt6789` milik TWRP (sudah
    # dipatch mi_ext & teruji mount semua partisi). Menaruh fstab stock di
    # `/first_stage_ramdisk/system/etc/fstab.mt6789` akan menimpa fstab TWRP
    # karena GetFstabPath() memeriksa path itu lebih dulu.
    skip = {"first_stage_ramdisk/system/etc/fstab.mt6789",
            "first_stage_ramdisk/system/etc"}
    for e in pack:
        if e["name"] in skip:
            continue
        push(e)
    for e in keep:
        push(e)
    for e in extra_list:
        push(e)

    trailer = None
    if plat_entries and plat_entries[-1]["name"] == "TRAILER!!!":
        trailer = plat_entries[-1]
    elif rec_entries and rec_entries[-1]["name"] == "TRAILER!!!":
        trailer = rec_entries[-1]
    plat_entries[:] = dirs + files + ([trailer] if trailer else [])

    # hapus lib/modules (dan dir lib kalau kosong) dari fragmen recovery
    other_lib = [e for e in rec_entries
                 if e["name"].startswith("lib/") and not _is_mod_entry(e["name"])]
    drop_rec = {e["name"] for e in rec_entries if _is_mod_entry(e["name"])}
    if not other_lib:
        drop_rec.add("lib")
    rec_entries[:] = [e for e in rec_entries if e["name"] not in drop_rec]

    log.append("platform: payload stock (lib/modules %d .ko + fs tools, tanpa fstab)"
               % _ko_count([e for e in plat_entries if e["name"] in pack_names]))
    log.append("platform: modul ekstra TWRP: %s"
               % (", ".join(sorted(extras)) if extras else "-"))
    log.append("recovery: lib/modules dihapus (dipakai bersama dari platform)")
    return log


# ---------------------------------------------------------------------------
# Mode repack (modul A17 / kernel custom sudah dipilih di fragmen recovery)
# ---------------------------------------------------------------------------
def move_modules(plat_entries, rec_entries):
    """Pindahkan lib/modules dari fragmen recovery ke fragmen platform."""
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

    other_lib = [e for e in rec_entries
                 if e["name"].startswith("lib/") and not _is_mod_entry(e["name"])]

    add = []
    lib_dir = next((e for e in rec_entries if e["name"] == "lib"), None)
    add.append(lib_dir if lib_dir is not None else _dir_entry("lib"))
    add.extend(rec_mods)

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


# ---------------------------------------------------------------------------
# Verifikasi
# ---------------------------------------------------------------------------
def check_image(info, decompress, parse_cpio, mode="stock"):
    """Verifikasi hasil: platform punya lib/modules stock, recovery tidak punya
    lib/modules; mode stock juga cek absennya fstab stock di platform dan
    keberadaan mi_ext di fstab recovery. Mengembalikan (ok, pesan)."""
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
    p_idx = {e["name"]: e for e in p_ents}
    p_ko = _ko_count(p_ents)
    r_ko = _ko_count(r_ents)
    r_mods = any(_is_mod_entry(e["name"]) for e in r_ents)
    ok = p_ko > 0 and "lib/modules/modules.load" in p_idx and not r_mods
    notes = []
    if "lib/modules/modules.load" not in p_idx:
        notes.append("modules.load HILANG")
    if mode == "stock":
        pack = _load_pack()
        pidx = {e["name"]: e for e in pack}
        for fn in ("lib/modules/modules.dep", "lib/modules/modules.load",
                   "lib/modules/modules.load.recovery"):
            if fn in pidx and p_idx.get(fn, {}).get("body") != pidx[fn]["body"]:
                ok = False
                notes.append("%s beda dari stock" % fn.rsplit("/", 1)[-1])
        # Fstab stock sengaja tidak ada di platform (menimpa fstab TWRP via
        # GetFstabPath). Fstab first-stage yang aktif ada di recovery & ber-mi_ext.
        if "first_stage_ramdisk/system/etc/fstab.mt6789" in p_idx:
            ok = False
            notes.append("fstab stock di platform (bisa menimpa fstab TWRP)")
        r_idx = {e["name"]: e for e in r_ents}
        fs = r_idx.get("first_stage_ramdisk/fstab.mt6789")
        if fs is None or b"mi_ext" not in fs["body"]:
            ok = False
            notes.append("fstab recovery+mi_ext tidak ada")
    if r_mods:
        notes.append("recovery masih punya lib/modules")
    # kernel initramfs: entri dir harus ada sebelum file di bawahnya, tanpa duplikat
    for label, ents in (("platform", p_ents), ("recovery", r_ents)):
        seen, bad, dups = set(), 0, 0
        for e in ents:
            n = e["name"]
            if n == "TRAILER!!!":
                continue
            if n in seen:
                dups += 1
                continue
            if (e["vals"][1] & 0o170000) == 0o040000:
                seen.add(n)
            else:
                par = n.rsplit("/", 1)[0] if "/" in n else ""
                if par and par not in seen:
                    bad += 1
                seen.add(n)
        if bad:
            ok = False
            notes.append("%s: %d file sebelum dir" % (label, bad))
        if dups:
            ok = False
            notes.append("%s: %d entri duplikat" % (label, dups))
    msg = ("platform %d .ko, recovery %d .ko%s"
           % (p_ko, r_ko, (" (" + "; ".join(notes) + ")") if notes else ""))
    return ok, msg


def main():
    import argparse
    sys.path.insert(0, HERE)
    import vbimg2

    def decompress(d):
        return vbimg2.lz4_legacy_decompress(d) if d[:4] == b"\x02\x21\x4c\x18" else d

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--img", required=True, help="image vendor_boot TWRP/OF")
    ap.add_argument("--out", default="", help="output (default: timpa --img)")
    ap.add_argument("--check", action="store_true", help="hanya cek")
    ap.add_argument("--mode", choices=("stock", "move"), default="stock",
                    help="stock: payload stock ke platform (default); "
                         "move: pindahkan lib/modules recovery -> platform")
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    if args.check:
        ok, msg = check_image(info, decompress, vbimg2.cpio_parse, args.mode)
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
    fn = apply_stock if args.mode == "stock" else move_modules
    for line in fn(plat_entries, rec_entries):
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
    ok, msg = check_image(vbimg2.parse_image(out), decompress,
                          vbimg2.cpio_parse, args.mode)
    print("cek     : %s (%s)" % ("OK" if ok else "GAGAL", msg))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
