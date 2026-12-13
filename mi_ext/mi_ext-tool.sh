#!/system/bin/sh
# =============================================================================
# mi_ext-tool.sh - helper partisi mi_ext (Xiaomi HyperOS) untuk recovery
#                  tanzanite / Redmi Note 14 4G (MT6789)
#
# FAKTA PARTISI (diverifikasi dari HyperOS 3 OS3.0.305.0.WOGMIXM):
#   * mi_ext BUKAN partisi fisik. Tidak ada "mi_ext" di GPT dan tidak ada
#     images/mi_ext.img di ROM fastboot. flash_all.sh hanya menulis `super`.
#   * mi_ext adalah partisi LOGICAL di dalam `super`, slotted (mi_ext_a/_b),
#     filesystem ext4 (varian lama) atau erofs, di-verifikasi AVB lewat
#     `vbmeta` (flag avb=vbmeta).
#   * HyperOS me-mount-nya di /mnt/vendor/mi_ext lalu bind ke /mi_ext, dan
#     memakainya sebagai lowerdir overlay untuk /product/{app,priv-app,overlay,
#     framework,lib,lib64,bin,media,opcust}. Kalau partisi ini hilang/isi salah,
#     HyperOS tetap boot tetapi overlay Xiaomi hilang (app/priv-app force close).
#   * TWRP menurunkan nama partisi logical dari MOUNT POINT
#     (Get_Bare_Partition_Name), jadi mount point wajib "/mi_ext".
#     Dengan "/mnt/vendor/mi_ext" TWRP mencari "mnt/vendor/mi_ext_a" dan
#     partisi dibuang dari daftar -> tidak bisa mount, backup, atau flash.
#
# Pemakaian (dari Terminal TWRP / adb shell):
#   mi_ext-tool.sh status            ringkasan: ada/tidak, device, ukuran, fs
#   mi_ext-tool.sh mount             mount ke /mi_ext (read-only)
#   mi_ext-tool.sh umount            unmount
#   mi_ext-tool.sh backup <file>     dump isi partisi ke file .img
#   mi_ext-tool.sh flash <file.img>  tulis .img ke partisi (cek ukuran dulu)
#   mi_ext-tool.sh boot              dipanggil init: bikin symlink by-name
# =============================================================================

LOG=/tmp/mi_ext.log
SLOT="$(getprop ro.boot.slot_suffix)"
SUPER=/dev/block/by-name/super
MP=/mi_ext

log() {
	echo "I:mi_ext: $*" >>"$LOG"
	[ -t 1 ] && echo "mi_ext: $*" || echo "mi_ext: $*"
}

die() { log "ERROR: $*"; exit 1; }

# Kandidat device, urut dari yang paling spesifik.
dev_candidates() {
	echo "/dev/block/mapper/mi_ext${SLOT}"
	echo "/dev/block/mapper/mi_ext"
	echo "/dev/block/by-name/mi_ext"
}

find_dev() {
	for d in $(dev_candidates); do
		[ -b "$d" ] && { echo "$d"; return 0; }
	done
	return 1
}

dev_size() {
	toybox blockdev --getsize64 "$1" 2>/dev/null || echo 0
}

dev_fs() {
	toybox blkid "$1" 2>/dev/null | sed -n 's/.*TYPE="\([^"]*\)".*/\1/p'
}

# Apakah mi_ext ada di metadata super? (butuh lptools)
in_super() {
	[ -b "$SUPER" ] || return 1
	lptools lpdump "$SUPER" 2>/dev/null | grep -qi "mi_ext"
}

cmd_status() {
	log "slot='${SLOT:-<none>}'"
	if [ -b "$SUPER" ]; then
		log "super: ada ($(dev_size "$SUPER") byte)"
	else
		log "super: TIDAK ADA"
	fi

	if in_super; then
		log "metadata super: mi_ext ditemukan"
	else
		log "metadata super: mi_ext TIDAK ditemukan (kondisi ROM AOSP/GSI)"
	fi

	dev="$(find_dev)" || {
		log "device: tidak ada (mapper maupun by-name kosong)"
		log "  -> ini normal kalau super berisi ROM AOSP (tanpa mi_ext)."
		log "  -> untuk HyperOS: flash dulu images/super.img (menu Install > Install Image > Super),"
		log "     lalu reboot ke recovery supaya metadata dibaca ulang."
		return 1
	}
	log "device: $dev"
	log "ukuran: $(dev_size "$dev") byte"
	fs="$(dev_fs "$dev")"
	log "filesystem: ${fs:-<tidak terbaca>}"
	if mount | grep -q " $MP "; then
		log "mount: aktif di $MP"
	else
		log "mount: belum di-mount"
	fi
	return 0
}

cmd_mount() {
	dev="$(find_dev)" || die "mi_ext tidak ada. Flash super.img HyperOS dulu, lalu reboot recovery."
	mkdir -p "$MP"
	if mount | grep -q " $MP "; then
		log "sudah ter-mount di $MP"
		return 0
	fi
	if mount -t auto -o ro "$dev" "$MP" 2>>"$LOG"; then
		log "ter-mount: $dev -> $MP (ro)"
	else
		die "gagal mount $dev ke $MP (lihat $LOG)"
	fi
}

cmd_umount() {
	umount "$MP" 2>>"$LOG" && log "unmount $MP" || log "tidak ter-mount"
}

cmd_backup() {
	out="$1"
	[ -n "$out" ] || die "pakai: mi_ext-tool.sh backup /sdcard/mi_ext.img"
	dev="$(find_dev)" || die "mi_ext tidak ada, tidak ada yang bisa di-backup"
	size="$(dev_size "$dev")"
	log "backup $dev ($size byte) -> $out"
	dd if="$dev" of="$out" bs=1M 2>>"$LOG" || die "dd gagal"
	sync
	log "selesai: $out ($(toybox stat -c %s "$out" 2>/dev/null) byte)"
}

cmd_flash() {
	img="$1"
	[ -n "$img" ] || die "pakai: mi_ext-tool.sh flash /sdcard/mi_ext.img"
	[ -f "$img" ] || die "file tidak ada: $img"

	dev="$(find_dev)" || {
		log "mi_ext tidak ada di perangkat ini."
		log "Kalau kamu datang dari ROM AOSP: partisi mi_ext memang belum ada."
		log "Jangan flash mi_ext.img sendirian - flash images/super.img HyperOS"
		log "(menu Install > Install Image > pilih Super), lalu reboot recovery."
		exit 1
	}

	part_size="$(dev_size "$dev")"
	img_size="$(toybox stat -c %s "$img" 2>/dev/null || echo 0)"
	sparse=0
	# magic sparse Android: 3a ff 26 ed (little endian 0xed26ff3a)
	magic="$(toybox dd if="$img" bs=4 count=1 2>/dev/null | toybox od -An -tx1 | tr -d ' \n')"
	[ "$magic" = "3aff26ed" ] && sparse=1

	log "target: $dev ($part_size byte)"
	if [ "$sparse" = "1" ]; then
		log "image: $img (sparse, $(toybox stat -c %s "$img") byte di disk)"
	else
		log "image: $img ($img_size byte)"
	fi

	if [ "$sparse" = "0" ] && [ "$img_size" -gt "$part_size" ]; then
		log "GAGAL: image lebih besar dari partisi ($img_size > $part_size)."
		log "Ini biasanya mi_ext.img dari versi HyperOS lain. Ukuran partisi"
		log "logical hanya bisa berubah lewat super.img, bukan lewat flash image."
		exit 1
	fi

	if mount | grep -q " $MP "; then
		umount "$MP" 2>>"$LOG"
	fi

	if [ "$sparse" = "1" ]; then
		log "menulis (simg2img) ..."
		simg2img "$img" "$dev" 2>>"$LOG" || die "simg2img gagal (lihat $LOG)"
	else
		log "menulis (dd) ..."
		dd if="$img" of="$dev" bs=1M 2>>"$LOG" || die "dd gagal (lihat $LOG)"
	fi
	sync
	log "selesai. Cek: mi_ext-tool.sh status"
}

# Dipanggil init (on boot): siapkan symlink supaya zip/script yang memakai
# /dev/block/by-name/mi_ext atau /dev/block/bootdevice/by-name/mi_ext tetap
# jalan. Tidak mengubah apa pun kalau mi_ext memang tidak ada (ROM AOSP).
cmd_boot() {
	# Tunggu node mapper muncul. TWRP baru mapping partisi logical setelah
	# init selesai, jadi service ini sengaja polling (maks ~15 detik) dan
	# tidak pernah menggantung proses init.
	i=0
	while [ $i -lt 75 ]; do
		[ -b "/dev/block/mapper/mi_ext${SLOT}" ] && break
		[ -b /dev/block/mapper/mi_ext ] && break
		[ -b /dev/block/by-name/mi_ext ] && break
		toybox sleep 0.2
		i=$((i + 1))
	done
	dev="$(find_dev)" || { log "boot: mi_ext tidak ada (AOSP/GSI), dilewati"; return 0; }

	# /dev/block/by-name/mi_ext
	if [ ! -e /dev/block/by-name/mi_ext ]; then
		ln -sf "$dev" /dev/block/by-name/mi_ext 2>>"$LOG" \
			&& log "boot: symlink by-name/mi_ext -> $dev"
	fi
	# /dev/block/bootdevice/by-name/mi_ext (dipakai banyak zip ROM)
	if [ ! -e /dev/block/bootdevice ]; then
		mkdir -p /dev/block/bootdevice 2>>"$LOG"
	fi
	if [ -d /dev/block/bootdevice ] && [ ! -e /dev/block/bootdevice/by-name/mi_ext ]; then
		mkdir -p /dev/block/bootdevice/by-name 2>>"$LOG"
		ln -sf "$dev" /dev/block/bootdevice/by-name/mi_ext 2>>"$LOG" \
			&& log "boot: symlink bootdevice/by-name/mi_ext -> $dev"
	fi
	return 0
}

case "$1" in
	status) cmd_status ;;
	mount)  cmd_mount ;;
	umount) cmd_umount ;;
	backup) shift; cmd_backup "$@" ;;
	flash)  shift; cmd_flash "$@" ;;
	boot)   cmd_boot ;;
	*)
		echo "mi_ext-tool.sh - helper mi_ext untuk recovery tanzanite"
		echo "  status | mount | umount | backup <file.img> | flash <file.img>"
		;;
esac
