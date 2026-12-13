#!/usr/bin/env bash
# =============================================================================
# check_kernel_compat.sh - cek apakah kernel custom bisa dipakai recovery ini
# =============================================================================
#
# Recovery tanzanite tinggal di vendor_boot dan TIDAK membawa kernel. Kernel
# diambil dari boot.img. Modul layar/touch/storage (.ko) ada di ramdisk
# recovery dan terikat ke vermagic + CRC simbol kernel tempat modul itu
# dibangun. Kalau boot.img diganti kernel lain (mis. Scarlet 5.10.276 +
# SUSFS + KernelSU-Next), modul lama ditolak -> recovery layar hitam.
#
# Skrip ini menjawab: apakah kernel di <boot.img|anykernel.zip> bisa
# menjalankan modul yang sekarang ada di recovery image?
#
# Pakai:
#   ./tools/check_kernel_compat.sh <boot.img|anykernel.zip> [vendor_boot_recovery.img]
# =============================================================================
set -eu

KERNEL=${1:?kasih boot.img atau zip AnyKernel kernel custom}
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
    echo "[1/3] Mengambil boot.img dari zip..."
    unzip -o -q "$KERNEL" -d "$TMP/zip"
    BOOT=$(find "$TMP/zip" -type f \( -iname 'boot.img' -o -iname 'kernel.img' \) | head -1 || true)
    [ -n "$BOOT" ] || { echo "ERROR: zip tidak berisi boot.img/kernel.img"; exit 1; }
    MODDIR=$(find "$TMP/zip" -type f -name '*.ko' | head -1 || true)
    ;;
  *)
    BOOT=$KERNEL
    ;;
esac

# --- 2. versi kernel custom ---------------------------------------------------
echo "[2/3] Informasi kernel custom (dari boot.img):"
python3 "$HERE/kernel_info.py" --boot "$BOOT" || true
echo

# --- 3. vermagic kernel custom vs modul di recovery ---------------------------
echo "[3/3] Vermagic modul .ko di recovery image vs kernel custom:"
python3 - "$BOOT" "$VB" "$HERE" <<'PY'
import sys, os, re
boot, vb, here = sys.argv[1:4]
sys.path.insert(0, here)
import vbimg2

def vermagic_from_kernel(path):
    d = open(path, "rb").read()
    # cari string versi kernel Linux (baris pertama uname)
    m = re.search(rb"\b[0-9]+\.[0-9]+\.[0-9]+[-A-Za-z0-9_.+]*", d[:0x20000])
    return m.group().decode(errors="replace") if m else "?"

info = vbimg2.parse_image(vb)
frag = [f for f in info["frags"] if f["type"] == 2][0]
ents = vbimg2.cpio_parse(vbimg2.lz4_legacy_decompress(frag["data"]))
mods = [e for e in ents if e["name"].endswith(".ko")]

ver = {}
for e in mods:
    b = e["body"]
    i = b.find(b"vermagic=")
    if i < 0:
        continue
    v = b[i + 9:b.find(b"\0", i)].decode(errors="replace")
    ver[v] = ver.get(v, 0) + 1

kver = vermagic_from_kernel(boot)
print("  kernel custom      :", kver)
print("  modul di recovery  :", len(mods), "buah,", len(ver), "vermagic berbeda")
for v, n in ver.items():
    mark = "MATCH" if v.split()[0] == kver.split()[0] else "BEDA "
    print("   [%s] x%-4d %s" % (mark, n, v))
PY
echo

if [ -n "$MODDIR" ]; then
  echo "Modul .ko dari zip: ditemukan di $MODDIR"
  echo "  -> bisa dipakai rebuild: MODULES=<folder> ./tools/rebuild_a17.sh ..."
else
  echo "CATATAN: zip tidak menyertakan modul .ko."
  echo "  GKI generik TIDAK membawa modul vendor MT6789 (layar/touch/storage)."
  echo "  Kalau versi kernel custom beda jauh dari modul recovery, recovery"
  echo "  harus dirakit ulang dari source kernel yang sama (MODULES=<folder>)."
fi
echo
echo "Kesimpulan:"
echo "  - versi kernel == versi modul & KMI sama -> modul jalan"
echo "  - CRC simbol beda (SUSFS/KSU/Clang beda) -> modul ditolak, layar hitam"
echo "  - kernel beda device (non-mt6789)        -> pasti ditolak"
