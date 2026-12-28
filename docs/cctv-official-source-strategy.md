# Strategi sumber CCTV resmi JDTrack

## Kesiapan sumber

| Syarat aktivasi enabled=true | Bukti yang diperlukan |
| --- | --- |
| Akses | HTTPS HLS/snapshot resmi tanpa sesi/cookie browser yang rapuh, batas koneksi dan tata cara akses yang disetujui |
| Metadata | Nama kamera, ID, lat/lon asli dari pengelola, sumber serta tanggal verifikasi koordinat |
| Izin | Persetujuan distribusi ulang, atribusi, ketentuan proxy/cache, retensi, pencabutan akses |
| Biaya | Bitrate × penonton bersamaan × durasi. Contoh hipotetis 1 Mbps × 10 penonton × 1 jam ≈ 4,5 GB sebelum overhead. Cache playlist tidak menghilangkan egress video. |

## Audit sumber

Satu GET per halaman, tanpa redirect, retry, unduhan video atau pengambilan sesi. Pemeriksaan Stage E hanya membaca status/header. Keberhasilan halaman bukan bukti stream aktif atau izin distribusi.

| Sumber | Bukti repositori dan hasil Stage E | Metadata dan izin |
| --- | --- | --- |
| Dishub Depok | https://dishub.depok.go.id/cctv HTTP 200. Registry memakai HLS host dishub.depok.go.id. Integrasi lama memerlukan sesi, Referer dan start/stop. | Nama/koordinat ada di registry. Provenans tiap koordinat dan izin distribusi masih perlu konfirmasi. Tidak memenuhi syarat stream bebas sesi dari bukti ini. |
| BSW Kota Bogor | https://bsw.kotabogor.go.id/cctv ReadTimeout. Registry memakai HLS pada restreamer2.kotabogor.go.id, restreamer3.kotabogor.go.id, restreamer5.kotabogor.go.id. Stream tidak dipanggil pada Stage E. | Nama/koordinat tersedia dalam registry, tetapi asal koordinat dan izin redistribusi perlu konfirmasi. |
| trafik.live | https://trafik.live/ HTTP 200. Stage B mencatat playlist HTTP 403. Riset lama juga mencatat homepage pernah 403. Pemeriksaan header tidak memverifikasi atribusi resmi upstream DJKA atau persyaratan redistribusi. | Belum ada bukti koordinat/izin DJKA untuk aktivasi. Tidak menebak keberadaan /about, /terms atau /faq. |
| DJKA / BTP Jakarta | Kategori instansi tujuan permohonan kamera stasiun dan perlintasan. Portal dan endpoint resmi belum diverifikasi. | Tunggu jawaban resmi. |
| Kemenhub | Seed lama menyebut kemenhub_rttmc. Contoh seed bukan bukti endpoint resmi operasional. | Tunggu metadata dan izin resmi. |
| Dishub DKI, ATCS Bekasi/Tangerang/Tangsel | Kategori provider pada seed lama, belum ada endpoint resmi yang terverifikasi dalam audit ini. | Jangan mengaktifkan berdasarkan seed. |

Audit mencakup data/cctv_registry.json, docs/djka-trafiklive.md, lima dokumen docs/reverse-engineering/trafik-live, validator, proxy dan health worker. File 09-cctv-source-research.md, 10-cctv-architecture.md dan 11-cctv-provider-registry.md tidak ditemukan.

## Draf siap dikirim

Lampirkan email pengirim dan identitas/KTP hanya bila diminta melalui portal PPID resmi. Kanal penerima harus diverifikasi melalui instansi. Draf berikut belum dikirim.

### A. PPID Kemenhub / DJKA

Yth. PPID Kementerian Perhubungan / Direktorat Jenderal Perkeretaapian,

Perihal permohonan informasi teknis dan akses publik CCTV stasiun serta perlintasan sebidang Jabodetabek.

Saya Muhammad Aldi Nova, mahasiswa Sistem Informasi Universitas Gunadarma Depok, mengembangkan JDTrack sebagai proyek nonkomersial untuk informasi publik transportasi. Demo tersedia di https://jd-track-liart.vercel.app dan kode sumber di https://github.com/hafourenai/JDTrack.

Saya memohon daftar kamera yang dapat diakses publik di stasiun dan perlintasan sebidang wilayah Jabodetabek, termasuk kemungkinan kamera di sekitar Manggarai. Penyebutan lokasi ini merupakan permohonan informasi, bukan pernyataan bahwa kamera tertentu tersedia.

Mohon nama dan ID kamera, instansi pengelola, koordinat lintang/bujur beserta sumbernya, deskripsi lokasi, serta endpoint resmi HTTPS HLS atau snapshot jika tersedia. Mohon informasi frekuensi pembaruan, jadwal layanan, batas permintaan, koneksi bersamaan dan persyaratan akses server.

Saya memohon konfirmasi apakah feed dapat ditampilkan pada peta JDTrack melalui proxy dengan cache singkat tanpa perekaman permanen. Mohon ketentuan izin redistribusi nonkomersial, atribusi wajib, masa berlaku izin, dan prosedur penonaktifan.

Jika informasi berada di BTP Jakarta atau unit lain, mohon rujukan ke pengelola atau kanal resminya. Apabila akses video dibatasi, metadata yang boleh dipublikasikan dan penjelasan pembatasannya tetap sangat membantu.

Terima kasih atas perhatian dan penjelasannya.

Hormat saya,
Muhammad Aldi Nova
Mahasiswa Sistem Informasi Universitas Gunadarma Depok
Pengembang JDTrack

### B. PPID / Dishub DKI dan Bodetabek

Yth. PPID / Dinas Perhubungan DKI Jakarta dan pengelola ATCS Bogor, Depok, Tangerang serta Bekasi,

Perihal permohonan akses publik dan metadata CCTV koridor transit.

Saya Muhammad Aldi Nova, mahasiswa Sistem Informasi Universitas Gunadarma Depok, mengembangkan JDTrack untuk informasi publik transportasi secara nonkomersial. Demo tersedia di https://jd-track-liart.vercel.app dan kode sumber di https://github.com/hafourenai/JDTrack.

Saya memohon daftar kamera yang boleh digunakan publik pada akses stasiun, halte, terminal dan simpang koridor transit di wilayah kewenangan instansi. Mohon nama, ID, lokasi dan koordinat asli kamera, sumber koordinat, serta URL resmi HTTPS HLS atau snapshot.

Mohon penjelasan persyaratan akses backend, pembatasan IP, header yang diizinkan, batas permintaan, koneksi bersamaan, interval pembaruan dan penanganan kamera nonaktif. Kami tidak bermaksud melewati autentikasi, CAPTCHA atau pembatasan layanan.

Mohon konfirmasi apakah JDTrack dapat menampilkan feed melalui proxy dengan cache singkat tanpa perekaman permanen, serta syarat distribusi ulang, atribusi, retensi dan penghentian akses. Jika akses publik tidak tersedia, mohon rujukan portal resmi atau prosedur kerja sama teknis.

Terima kasih atas bantuan dan arahan instansi.

Hormat saya,
Muhammad Aldi Nova
Mahasiswa Sistem Informasi Universitas Gunadarma Depok
Pengembang JDTrack

### C. Konfirmasi atribusi dan izin trafik.live

Yth. Pengelola trafik.live,

Saya Muhammad Aldi Nova, mahasiswa Sistem Informasi Universitas Gunadarma Depok, pengembang JDTrack. Proyek ini bersifat nonkomersial untuk informasi publik transportasi. Demo tersedia di https://jd-track-liart.vercel.app dan kode sumber di https://github.com/hafourenai/JDTrack.

Saya ingin mengonfirmasi sumber resmi feed CCTV berlabel DJKA, termasuk contoh URL https://trafik.live/api/djka/manggarai-602/stream.m3u8. Satu pemeriksaan playlist dari backend sebelumnya menerima HTTP 403. Kami menghentikan pemeriksaan tanpa mencoba melewati pembatasan.

Apakah feed dapat diintegrasikan secara resmi ke JDTrack untuk penggunaan nonkomersial? Mohon informasi pemilik sumber, portal upstream resmi jika dapat dibagikan, izin redistribusi, atribusi wajib, batas permintaan, koneksi bersamaan dan persyaratan akses server yang disetujui.

Apabila memerlukan persetujuan khusus, whitelist IP atau kerja sama, mohon prosedur resminya. Kami juga memerlukan nama kamera, koordinat terverifikasi dan syarat proxy/cache. Jika integrasi tidak diizinkan, kami akan menghormati keputusan tersebut dan hanya memakai rujukan publik yang diperbolehkan.

Terima kasih atas penjelasannya.

Hormat saya,
Muhammad Aldi Nova
Mahasiswa Sistem Informasi Universitas Gunadarma Depok
Pengembang JDTrack

## Onboarding setelah persetujuan

### Stage F: capture Chromium interaktif dan picker lokal

Dari `D:\trafiklive`, jalankan satu baris PowerShell berikut. Browser terlihat (`headless=False`), sertifikat HTTPS tetap diverifikasi. Klik/navigasi/play kamera sendiri, selesaikan pemeriksaan akses secara manual, lalu kembali ke terminal dan tekan Enter atau tutup Chromium. Script hanya mengamati traffic, tidak memanggil start/stop sendiri dan tidak mengubah allowlist/aktivasi kamera.

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.capture_cctv_session --url https://cctv-stasiun.kemenhub.go.id/public/stasiun/live/manggarai --allowed-host cctv-stasiun.kemenhub.go.id --provider djka_official --pick
~~~

Import Playwright hanya terjadi pada capture. Periksa tanpa membuka browser: `& .\.venv\Scripts\python.exe -m pip show playwright`. Jika paket belum ada, jalankan `& .\.venv\Scripts\python.exe -m pip install playwright`; jika executable Chromium belum ada, jalankan `& .\.venv\Scripts\python.exe -m playwright install chromium`. Script tidak menginstal apa pun. `PLAYWRIGHT_BROWSERS_PATH` dapat menunjuk cache Chromium lokal yang sudah terpasang bila terminal sandbox memakai cache berbeda.

Semua keluaran wajib berada di `.tmp/cctv-capture/djka_official/` (atau direktori provider tervalidasi lain). `--out-dir` di luar pohon provider ditolak; direktori yang tidak gitignored mendapat peringatan dan ditolak. Jangan commit atau bagikan artefak, termasuk CSV/SQL yang mungkin sensitif:

- `djka_official_cookies.json`: cookie Playwright.
- `djka_official_state.json`: cookie/local storage Playwright.
- `djka_official_session.json`: URL/header mentah, JSON API terkait, metadata websocket URL saja, dan playlist kecil; referensi replay bertoken hanya di sini.
- `djka_official_catalog.json`: picker tersanitasi; semua nilai query disamarkan, header hanya nama dan flag, tanpa payload API mentah.
- `djka_official_capture_report.md`: observasi dependensi sesi dan host eksternal.
- `selected.csv` dan SQL opsional: preview Stage E, tidak dieksekusi otomatis.

Snapshot cookie/storage disimpan berkala dan saat respons relevan diterima; jika browser ditutup mendadak, snapshot terakhir dipertahankan (perubahan terakhir mungkin belum tersimpan). Respons JSON terkait dibatasi `--max-json-bytes` (default 2097152 byte), playlist 256 KiB. Body dengan Content-Length melampaui batas tidak dibaca; body tanpa ukuran atau dengan kompresi dapat dibuffer oleh Playwright sebelum ukuran decoded diperiksa. Body oversized tidak disimpan. Segmen `.ts`/`.m4s`/`.mp4`, gambar, CSS, font, dan analytics tidak disimpan oleh script; browser tetap mengunduh video yang diputar pengguna.

Picker menerima `1,3,5-7`, ID teknis, `all`, atau `q`. ID `capture-…` berasal dari hash URL, bukan klaim nama/lokasi kamera. Nama dan koordinat hanya diambil dari field eksplisit pada objek JSON yang sama dengan URL stream; metadata tanpa hubungan yang jelas tetap kosong. Status tabel adalah status HTTP, bukan penetapan kamera online. Flag Cookie/Authorization/Referer/Origin dan POST start yang teramati bukan bukti bahwa dependensi tersebut wajib. Koordinat/nama/izin tetap perlu diverifikasi operator.

Pilih ulang sepenuhnya offline (tidak membutuhkan Playwright), misalnya:

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.capture_cctv_session --replay-catalog .tmp/cctv-capture/djka_official/djka_official_catalog.json --allowed-host cctv-stasiun.kemenhub.go.id --select all --output-csv .tmp/cctv-capture/djka_official/selected.csv --output-sql .tmp/cctv-capture/djka_official/selected.sql
~~~

Setiap `stream_host`/host referensi eksternal ditandai `needs_explicit_allowlist=true`. Untuk mengekspor stream di host lain, tinjau host lalu ulangi replay dengan tambahan `--allowed-host` persis untuk host itu. Script tidak menyetujui host eksternal secara otomatis. Wildcard, IP, userinfo, trailing dot, dan URL non-HTTPS ditolak. Stream DASH, URL bertoken/query, atau host belum disetujui tetap tersedia di catalog/session tetapi dilewati pada ekspor Stage E; jangan menghapus token untuk membuat endpoint baru. Catalog yang query-nya tersamarkan tidak dapat memulihkan token.

CSV memakai `slug,url,name,lat,lon,location,featured,coordinate_source`; featured default false dan koordinat tidak diketahui kosong. SQL memakai exporter Stage E, `enabled=false`, `ON CONFLICT DO NOTHING`, dan melewati kamera tanpa nama/koordinat. Ekspor mencetak perintah PowerShell Stage E lengkap dengan host stream yang dipilih. Untuk host halaman yang sama, contoh handoff offline:

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.probe_djka_trafiklive --input .tmp/cctv-capture/djka_official/selected.csv --allowed-host cctv-stasiun.kemenhub.go.id --provider djka_official --output-json .tmp/cctv-capture/djka_official/review.json --output-sql .tmp/cctv-capture/djka_official/review.sql
~~~

Gunakan `--capture-only` untuk menyimpan tanpa picker, atau `--select` untuk pemilihan noninteraktif. Capture memerlukan terminal interaktif; jangan menjalankannya di CI/sandbox noninteraktif. Tes hanya memakai data dan browser tiruan, tanpa browser nyata/traffic upstream. Tetap gunakan external-link-only jika akses memerlukan sesi browser/DRM, endpoint belum kompatibel, metadata belum terverifikasi atau izin redistribusi belum ada. Proxy HLS memerlukan persetujuan terpisah, endpoint publik yang kompatibel, metadata terverifikasi, dan review allowlist backend; capture tidak mengubah `backend/api/cctv.py`.

### Stage G: log live, WebSocket, dan replay sesi yang sudah ada

Capture lokal pengguna pada halaman Manggarai berisi **0 stream HTTP, 0 API, dan 14 referensi WebSocket unik**, dengan pola yang benar-benar teramati `wss://cctv-stasiun.kemenhub.go.id/api/ws?src=<id>`. Ini bukti transport WebSocket pada sesi tersebut, bukan bukti bahwa HLS tidak tersedia atau izin redistribusi sudah diberikan. ID `src` adalah label dari URL, bukan nama stasiun lengkap atau lokasi kamera yang ditebak. Tidak ada koordinat pada capture ini; semua kandidat tetap `enabled=false`, `needs_coordinates=true`.

Replay sesi lama sepenuhnya offline, tanpa Playwright/Chromium, dan tanpa menulis ulang cookie, storage state, atau raw session. Catalog serta capture report dibangun ulang dengan jumlah `hls`, `dash`, dan `ws`. Pilihan WS disimpan sebagai `.tmp/cctv-capture/djka_official/djka_official_ws_review.json` (ganti melalui `--output-manifest`), dengan `protocol="ws"`, `delivery_hint="ws_relay_review"`, dan `review_only=true`. WS tidak masuk CSV HLS Stage E. Bila pilihan hanya WS, CSV hanya berisi header; manifest tetap memuat seluruh pilihan WS tersanitasi. Referensi pada host eksternal tetap ditandai untuk persetujuan host eksplisit.

**Windows cmd.exe** — pilih dari sesi yang sudah tersimpan:

~~~bat
.venv\Scripts\python.exe -m scripts.capture_cctv_session --replay-session .tmp\cctv-capture\djka_official\djka_official_session.json --allowed-host cctv-stasiun.kemenhub.go.id --pick
~~~

**PowerShell** — pilih dari sesi yang sama:

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.capture_cctv_session --replay-session .tmp/cctv-capture/djka_official/djka_official_session.json --allowed-host cctv-stasiun.kemenhub.go.id --pick
~~~

Gunakan `--select all` atau `--select 1,3,5-7` sebagai pengganti `--pick` untuk review noninteraktif. `--replay-catalog` tetap dapat membaca catalog Stage F maupun catalog WS yang baru. Tidak ada koneksi jaringan dalam kedua mode replay.

Capture baru dengan log live, **cmd.exe**:

~~~bat
.venv\Scripts\python.exe -m scripts.capture_cctv_session --url https://cctv-stasiun.kemenhub.go.id/public/stasiun/live/manggarai --allowed-host cctv-stasiun.kemenhub.go.id --provider djka_official --pick
~~~

Capture baru dengan log live, **PowerShell**:

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.capture_cctv_session --url https://cctv-stasiun.kemenhub.go.id/public/stasiun/live/manggarai --allowed-host cctv-stasiun.kemenhub.go.id --provider djka_official --pick
~~~

Jika perlu menunjuk cache browser lokal yang sudah terpasang, sintaks environment berbeda: cmd.exe memakai `set "PLAYWRIGHT_BROWSERS_PATH=C:\Users\Aldi Nova\AppData\Local\ms-playwright"`, sedangkan PowerShell memakai `$env:PLAYWRIGHT_BROWSERS_PATH='C:\Users\Aldi Nova\AppData\Local\ms-playwright'`. Jalankan di shell yang sesuai sebelum capture. Variabel ini tidak dibutuhkan untuk replay.

Log `[HLS]`, `[DASH]`, `[WS]`, dan `[API]` langsung di-flush, dengan deduplikasi event identik. Tambahkan `--quiet` untuk mematikan log event; picker/ringkasan tetap ditampilkan. `--live` adalah penegasan opsional untuk mode capture `--url`, bukan mode replay. Semua nilai query selain `src` yang lolos aturan label pendek disamarkan. `src` dibatasi 48 karakter ASCII yang aman (termasuk spasi, tanda kurung dan slash), dengan penyaringan token/entropy; label meragukan tetap `[REDACTED]`. Label dicetak sebagai string JSON agar terminal tidak menerima karakter kontrol. Raw URL hanya ada dalam session lokal yang gitignored. Catalog/manifest tidak memulihkan nilai token yang sudah disamarkan.

Kolom `ws_stream` adalah referensi transport untuk review, bukan HLS atau penetapan status live. Capture Stage F hanya menyimpan URL WS, sehingga handshake status dan header/cookie WS **tidak teramati**; picker menampilkan status `unobserved` dan auth/cookie `?`. Keberadaan satu session cookie pada cookie/state tidak membuktikan bahwa stream memerlukannya. Frame/audio/video WS tidak dibaca atau disimpan oleh script.

**Hasil pemeriksaan protokol Stage G:** satu percobaan GET halaman resmi memakai koneksi dengan validasi DNS publik yang dipin, TLS terverifikasi, User-Agent jelas, batas timeout 5 detik, tanpa retry/redirect. Pemeriksaan berhenti pada resolusi DNS (`gaierror`) di sandbox; tidak ada respons HTTP, sehingga status dan Content-Type tidak tersedia. Kandidat HLS dan robots.txt tidak diminta setelah kegagalan tersebut. Ketersediaan HLS resmi, kebutuhan cookie/Referer, dan klaim WS-only semuanya **belum terverifikasi**. Tidak ada URL playback HTTP baru yang dinyatakan valid.

### Review dan aktivasi terpisah

1. Masukkan URL, slug unik, nama asli, lat, lon, coordinate_source dan featured ke approved-cameras.csv atau JSON berdasarkan jawaban pengelola. Jangan menebak nama atau koordinat. Slug teknis boleh ditetapkan untuk UUID playlist, tetapi bukan bukti lokasi.
2. Jalankan review offline. Perintah berikut meminta hostname dan provider dari dokumen pengelola tanpa menebak endpoint.

~~~powershell
$officialHost = Read-Host 'Hostname persis yang disetujui pengelola'
$provider = Read-Host 'Tag provider huruf kecil dan underscore'
$python = '.\.venv\Scripts\python.exe'
& $python -m scripts.probe_djka_trafiklive --input approved-cameras.csv --allowed-host $officialHost --provider $provider --output-json review.json --output-sql review.sql
~~~

3. Setelah izin dipastikan, lakukan probe playlist serial. Untuk robots gunakan satu origin per batch.

~~~powershell
& $python -m scripts.probe_djka_trafiklive --input approved-cameras.csv --allowed-host $officialHost --provider $provider --live --robots --delay 3 --timeout 5 --output-json probe-review.json
~~~

4. Flag --allowed-host dapat diulang. Env CCTV_PROBE_ALLOWED_HOSTS default kosong, atau daftar host persis dipisahkan koma tanpa spasi. Flag menggantikan env. Default kosong menjaga kontrak URL DJKA trafik.live lama. Wildcard, port, IP, trailing dot, skema dan path bukan entri host yang valid.
5. Konfigurasi host juga mengaktifkan validasi playlist ketat health worker untuk HLS pada host tersebut. Jalur Depok khusus tetap memakai mekanisme lama. HTTP 401/403/429 menangguhkan provider pada sisa siklus. Mock mode tidak menandai provider ini online.
6. Semua redirect ditolak, termasuk ke host allowlist lain. Minta endpoint langsung. Tidak ada retry/bypass. --head opsional hanya HEAD segmen tanpa GET video. URI lintas origin/prefix tetap tidak kompatibel dengan proxy.
7. ID legacy tetap cam-djka-slug, provider lain cam-provider-slug. Semua ekspor enabled=false. Featured default false. Jika koordinat kurang, needs_coordinates=true dan tidak ada INSERT kamera. SQL ON CONFLICT DO NOTHING tidak mengubah baris lama.
8. Tinjau izin, metadata dan estimasi egress sebelum aktivasi melalui prosedur rilis terpisah. Tidak ada migrasi atau eksekusi SQL otomatis. Allowlist tidak membuktikan kepemilikan atau izin.
