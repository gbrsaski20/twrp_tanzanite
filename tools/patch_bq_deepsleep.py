#!/usr/bin/env python3
"""patch_bq_deepsleep.py - bikin hasil build source (Actions) sama seperti bqpatch.img.

Image lokal yang terbukti deep sleep (vendor_boot_orangefox_20261214_mi_ext_deepsleep_bqpatch.img)
berbeda dari hasil build source terutama di SATU hal: modul bq25960_charger.ko sudah dipatch.
Cmdline/bootconfig deep-sleep sudah dibawa oleh build source (dari BoardConfig), dan mi_ext sudah
dipatch oleh brand_image.py / apply_mi_ext_fix.sh.

Masalah modul:
    bq25960_suspend_noirq() mengembalikan -EBUSY ketika charger melaporkan IRQ pending
    ("Aborting suspend, an interrupt was detected while suspending"), sehingga kernel
    menaikkan suspend_stats.fail dan deep sleep tidak pernah terjadi.

Patch yang dilakukan pada SETIAP salinan bq25960_charger.ko di semua fragmen ramdisk
(ditempatkan di fragmen platform type 1 pada build source, di fragmen recovery type 2
pada OrangeFox ori 20261214):
    Di fungsi bq25960_suspend_noirq, cabang `cbz w8, <return 0>` (yang lompat ke
    epilogue `mov w0, wzr`) diganti jadi `b <return 0>`. Driver tetap dimuat dan
    ter-bind (jalur fast charge tidak dihapus), tetapi selalu return 0 di noirq.

Surgical splice pada cpio: hanya header + isi entry .ko yang diganti; byte lain di
ramdisk (termasuk arsip cpio lain/padding) tidak disentuh. Kompresi fragmen dipertahankan
(lz4 legacy / gzip / raw).

Pemakaian:
    python3 tools/patch_bq_deepsleep.py --img vendor_boot.img --out patched.img
    python3 tools/patch_bq_deepsleep.py --img vendor_boot.img          # in-place
    python3 tools/patch_bq_deepsleep.py --img vendor_boot.img --check  # hanya cek
"""
import argparse
import gzip
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vbimg2  # noqa: E402
import patch_deepsleep  # noqa: E402

MODULE_NAME = "bq25960_charger.ko"
FUNC_SYM = "bq25960_suspend_noirq"

OP_CBZ_W8_MASK = 0xFF00001F
OP_CBZ_W8 = 0x34000008
OP_MOV_W0_WZR = 0x2A1F03E0  # return 0 epilogue marker
OP_B = 0x14000000

# unmodified bq25960_suspend_noirq from OFox ori 20261214 (cross-check / info)
KNOWN_ORIG_KO_MD5 = "24602221b0b5bb275443b85861ec0c49"
PATCHED_OFF_KO_MD5 = "a5a8bb10468876f99515b3d31656d692"


# --------------------------------------------------------------- ELF helper --
def find_sym_in_ko(ko, sym_name):
    if ko[:4] != b"\x7fELF" or ko[4] != 2 or ko[5] != 1:
        return None
    shoff = struct.unpack_from("<Q", ko, 0x28)[0]
    shentsize, shnum = struct.unpack_from("<HH", ko, 0x3A)
    secs = [struct.unpack_from("<IIQQQQIIQQ", ko, shoff + i * shentsize) for i in range(shnum)]
    for s in secs:
        if s[1] != 2:  # SHT_SYMTAB
            continue
        str_off = secs[s[6]][4]
        entsz = s[9] or 24
        for off in range(s[4], s[4] + s[5], entsz):
            st_name, _info, _other, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", ko, off)
            end = ko.find(b"\0", str_off + st_name)
            name = ko[str_off + st_name:end].decode("utf-8", "replace")
            if name == sym_name and st_shndx < len(secs):
                sec = secs[st_shndx]
                return st_value - sec[3] + sec[4], st_size
    return None


def cbz_imm_target(w, pos):
    imm19 = (w >> 5) & 0x7FFFF
    if imm19 & 0x40000:
        imm19 -= 0x80000
    return pos + (imm19 << 2)


def find_patch_site(ko):
    """Return (insn_file_offset, target_file_offset, cbz_word) or None if already patched / unknown."""
    def scan_range(lo, hi):
        hits = []
        pos = lo
        while pos + 4 <= hi:
            w = struct.unpack_from("<I", ko, pos)[0]
            if (w & OP_CBZ_W8_MASK) == OP_CBZ_W8:
                tgt = cbz_imm_target(w, pos)
                if lo <= tgt <= hi + 0x200 and tgt + 4 <= len(ko):
                    tw = struct.unpack_from("<I", ko, tgt)[0]
                    if tw == OP_MOV_W0_WZR:
                        hits.append((pos, tgt, w))
            pos += 4
        return hits

    sym = find_sym_in_ko(ko, FUNC_SYM)
    if sym is not None:
        foff, fsize = sym
        # scan body, allow branch target slightly past nominal size (end of function)
        hits = scan_range(foff, foff + fsize)
        if not hits:
            return ("already", foff, None) if _looks_patched_in_range(ko, foff, foff + fsize) else (None, foff, fsize)
        if len(hits) > 1:
            # prefer +0x18 (known layout) if among hits, else ambiguous -> error
            pref = [h for h in hits if h[0] - foff == 0x18]
            if len(pref) == 1:
                return pref[0]
            return None
        return hits[0]

    # Fallback if symtab stripped: whole file, must be unique
    hits = scan_range(0, len(ko))
    if len(hits) == 1:
        return hits[0]
    if len(hits) == 0 and _looks_patched_anywhere(ko):
        return ("already", 0, None)
    return None


def _looks_patched_in_range(ko, lo, hi):
    pos = lo
    while pos + 4 <= hi:
        w = struct.unpack_from("<I", ko, pos)[0]
        if (w >> 26) == 0b000101:  # unconditional B
            tgt = pos + (((w & 0x3FFFFFF) << 2) - (0x20000000 if (w & 0x2000000) else 0))
            if tgt + 4 <= len(ko) and struct.unpack_from("<I", ko, tgt)[0] == OP_MOV_W0_WZR:
                return True
        pos += 4
    return False


def _looks_patched_anywhere(ko):
    return _looks_patched_in_range(ko, 0, len(ko))


def patch_ko(ko):
    """Return (patched_bytes, status_str, ok_bool). ok False means fatal."""
    import hashlib
    md5 = hashlib.md5(ko).hexdigest()
    site = find_patch_site(ko)
    if site is None:
        return ko, f"gagal: pola branch abort bq25960_suspend_noirq tidak ketemu/unik (md5 {md5})", False
    if site[0] == "already":
        return ko, "modul sudah dipatch (skip)", True
    pos, tgt, _old_w = site
    off = tgt - pos
    if off % 4 != 0 or not (-(1 << 27) <= off < (1 << 27)):
        return ko, f"offset cabang tidak valid: {off}", False
    new_word = OP_B | ((off >> 2) & 0x3FFFFFF)
    out = bytearray(ko)
    struct.pack_into("<I", out, pos, new_word)
    new_md5 = hashlib.md5(out).hexdigest()
    extra = ""
    if md5 == KNOWN_ORIG_KO_MD5:
        extra = " [modul OFox ori dikenali]"
        if new_md5 != PATCHED_OFF_KO_MD5:
            return ko, "md5 hasil patch tidak cocok dengan bqpatch referensi!", False
    return bytes(out), f"patched @0x{pos:x}: cbz w8 -> b 0x{tgt:x}{extra} (md5 {new_md5})", True


# ------------------------------------------------------- cpio surgical edit --
def cpio_iter(data):
    off = 0
    while off + 110 <= len(data):
        if data[off:off + 6] not in (b"070701", b"070702"):
            nxt = data.find(b"070701", off)
            if nxt == -1:
                return
            off = nxt
        while off + 110 <= len(data) and data[off:off + 6] in (b"070701", b"070702"):
            start = off
            hdr = data[off:off + 110]
            vals = [int(hdr[6 + j * 8:6 + (j + 1) * 8], 16) for j in range(13)]
            ns, fs = vals[11], vals[6]
            name = data[off + 110:off + 110 + ns - 1].decode("utf-8", "replace")
            body_off = (off + 110 + ns + 3) & ~3
            body_end = body_off + fs
            next_off = (body_end + 3) & ~3
            yield name, start, next_off, body_off, body_end, vals, hdr
            off = next_off
            if name == "TRAILER!!!":
                break


def patch_ramdisk(rddata):
    logs = []
    fatal = False
    count = 0
    cursor = 0
    # iterate entries by absolute offset cursor so each cpio entry is visited once
    while True:
        target = None
        for nm, start, next_off, bo, be, *_ in cpio_iter(rddata):
            if start < cursor:
                continue
            if nm and os.path.basename(nm) == MODULE_NAME:
                target = (start, next_off, rddata[bo:be])
                break
        if target is None:
            break
        start_abs, next_abs, entry_body = target
        new_ko, msg, ok = patch_ko(entry_body)
        if not ok:
            fatal = True
        logs.append(f"  {MODULE_NAME} @entry {count}: {msg}")
        count += 1
        if new_ko != entry_body:
            rddata = replace_at_offset(rddata, start_abs, new_ko)
            cursor = _next_entry_offset(rddata, start_abs)
        else:
            cursor = next_abs
    return rddata, count > 0, fatal, logs


def _next_entry_offset(data, start):
    hdr = data[start:start + 110]
    vals = [int(hdr[6 + j * 8:6 + (j + 1) * 8], 16) for j in range(13)]
    ns, fs = vals[11], vals[6]
    body_start = (start + 110 + ns + 3) & ~3
    return (body_start + fs + 3) & ~3


def replace_at_offset(data, start, new_body):
    """Replace single cpio entry beginning at byte offset start with new_body (byte-safe splice)."""
    hdr = data[start:start + 110]
    vals = [int(hdr[6 + j * 8:6 + (j + 1) * 8], 16) for j in range(13)]
    ns, old_fs = vals[11], vals[6]
    body_start = (start + 110 + ns + 3) & ~3
    next_off = (body_start + old_fs + 3) & ~3
    vals[6] = len(new_body)
    if hdr[:6] == b"070702":
        vals[12] = sum(new_body) & 0xFFFFFFFF
    new_hdr = hdr[:6] + b"".join(b"%08X" % v for v in vals)
    name_field = data[start + 110:start + 110 + ns]
    block = new_hdr + name_field
    block += b"\0" * ((4 - len(block) % 4) % 4)
    block += new_body
    block += b"\0" * ((4 - len(block) % 4) % 4)
    return data[:start] + block + data[next_off:]


# ------------------------------------------------------------ compression ----
def dec_ramdisk(data):
    magic = data[:4]
    if magic == struct.pack("<I", 0x184C2102):
        return "lz4", vbimg2.lz4_legacy_decompress(data)
    if data[:2] == b"\x1f\x8b":
        return "gzip", gzip.decompress(data)
    if data[:6] in (b"070701", b"070702"):
        return "raw", data
    return "unknown", None


def enc_ramdisk(kind, dec):
    if kind == "lz4":
        return vbimg2.lz4_legacy_compress(dec, level=9)
    if kind == "gzip":
        # mtime=0 agar deterministik
        return gzip.compress(dec, compresslevel=9, mtime=0)
    if kind == "raw":
        return dec
    raise ValueError("unknown ramdisk compression")


def main():
    ap = argparse.ArgumentParser(description="Patch bq25960_charger.ko + cmdline deep sleep di vendor_boot")
    ap.add_argument("--img", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    info = vbimg2.parse_image(args.img)
    missing, missing_bc = patch_deepsleep.check_image(info)

    found_any = False
    unpatched_exists = False
    for i, f in enumerate(info["frags"]):
        _kind, dec = dec_ramdisk(f["data"])
        if dec is None:
            continue
        for name, _s, _n, bo, be, *_ in cpio_iter(dec):
            if name and os.path.basename(name) == MODULE_NAME:
                found_any = True
                st = find_patch_site(dec[bo:be])
                state = "unknown"
                if st is not None:
                    state = "already" if st[0] == "already" else "unpatched"
                if state != "already":
                    unpatched_exists = True
                print(f"frag {i} (type {f['type']}) {name}: {state}")

    print(f"check: bq25960 ditemukan={found_any}, perlu_dipatch={unpatched_exists}, "
          f"deepsleep_kurang_cmdline={missing}, deepsleep_kurang_bc={missing_bc}")
    if args.check:
        ok = found_any and not unpatched_exists and not missing and not missing_bc
        print("STATUS:", "OK" if ok else "BELUM LENGKAP")
        return 0 if ok else 1

    for l in patch_deepsleep.apply_deepsleep(info):
        print(" ", l)

    total_found = False
    fatal = False
    for i, f in enumerate(info["frags"]):
        kind, dec = dec_ramdisk(f["data"])
        if dec is None:
            print(f"frag {i}: kompresi tidak dikenali, dilewati")
            continue
        new_dec, found, err, logs = patch_ramdisk(dec)
        if found:
            total_found = True
            print(f"frag {i} (type {f['type']}, {kind}):")
            for l in logs:
                print(l)
            f["data"] = enc_ramdisk(kind, new_dec)
            f["size"] = len(f["data"])
        if err:
            fatal = True

    if not total_found:
        print("ERROR: bq25960_charger.ko tidak ditemukan di fragmen manapun - tidak menulis image")
        return 2
    if fatal:
        print("ERROR: ada modul yang gagal dipatch - tidak menulis image")
        return 3

    out = args.out or args.img
    size = vbimg2.build_image(info, info["frags"], out)
    print(f"tulis: {out} ({size} byte)")

    # re-parse verification on written image
    chk = vbimg2.parse_image(out)
    missing, missing_bc = patch_deepsleep.check_image(chk)
    still_unpatched = 0
    for f in chk["frags"]:
        _k, dec = dec_ramdisk(f["data"])
        if dec is None:
            continue
        for name, _s, _n, bo, be, *_ in cpio_iter(dec):
            if name and os.path.basename(name) == MODULE_NAME:
                st = find_patch_site(dec[bo:be])
                if st is None or st[0] != "already":
                    still_unpatched += 1
    ok = not missing and not missing_bc and still_unpatched == 0
    print("verifikasi:", "OK" if ok else "GAGAL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
