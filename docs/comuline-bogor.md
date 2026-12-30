# Jadwal harian Lin Bogor via Comuline

Di tab **Halte**, buka **Jadwal via Comuline · Lin Bogor**, lalu pilih stasiun. Aplikasi membuka tanggal hari ini di Asia/Jakarta. Pengguna dapat memilih tanggal arsip yang tersedia. Tanggal tanpa baris memiliki status data belum tersedia. Kegagalan menghubungi penyedia menampilkan tombol coba lagi.

JDTrack membaca `GET https://api.comuline.com/v1/schedule/{station_id}` melalui `GET /api/comuline/bogor/{station}` saat panel dibuka. Cache per stasiun bertahan lima menit. Kode stasiun mengikuti 27 stasiun Bogor termasuk PDRG, CBN dan NMO. Filter stasiun, nama lin dan tujuan menghindari menampilkan perjalanan lintas lain atau keberangkatan dari terminal akhir.

Tanggal dan jam berasal dari `departs_at` dengan offset zona waktu, dikonversi ke WIB. `arrives_at` adalah waktu di tujuan akhir. Data yang tersedia hanya mendukung tampilan keberangkatan bertanggal. Kalender hari libur, posisi GPS dan status perjalanan aktual memerlukan sumber terpisah. Pemeriksaan Nambo menemukan 12 baris bertanggal 13 November 2024 dan 16 baris bertanggal 30 Maret 2025. Respons penyedia dapat berubah.

Integrasi ini berjalan tanpa migrasi, penulisan ke basis data, atau pembangunan ulang snapshot. Provenance CSV Bogor tetap `synthetic_estimate`. Jika dirilis kelak, perbarui API dan frontend bersama. Rencana promosi GAPEKA serta penggantian data simulator tetap terpisah.

[Kontrak endpoint Comuline](https://github.com/comuline/api/blob/ca6f7656d69a25e511fea3e437070cf53846d5a1/src/modules/v1/schedule/schedule.controller.ts) · [Skema waktu dan stasiun](https://github.com/comuline/api/blob/ca6f7656d69a25e511fea3e437070cf53846d5a1/src/modules/v1/schedule/schedule.schema.ts)
