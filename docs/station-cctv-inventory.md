# CCTV stasiun DJKA: inventaris publik dan diagnosis protokol

Pada 31 Desember 2026, keenam halaman CCTV stasiun yang ditunjukkan pengguna dapat dibuka (HTTP 200). Inventaris tombol publik:

| Stasiun | Jumlah tombol | Label yang ditampilkan |
| --- | ---: | --- |
| Manggarai | 4 | 1 - Manggarai-102, 2 - Manggarai-302, 3 - Manggarai-402, 4 - Manggarai-802 |
| Gambir | 3 | 1 - Peron 1/2, 2 - Peron 5/6, 3 - Peron 3/4 |
| Jakarta Kota | 4 | 1 - Jakarta-Kota-802, 2 - Jakarta-Kota-402, 3 - Jakarta-Kota-502, 4 - Jakarta-Kota-602 |
| Tanah Abang | 2 | 1 - Tanah-Abang-102, 2 - Tanah-Abang-202 |
| Jatinegara | 3 | 1 - Jatinegara-302, 2 - Jatinegara-602, 3 - Jatinegara-702 |
| Bekasi | 2 | 1 - Bekasi-302, 2 - Bekasi-402 |

Sumber: https://cctv-stasiun.kemenhub.go.id/public/stasiun/live/manggarai (ganti slug dengan lima stasiun lain yang tercantum). Label Peron 1/2 dan 3/4 muncul **di Gambir**, bukan di daftar publik Manggarai. Empat ID Manggarai tidak memberi bukti pemetaan nomor peron. Tidak dapat disimpulkan kamera fisik hilang, rusak, private atau dinonaktifkan; hanya daftar publik yang diketahui. Jangan menebak ID baru dari pola angka. Daftar tombol tidak membuktikan stream online.

## Script inventaris

```powershell
cd D:\trafiklive
.\.venv\Scripts\python.exe -m scripts.inspect_station_cctv --station manggarai
.\.venv\Scripts\python.exe -m scripts.inspect_station_cctv --all
.\.venv\Scripts\python.exe -m scripts.inspect_station_cctv --station manggarai --camera Manggarai-102
```

Script hanya melakukan GET halaman yang dipilih; mode `--camera` memeriksa HTML viewer yang benar-benar ditawarkan tombol publik, tidak membuka video. Daftar lengkap mencetak ID, label dan tautan viewer resmi setiap kamera. Request serial dengan jeda; tidak ada retry bila dibatasi (401/403/429), redirect tidak diikuti. Tidak menggunakan cookie dari sesi lain, tidak menebak endpoint, tidak menyimpan video, dan tidak mengubah registry atau VPS.

## Mengapa bukan POST /start-stream kemudian m3u8?

Halaman DJKA mengisi iframe dengan `stream.html?src=...` yang diambil dari kontrol publik. HTML viewer memuat `video-stream.js` lalu `video-rtc.js`; kode klien menggunakan go2rtc WebSocket dengan pilihan WebRTC, MSE, HLS, MJPEG. HLS adalah fallback yang dinegosiasikan melalui WebSocket bila browser mendukungnya. Klien menerima isi playlist lewat pesan WebSocket dan membuat `data:application/vnd.apple.mpegurl;base64,...` untuk player. Ini bukan URL m3u8 HTTP publik stabil. Tidak ditemukan POST start API dalam alur viewer tersebut. Capture terdahulu yang tersanitasi di repositori juga mencatat 14 WebSocket, 0 API, 0 HLS HTTP. Endpoint POST start-stream pada integrasi Dishub Depok adalah provider yang berbeda, bukan bukti API DJKA.

Untuk memeriksa apa yang terjadi saat pengguna memutar kamera secara normal, buka halaman resmi, F12 → Network → Preserve log, klik satu kamera dari daftar, tutup modal, pilih **Export HAR (sanitized)**. Jangan pilih ekspor dengan data sensitif. Simpan HAR lokal, lalu:

```powershell
.\.venv\Scripts\python.exe -m scripts.inspect_station_cctv --har 'C:\Users\Aldi Nova\Downloads\station-cctv.har'
```

Hasil offline mengelompokkan status HTTP, WebSocket, POST dan manifest/resource HLS hanya untuk host resmi. HAR mungkin tidak menyimpan pesan WebSocket, jadi tidak adanya baris HLS belum membuktikan HLS tidak tersedia. Tidak mengekspor URL playlist, payload, token, header atau path sesi; tidak mengulang request. Capture generik yang sudah ada juga dapat dipakai secara interaktif dengan `scripts.capture_cctv_session --url <halaman-resmi> --allowed-host cctv-stasiun.kemenhub.go.id --provider djka_official --capture-only`, tetapi tidak diperlukan untuk inventaris ini.

Sementara endpoint dan izin redistribusi tidak terverifikasi, pertahankan tautan menuju pemutar resmi. Untuk menampilkan feed di JDTrack, minta pengelola/PPID konfirmasi pemetaan peron, metadata koordinat resmi, endpoint yang memang diizinkan untuk redistribusi, limit, dan ketentuan akses. Jangan meneruskan playlist sesi, mengambil kamera nonpublik, atau menyamarkan akses yang dibatasi.


## Workflow utama: snapshot HAR manual (tanpa scraping)

Buka setiap halaman stasiun pada Chrome, F12 > Network > Preserve log, reload halaman,
pilih kamera yang ditampilkan secara bergantian dan tutup pemutar setelah melihatnya.
Ekspor HAR **sanitized**, satu file untuk tiap stasiun atau gabungkan beberapa dalam satu file.

```powershell
.\.venv\Scripts\python.exe -m scripts.inspect_station_cctv --har "D:\trafiklive\manggarai-cctv.har" "D:\trafiklive\gambir-cctv.har"
```

Mode ini sepenuhnya offline. Importer membaca HTML publik yang sudah direkam,
menyimpan label kamera, ID viewer publik yang valid, dan mengaitkan status request
viewer/WebSocket ke kamera yang benar-benar tercantum di halaman. Link yang tidak
dapat divalidasi tidak diterbitkan; labelnya tetap dicatat. Bila body HTML tidak
terekam, tampilkan status request tanpa menebak kamera. Status HLS/POST dilaporkan
tanpa mengekspor URL playlist sementara, token, cookie, body, atau data sesi.
Laporan JSON tersanitasi otomatis ditulis sebagai file hash baru di `.tmp/station-cctv-captures/`.
Tidak ada request tambahan, replay, perubahan database, atau perekaman video.


Capture Manggarai pertama mencatat viewer 302 dan 802, masing-masing HTTP 200 dan WebSocket 101.
HAR Chrome itu juga menyertakan pesan negosiasi MSE dan WebRTC serta frame biner media;
tidak ada POST atau permintaan playlist HLS HTTP. Importer menghitung jenis pesan protokol
yang dikenal dan jumlah frame biner tanpa mengeluarkan SDP, ICE, isi pesan, atau video.
Kamera 102 dan 402 hanya tercatat sebagai tombol publik, belum ada bukti pemutaran pada HAR itu.

## Hasil uji pemutaran Manggarai 302 dan 802

Pada 31 Desember 2026, kedua viewer publik memberikan HTTP 200 dengan
X-Frame-Options: SAMEORIGIN. Browser berhasil mendekode video pada tab
resmi. Header itu mencegah pemutar resmi dipasang sebagai iframe pada
domain JDTrack. HAR tidak menemukan endpoint HLS HTTP stabil. Pengguna
menginginkan pemutaran langsung di panel JDTrack, bukan tautan ke portal,
sehingga uji tautan eksternal ditarik dari main tanpa dipromosikan.
Aktifkan pemutar hanya setelah tersedia endpoint atau embed yang memang
didukung untuk domain eksternal; jangan meneruskan sesi atau menghapus
pembatas framing. Database dan layanan CCTV produksi tidak berubah.
