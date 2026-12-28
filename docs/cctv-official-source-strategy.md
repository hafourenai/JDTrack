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
