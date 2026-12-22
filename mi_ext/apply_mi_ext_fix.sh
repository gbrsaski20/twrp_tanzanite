#!/usr/bin/env bash
# =============================================================================
# apply_mi_ext_fix.sh - patch device tree recovery tanzanite supaya mi_ext
#                       (HyperOS) bisa di-mount, di-backup, dan di-flash.
#
# Pakai:
#   ./apply_mi_ext_fix.sh [path/ke/device/xiaomi/tanzanite]
#   default: device/xiaomi/tanzanite (relatif ke root source tree)
#
# Idempoten: aman dijalankan berulang (CI + build lokal).
# =============================================================================
set -e

DT="${1:-device/xiaomi/tanzanite}"
HERE="$(cd "$(dirname "$0")" && pwd)"

[ -d "$DT" ] || { echo "ERROR: device tree tidak ditemukan: $DT" >&2; exit 1; }

FSTAB="$DT/recovery/root/system/etc/recovery.fstab"
FLAGS="$DT/recovery/root/system/etc/twrp.flags"
INITRC="$DT/recovery/root/init.recovery.mt6789.rc"
BINDIR="$DT/recovery/root/system/bin"

for f in "$FSTAB" "$FLAGS" "$INITRC"; do
	[ -f "$f" ] || { echo "ERROR: file tidak ada: $f" >&2; exit 1; }
done

echo "== mi_ext fix: $DT =="

# -----------------------------------------------------------------------------
# 1. recovery.fstab
#    mi_ext harus punya mount point /mi_ext. TWRP menurunkan nama partisi
#    logical dari mount point (Get_Bare_Partition_Name), jadi
#    "/mnt/vendor/mi_ext" -> nama "mnt/vendor/mi_ext_a" -> gagal mapping dan
#    partisi dibuang dari daftar.
# -----------------------------------------------------------------------------
python3 - "$FSTAB" <<'PY'
import sys, re
p = sys.argv[1]
src = open(p, encoding="utf-8").read()
block = """# >>> mi_ext fix (HyperOS)
# mi_ext = partisi logical di dalam super (slotted: mi_ext_a/_b).
# Mount point WAJIB /mi_ext: TWRP memakai mount point sebagai nama partisi
# logical. HyperOS sendiri mount di /mnt/vendor/mi_ext lalu bind ke /mi_ext.
# avb=vbmeta & first_stage_mount dipertahankan agar sama dengan fstab ROM.
mi_ext          /mi_ext                     ext4       ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
mi_ext          /mi_ext                     erofs      ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
# <<< mi_ext fix
"""
# buang blok lama (termasuk blok hasil patch sebelumnya)
src = re.sub(r"# >>> mi_ext fix.*?# <<< mi_ext fix\n\n?", "", src, flags=re.S)
# buang baris mi_ext lama apa pun mount point-nya
src = "\n".join(l for l in src.splitlines() if not re.match(r"^mi_ext\s", l)) + "\n"
# sisipkan sebelum bagian Userdata
idx = src.find("# Userdata")
if idx == -1:
    src = src.rstrip("\n") + "\n\n" + block
else:
    src = src[:idx] + block + "\n" + src[idx:]
open(p, "w", encoding="utf-8").write(src)
print("  fstab   : mi_ext -> /mi_ext (logical, slotselect)")
PY

# -----------------------------------------------------------------------------
# 2. twrp.flags
#    Entri mount supaya mi_ext muncul di menu Mount, bisa di-backup sebagai
#    image, dan bisa jadi target "Install Image".
# -----------------------------------------------------------------------------
python3 - "$FLAGS" <<'PY'
import sys, re
p = sys.argv[1]
src = open(p, encoding="utf-8").read()
if "/mi_ext " in src and "mi_ext fix" in src:
    print("  flags   : sudah dipatch")
    raise SystemExit
entry = """# >>> mi_ext fix (HyperOS)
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
# hapus blok patch lama
src = re.sub(r"# >>> mi_ext fix.*?# <<< mi_ext fix\n\n?", "", src, flags=re.S)
idx = src.find("# Images")
if idx == -1:
    src = src.rstrip("\n") + "\n\n" + entry
else:
    src = src[:idx] + entry + "\n" + src[idx:]
open(p, "w", encoding="utf-8").write(src)
print("  flags   : tambah /mi_ext (display, logical) + /mi_ext_image tetap untuk flash")
PY

# -----------------------------------------------------------------------------
# 2b. first-stage fstab (pola OrangeFox emerald)
#     First-stage init memetakan partisi logical dari fstab ini. Tanpa entri
#     mi_ext di sini, /mnt/vendor/mi_ext dan bind /mi_ext tidak pernah dibuat
#     oleh first-stage, sehingga zip ROM HyperOS yang menulis ke mi_ext gagal
#     dan overlay Xiaomi tidak ter-mount saat recovery dipakai flashing.
#     nofail: ROM AOSP/GSI yang tidak punya mi_ext tidak terpengaruh.
# -----------------------------------------------------------------------------
FSTAGE="$DT/recovery/root/first_stage_ramdisk/fstab.mt6789"
if [ -f "$FSTAGE" ]; then
python3 - "$FSTAGE" <<'PY'
import sys, re
p = sys.argv[1]
src = open(p, encoding="utf-8").read()
block = """# >>> mi_ext first-stage (HyperOS)
# Pola sama dengan OrangeFox emerald: mi_ext partisi logical di super
# (mi_ext_a/_b). First-stage init memetakan & me-mount di /mnt/vendor/mi_ext
# lalu bind ke /mi_ext, sehingga /mi_ext sudah ada sebelum TWRP jalan dan
# zip ROM HyperOS yang menulis ke mi_ext berhasil. nofail: ROM AOSP/GSI yang
# tidak punya mi_ext tetap boot normal.
mi_ext          /mnt/vendor/mi_ext          erofs      ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
mi_ext          /mnt/vendor/mi_ext          ext4       ro      wait,slotselect,avb=vbmeta,logical,first_stage_mount,nofail
/mnt/vendor/mi_ext /mi_ext                  erofs      ro,bind wait,nofail
/mnt/vendor/mi_ext /mi_ext                  ext4       ro,bind wait,nofail
# <<< mi_ext first-stage
"""
src = re.sub(r"# >>> mi_ext first-stage.*?# <<< mi_ext first-stage\n\n?", "", src, flags=re.S)
lines = []
for l in src.splitlines():
    s = l.strip()
    if s.startswith("mi_ext "):
        continue
    if s.startswith("/mnt/vendor/mi_ext ") and " /mi_ext " in s:
        continue
    lines.append(l)
lines = "\n".join(lines).splitlines()
idx = next((i for i, l in enumerate(lines) if l.startswith("vendor_dlkm ")), None)
blk = block.rstrip("\n").splitlines()
if idx is None:
    lines = lines + [""] + blk
else:
    lines = lines[:idx] + blk + [""] + lines[idx:]
open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("  fstab-1 : mi_ext logical + bind /mi_ext")
PY
else
	echo "  fstab-1 : first_stage_ramdisk/fstab.mt6789 tidak ada, dilewati"
fi

# -----------------------------------------------------------------------------
# 3. init: layanan kecil saat boot untuk menyiapkan symlink by-name/mi_ext
# -----------------------------------------------------------------------------
if grep -q "mi_ext_boot" "$INITRC"; then
	echo "  init.rc : sudah dipatch"
else
	cat >>"$INITRC" <<'EOF'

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
EOF
	echo "  init.rc : tambah service mi_ext_boot"
fi

# -----------------------------------------------------------------------------
# 4. tool
# -----------------------------------------------------------------------------
install -D -m 0755 "$HERE/mi_ext-tool.sh" "$BINDIR/mi_ext-tool.sh"
echo "  tool    : $BINDIR/mi_ext-tool.sh"

# jaga line ending LF (CRLF bikin init gagal parse)
sed -i 's/\r$//' "$FSTAB" "$FLAGS" "$INITRC" "$BINDIR/mi_ext-tool.sh"
[ -f "$FSTAGE" ] && sed -i 's/\r$//' "$FSTAGE"

echo "== selesai =="
