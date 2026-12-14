#!/usr/bin/env bash
# =============================================================================
# check_kernel_compat.sh - apakah kernel custom bisa dipakai recovery ini?
# =============================================================================
#
# Recovery di tanzanite tinggal di vendor_boot dan TIDAK membawa kernel —
# kernel diambil dari boot.img. Modul layar/touch/storage (.ko) di ramdisk
# terikat ke versi + CRC simbol kernel place. Kalau boot.img diganti kernel
# lain (mis. Scarlet 5.10.276 + SuSFS + KSU-Next + Clang 24), modul lama
# ditolak -> recovery layar hitam / balik ke fastboot.
#
# Alat ini menerima:
#   - boot.img Android
#   - kernel Image mentah (dari zip AnyKernel3)
#   - zip AnyKernel3 (cari Image / kernel / boot.img)
# dan membandingkan versi + opsi KMI dengan modul di recovery image.
#
# Pakai:
#   ./tools/check_kernel_compat.sh <boot.img|Image|anykernel.zip> [vendor_boot_recovery.img]
# =============================================================================
set -eu

KERNEL=${1:?kasih boot.img / Image / zip AnyKernel kernel custom}
VB=${2:-vendor_boot_twrp_tanzanite_mi_ext.img}
HERE=$(cd "$(dirname "$0")" && pwd)

echo "kernel / zip : $KERNEL"
echo "recovery     : $VB"
echo

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# --- 1. ekstrak kernel image dari input ---------------------------------------
MODDIR=""
case "${KERNEL,,}" in
  *.zip)
    echo "[1/4] Mengambil kernel dari zip AnyKernel..."
    unzip -o -q "$KERNEL" -d "$TMP/zip"
    KIMG=$(find "$TMP/zip" -maxdepth 3 -type f \( \
        -iname 'Image' -o -iname 'Image.gz' -o -iname 'kernel' \
        -o -iname 'boot.img' -o -iname 'kernel.img' \) | head -1 || true)
    [ -n "$KIMG" ] || { echo "ERROR: zip tidak berisi Image/kernel/boot.img"; exit 1; }
    MODDIR=$(find "$TMP/zip" -type f -name '*.ko' | head -1 || true)
    ;;
  *)
    KIMG=$KERNEL
    ;;
esac

# --- 2. versi + config kernel -------------------------------------------------
echo "[2/4] Kernel custom:"
python3 "$HERE/kernel_info.py" --boot "$KIMG" 2>/dev/null | head -20 || true
python3 - "$KIMG" "$HERE" <<'PY'
import sys, gzip, re
kimg_path, here = sys.argv[1:3]
sys.path.insert(0, here)
import kernel_abi_diff as k
kimg = k.load_kernel(kimg_path)
print("  versi      : %s" % k.banner(kimg))
try:
    cfg = k.pick(k.embedded_config(kimg))
    keys = ["CONFIG_CLANG_VERSION","CONFIG_LTO_CLANG_THIN","CONFIG_LTO_CLANG_FULL",
            "CONFIG_CFI_CLANG","CONFIG_CFI_FORCE_SKIP_CHECK","CONFIG_SHADOW_CALL_STACK",
            "CONFIG_MODVERSIONS","CONFIG_TRIM_UNUSED_KSYMS","CONFIG_KSU","CONFIG_KSU_SUSFS"]
    print("  KMI/ABI    :")
    for key in keys:
        print("    %-32s %s" % (key, cfg.get(key, "-")))
except SystemExit as e:
    print("  config     : %s" % e)
PY
echo

# --- 3. vermagic modul di recovery --------------------------------------------
echo "[3/4] Modul .ko di recovery image:"
python3 - "$VB" "$HERE" <<'PY'
import sys, os
vb, here = sys.argv[1:3]
sys.path.insert(0, here)
import vbimg2
info = vbimg2.parse_image(vb)
frag = [f for f in info["frags"] if f["type"] == 2][0]
ents = vbimg2.cpio_parse(vbimg2.lz4_legacy_decompress(frag["data"]))
mods = [e for e in ents if e["name"].endswith(".ko")]
ver = {}
for e in mods:
    b = e["body"]; i = b.find(b"vermagic=")
    if i >= 0:
        v = b[i+9:b.find(b"\0", i)].decode(errors="replace")
        ver[v] = ver.get(v, 0) + 1
print("  jumlah     :", len(mods))
for v, n in ver.items():
    print("   x%-4d %s" % (n, v))
PY
echo

# --- 4. kesimpulan ------------------------------------------------------------
echo "[4/4] Kesimpulan:"
python3 - "$KIMG" "$VB" "$HERE" <<'PY'
import sys, re
kimg_path, vb, here = sys.argv[1:4]
sys.path.insert(0, here)
import kernel_abi_diff as k, vbimg2
kimg = k.load_kernel(kimg_path)
kver = k.banner(kimg).split()[0] if k.banner(kimg) != "?" else ""
try:
    cfg = k.pick(k.embedded_config(kimg))
except SystemExit:
    cfg = {}

info = vbimg2.parse_image(vb)
frag = [f for f in info["frags"] if f["type"] == 2][0]
ents = vbimg2.cpio_parse(vbimg2.lz4_legacy_decompress(frag["data"]))
vers = set()
for e in ents:
    if e["name"].endswith(".ko"):
        b = e["body"]; i = b.find(b"vermagic=")
        if i >= 0:
            vers.add(b[i+9:b.find(b"\0", i)].decode(errors="replace").split()[0])

risk = []
if cfg.get("CONFIG_CFI_FORCE_SKIP_CHECK") == "y":
    risk.append("CFI_FORCE_SKIP_CHECK (mengubah ABI)")
if cfg.get("CONFIG_SHADOW_CALL_STACK") == "y":
    risk.append("SHADOW_CALL_STACK (mengubah ABI)")
if cfg.get("CONFIG_CLANG_VERSION") and int(cfg["CONFIG_CLANG_VERSION"]) >= 230000:
    risk.append("Clang %s (genksyms beda)" % cfg["CONFIG_CLANG_VERSION"])
if cfg.get("CONFIG_KSU_SUSFS") == "y":
    risk.append("SuSFS (patch kernel)")

match = any(kver == v for v in vers)
print("  versi kernel custom : %s" % (kver or "?"))
print("  versi modul recovery: %s" % ", ".join(sorted(vers)))
if match and not risk:
    print("  STATUS: BISA DIPAKAI (versi sama, KMI relatif aman)")
elif match and risk:
    print("  STATUS: BERISIKO — versi sama tapi ABI diubah:")
    for r in risk: print("    -", r)
else:
    print("  STATUS: TIDAK BISA DIPAKAI — versi kernel != modul recovery")
    for r in risk: print("    -", r)
print()
print("  Kalau ditolak, modul .ko harus diambil dari build kernel yang sama.")
print("  Zip GKI generik biasanya do.modules=0 (tanpa modul vendor MT6789).")
PY
