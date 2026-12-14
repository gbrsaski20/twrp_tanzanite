# Recovery untuk Redmi Note 14 4G

<div align="center">

**TWRP & OrangeFox · codename `tanzanite` · maintainer [@gbrsaski20](https://github.com/gbrsaski20)**

[![Build TWRP](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build.yml/badge.svg)](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build.yml)
[![Build OrangeFox](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build-orangefox.yml/badge.svg)](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build-orangefox.yml)
[![Device](https://img.shields.io/badge/device-tanzanite-2ea44f)](https://github.com/gbrsaski20/twrp_tanzanite)
[![Android](https://img.shields.io/badge/Android-14%20%2F%2017-3ddc84?logo=android&logoColor=white)](https://www.android.com/)

</div>

Build recovery `vendor_boot.img` untuk **Xiaomi Redmi Note 14 4G** langsung melalui GitHub Actions. Source disinkronkan dari tree perangkat dan manifest upstream; workflow menyertakan penyesuaian baterai recovery untuk perangkat ini.

> **Perhatian:** image ini hanya untuk Redmi Note 14 4G dengan codename `tanzanite`. Jangan flash ke model lain. Modifikasi partisi berisiko; baca [panduan flash](flash_instructions.txt) dan pastikan file yang diunduh berasal dari build yang benar.

## Pilih recovery

| Recovery | Build | Hasil |
| --- | --- | --- |
| **TWRP** | [Buka workflow TWRP](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build.yml) | Artifact `vendor_boot_twrp_tanzanite` |
| **OrangeFox R12.0** | [Buka workflow OrangeFox](https://github.com/gbrsaski20/twrp_tanzanite/actions/workflows/build-orangefox.yml) | Artifact mengikuti opsi build; dengan battery fix: `vendor_boot_orangefox_tanzanite_gbrsaski20.img` |

### Cara build dan download

1. Buka workflow yang diinginkan dari tabel, lalu pilih **Run workflow** pada branch `main`.
2. Untuk OrangeFox, gunakan branch `12.1` dan biarkan **battery fix** aktif (`on`).
3. Tunggu sampai status run hijau, lalu buka halaman run tersebut.
4. Unduh ZIP pada bagian **Artifacts**, kemudian ekstrak image-nya.

> Build membutuhkan waktu dan kuota GitHub Actions yang cukup. Run yang gagal tidak menghasilkan image yang siap dipakai.

## Flash

Image recovery berada di partisi `vendor_boot`. Ikuti langkah dan perintah khusus perangkat di **[flash_instructions.txt](flash_instructions.txt)**. Jangan menebak nama partisi atau memakai image dari workflow lain. Setelah flash, reboot langsung ke recovery untuk memastikan image terpasang.

## Dukungan Android 17 (dekripsi)

ROM Android 17 (mis. `ota-halcyon_tanzanite-17.0-...`, SDK 37) memakai
`/data` FBE v2 + `inlinecrypt_optimized`, `keydirectory=/metadata/vold/metadata_encryption`,
keymint AIDL V3/V4, dan TA TEE baru (OTA ikut mem-flash partisi `tee`).

Patch A17 di repo ini:

| File | Isi |
| --- | --- |
| `a17/fstab.mt6789` | fstab first-stage persis dari `vendor_boot` A17 |
| `a17/boardconfig-a17.mk` | flag kripto: `TW_INCLUDE_FBE_METADATA_DECRYPT`, `TW_USE_FSCRYPT_POLICY=2`, dst. |
| `a17/init.append.rc` | fragmen init (di-append): keymint dari `servicemanager.ready` + `crypto-diag` |
| `a17/root/system/bin/crypto-diag.sh` | tulis `/tmp/crypto-diag.log` untuk diagnosis |
| `a17/root/system/bin/format-data.sh` | format `/data` manual (`--wipe-metadata` opsional) |
| `tools/repack_vendor_boot.py` | rakit `vendor_boot` recovery di atas basis A17 (fstab + 217 modul A17) |
| `tools/pull_a17_stack.sh` | tarik stack TEE/keymint dari ROM A17 di HP ke `a17/prebuilt/vendor/` |

Workflow **TWRP** dan **OrangeFox** sama-sama menjalankan langkah
**Patch device tree (A17 crypto)**. Kalau tombol *Format Data* di OrangeFox
gagal, lihat bagian 4 di dokumen analisis — format manualnya:

```
sh /system/bin/format-data.sh                  # /data saja
sh /system/bin/format-data.sh --wipe-metadata  # + buang kunci metadata
```

Analisis lengkap, urutan pengerjaan, dan batasannya ada di
**[a17/README-A17.md](a17/README-A17.md)**.

Setelah flash, ambil bukti dekripsi dengan:

```
adb pull /tmp/crypto-diag.log
```

## Partisi mi_ext (HyperOS)

`mi_ext` sering disalahpahami sebagai partisi fisik. Di HyperOS 3
(`OS3.0.305.0.WOGMIXM`) **tidak ada** `images/mi_ext.img`; `flash_all.sh`
hanya menulis `super`. Dari payload OTA, `mi_ext` muncul sebagai partisi
logical di grup `super`, bersama `system`, `system_ext`, `vendor`, `product`,
`vendor_dlkm`, dan `odm_dlkm`.

| Properti | Nilai |
| --- | --- |
| Jenis | logical di dalam `super`, slotted (`mi_ext_a` / `mi_ext_b`) |
| Filesystem | `ext4` (sebagian build `erofs`) |
| AVB | `avb=vbmeta` (diverifikasi lewat `vbmeta`) |
| Mount HyperOS | `/mnt/vendor/mi_ext`, lalu bind ke `/mi_ext` |
| Fungsi | lowerdir overlay untuk `/product/{app,priv-app,overlay,framework,lib,lib64,bin,media,opcust}` |

Kalau partisi ini hilang atau isinya tidak cocok, HyperOS masih boot tetapi
overlay Xiaomi hilang: aplikasi sistem dan priv-app bisa force close.

### Kenapa sebelumnya tidak bisa di-mount

TWRP menurunkan nama partisi logical dari **mount point**
(`TWPartitionManager::Get_Bare_Partition_Name`). Entri fstab lama memakai
`/mnt/vendor/mi_ext`, sehingga TWRP mencari partisi bernama
`mnt/vendor/mi_ext_a` — tidak ada di metadata super. `Prepare_Super_Volume`
gagal, lalu partisi dibuang dari daftar (`goto clear`). Efeknya: `mi_ext`
tidak muncul di menu Mount, tidak bisa di-backup, dan tidak bisa jadi target
*Install Image*. Entri `/mi_ext_image` yang menunjuk `/dev/block/mapper/mi_ext`
hanya bekerja kalau node mapper sudah dibuat lebih dulu.

### Perbaikan

| File | Perubahan |
| --- | --- |
| `recovery.fstab` | mount point `mi_ext` → `/mi_ext`, tetap `logical,slotselect,avb=vbmeta` |
| `twrp.flags` | entri `/mi_ext` (`logical;slotselect;backup=1`) untuk mount; `/mi_ext_image` tetap jadi target *Install Image* |
| `init.recovery.mt6789.rc` | service `mi_ext_boot` (symlink `by-name/mi_ext`) |
| `system/bin/mi_ext-tool.sh` | tool status / mount / backup / flash |
| `mi_ext/patch_image_mi_ext.py` | patch image hasil build langsung di ramdisk (tanpa build ulang) |
| `tools/check_kernel_compat.sh` | cek apakah kernel custom (Scarlet/SuSFS) bisa dipakai recovery ini |
| `tools/patch_susfs_gki.py` | varian image: jangan paksa modul ramdisk saat kernel GKI/SuSFS |

Semua diterapkan otomatis oleh `mi_ext/apply_mi_ext_fix.sh`, dipanggil
workflow TWRP & OrangeFox dan `build_twrp_tanzanite.sh`.

### Patch image hasil build (tanpa build ulang)

Kalau hanya ingin memperbaiki image yang sudah ada (mis. hasil release CI),
jangan menimpa `init.recovery.mt6789.rc` dengan versi device tree: image hasil
build sudah berisi tambahan dari workflow (battfix, crypto A17,
`crypto-hal-start`, `pstore-dump`, flashlight). Timpa file = service itu hilang.

`mi_ext/patch_image_mi_ext.py` mengedit isi ramdisk secara **in-place**:

```bash
python3 mi_ext/patch_image_mi_ext.py \
    --img vendor_boot_twrp_tanzanite.img \
    --out vendor_boot_twrp_tanzanite_mi_ext.img
```

Yang diubah hanya: `recovery.fstab`, `twrp.flags`, append service
`mi_ext_boot` di init rc, dan tambah `system/bin/mi_ext-tool.sh`. Semua entri
lain (termasuk tema, branding, dan service CI) dibiarkan apa adanya.

### Pemakaian di recovery

```
mi_ext-tool.sh status              # ada/tidak, device, ukuran, fs
mi_ext-tool.sh mount               # mount ke /mi_ext (ro)
mi_ext-tool.sh backup /sdcard/mi_ext.img
mi_ext-tool.sh flash /sdcard/mi_ext.img
```

### Urutan flashing yang benar

| Dari → ke | Langkah |
| --- | --- |
| HyperOS → AOSP | flash ROM AOSP seperti biasa (super baru tidak punya `mi_ext`; entri otomatis hilang, ini normal) |
| AOSP → HyperOS | **Install Image → Super** (`images/super.img`), reboot recovery, baru flash `boot`/`vendor_boot`/`vbmeta`/`dtbo` HyperOS |
| Ganti versi HyperOS | sama: `super.img` dulu, karena ukuran `mi_ext` ikut berubah di metadata |

`mi_ext.img` **tidak bisa** di-flash sendirian kalau partisinya belum ada di
super — ukuran partisi logical hanya berubah lewat `super.img`. Tool ini akan
menolak dengan pesan yang jelas, bukan gagal diam-diam.

## Penyesuaian baterai

Recovery menyertakan `battfixd`, yang menghitung perkiraan SOC dari tegangan dan arus baterai, menampilkan nilainya di recovery, serta menyiapkan seed RTC untuk boot Android berikutnya. Perubahan ini ditujukan untuk kasus persentase baterai meloncat setelah reboot dari recovery.

Build OrangeFox berikutnya menyertakan bridge flashlight MT6789: tombol flashlight diarahkan ke node driver khusus perangkat melalui file kontrol recovery. Perlu diuji kembali pada perangkat setelah image baru terpasang.

Perbaikan ini masih perlu validasi di perangkat, terutama pada boot sistem pertama setelah recovery dan saat baterai rendah. **Belum ada jaminan semua kondisi sudah teratasi.** Catatan investigasi, logika, dan langkah diagnosis tersedia di **[BATTERY.md](BATTERY.md)** dan **[RESEARCH-battery-gauge.md](RESEARCH-battery-gauge.md)**.

## Spesifikasi perangkat

| | |
| --- | --- |
| Perangkat | Xiaomi Redmi Note 14 4G |
| Codename | `tanzanite` |
| Chipset | MediaTek Helio G99 Ultra · MT6789 |
| Platform | Android 14 / 17 · vendor boot v4 |
| Recovery | TWRP 12.1 / OrangeFox R12.0 |

## Sumber upstream

- [Recovery device tree](https://github.com/puuuuh/recovery_device_xiaomi_tanzanite) · branch `12.1_aosp`
- [Prebuilt kernel](https://github.com/puuuuh/android_device_xiaomi_tanzanite-kernel) · branch `vanilla`
- [TWRP manifest](https://github.com/minimal-manifest-twrp/platform_manifest_twrp_aosp) · branch `twrp-12.1`
- [OrangeFox sync](https://gitlab.com/OrangeFox/sync) · branch `fox_12.1`

## Laporkan masalah

Sertakan nama recovery, status dan tautan run Actions, versi yang tampil di layar recovery, serta log yang relevan. Untuk masalah baterai, lihat prosedur pengambilan log di [BATTERY.md](BATTERY.md). Jangan unggah informasi pribadi dari log.
