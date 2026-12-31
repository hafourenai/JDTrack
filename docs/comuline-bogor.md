# Jadwal Lin Bogor via Comuline

Panel di tab **Halte** menampilkan jadwal bertanggal dari sumber komunitas pihak ketiga Comuline. JDTrack tidak berafiliasi dengan KAI Commuter. Data ini bukan posisi langsung dan tidak mencakup keterlambatan aktual atau pembatalan hari libur nasional. Tidak ada klaim lisensi terbuka untuk KAI Commuter atau Comuline.

JDTrack membaca `GET https://api.comuline.com/v1/schedule/{station_id}` melalui `GET /api/comuline/bogor/{station}`. Proxy hanya menerima 27 kode stasiun Bogor setelah trim dan uppercase, menonaktifkan redirect, membatasi respons streaming hingga 2 MiB, dan memakai timeout 8 detik. Snapshot valid (termasuk hasil kosong) berlaku 300 detik. Kegagalan mendapat backoff 45 detik; jika tersedia, snapshot terakhir dikirim dengan `stale: true`. Cache, backoff, dan lock per stasiun ada di memori proses. Lock hanya menggabungkan miss dalam satu proses; tinjau ulang bila container `api` dijalankan dengan beberapa worker.

Tanggal dan jam berasal dari `departs_at` yang wajib memiliki offset zona waktu, lalu dikonversi ke WIB. Filter mempertahankan baris stasiun dan `COMMUTER LINE BOGOR`, serta membuang tujuan yang sama dengan stasiun. `arrives_at` tidak ditampilkan. Jika hari ini tidak memiliki baris dan arsip tersedia, panel memilih arsip terbaru dan menyatakannya sebagai arsip, bukan jadwal aktif.

Probe baca saja pada 2026-12-31 WIB mencocokkan ID stasiun: Bogor 27/27, Tangerang 11/11, Cikarang 19/21, Rangkasbitung 18/19. Stasiun yang diuji hanya memiliki tanggal `2024-11-13` dan `2025-03-30`; respons MRI sekitar 409 KB. Tidak ada tanggal layanan 2026-12-31 di sampel tersebut. Kalender hari libur, posisi GPS, dan status keterlambatan aktual memerlukan sumber lain.

Repo upstream diperiksa pada SHA `ca6f7656d69a25e511fea3e437070cf53846d5a1`, sama dengan SHA yang dipin di tautan kontrak di bawah. Tidak ada file `LICENSE` pada root repo tersebut. README menyebut sinkronisasi harian dari situs PT KAI, namun tidak menyediakan status layanan langsung atau penanda pembatalan hari libur pada schema jadwal.

Integrasi tidak mengubah database, snapshot, route CSV, atau provenance simulator. Provenance CSV Bogor tetap `synthetic_estimate`.

[Kontrak endpoint Comuline](https://github.com/comuline/api/blob/ca6f7656d69a25e511fea3e437070cf53846d5a1/src/modules/v1/schedule/schedule.controller.ts) · [Skema waktu dan stasiun](https://github.com/comuline/api/blob/ca6f7656d69a25e511fea3e437070cf53846d5a1/src/modules/v1/schedule/schedule.schema.ts)
