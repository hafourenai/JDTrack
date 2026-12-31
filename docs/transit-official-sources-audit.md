# Audit sumber resmi jadwal transit Jabodetabek — JDTrack Pra-Stage S2

**Tanggal acuan:** 2026-12-30 WIB
**Pemeriksaan:** 2026-12-30 19:35 WIB
**Repo:** `staging` @ `22ab23b` (working tree awal: hanya `jdt.png` untracked; tidak disentuh)

## Ringkasan keputusan

Kode status di bawah memakai tiga nilai yang tampak pada instruksi yang diterima. Teks instruksi terlampir berhenti di tengah definisi `headway_only_not_timetable`; jika ada nilai tambahan setelahnya, bagian itu tidak tersedia di salinan tugas ini. Karena itu, status `headway_only_not_timetable` juga dipakai sebagai hasil konservatif untuk feed yang belum dapat dibuktikan memenuhi kriteria “lengkap” yang tertulis.

| Dataset | Status | Ringkasan bukti |
|---|---|---|
| `mrt-ns` | `headway_only_not_timetable` | Situs resmi menyatakan jam operasi/headway weekday dan akhir pekan/libur, bukan waktu setiap kereta per stasiun. Ada penyesuaian Nataru 2026/27 yang efektif pada tanggal khusus. |
| `lrt-jakarta` | `headway_only_not_timetable` | Informasi resmi menyatakan headway/jam operasi. Layanan baru Kelapa Gading–Manggarai masih terbatas; jadwal waktu lengkap per stasiun tidak ditemukan. Konfigurasi lokal 6 stasiun sudah tertinggal dari layanan 11 stasiun yang diumumkan pada 2026. |
| `lrt-jabodebek-bk` | `headway_only_not_timetable` | Sumber resmi menerangkan lintas, waktu tempuh dan headway peak; tidak memuat tabel keberangkatan per stasiun. |
| `lrt-jabodebek-cb` | `headway_only_not_timetable` | Sumber resmi menerangkan lintas, waktu tempuh dan headway peak; tidak memuat tabel keberangkatan per stasiun. |
| `krl-bogor` | `ready_official_pdf_or_html` | PDF resmi KAI Commuter berisi nomor KA, relasi dan kolom waktu tiap stasiun; mencakup relasi Bogor/Jakarta Kota/Depok/Manggarai dan cabang Nambo serta Pondok Rajeg/Cibinong. |
| `krl-cikarang` | `ready_official_pdf_or_html` | Jadwal resmi KAI Commuter disajikan sebagai tabel PDF teks per stasiun dengan nomor KA/relasi; dapat dikonversi deterministik dengan perhatian pada arah/lintasan dan pola loop. |
| `krl-rangkasbitung` | `ready_official_pdf_or_html` | PDF resmi KAI Commuter memuat tabel per stasiun dengan nomor KA dan relasi. |
| `krl-tangerang` | `ready_official_pdf_or_html` | PDF resmi KAI Commuter memuat tabel per stasiun dengan nomor KA dan relasi. |
| `transjakarta` | `ready_official_machine_readable`* | Portal PPID resmi menyebut GTFS Static berlisensi CC BY 4.0; feed lokal memiliki tabel inti GTFS, kalender aktif sampai 2027, tetapi tidak punya `feed_info.txt`/`calendar_dates.txt` dan memuat baris kalender kedaluwarsa. Bukan snapshot versi bersih yang sepenuhnya memenuhi permintaan audit. |

\* Status mesin untuk TransJakarta berarti tersedia sumber GTFS resmi yang bisa dipakai dan ada lisensi eksplisit; **bukan** pernyataan bahwa salinan lokal lolos syarat versi/kalender bersih atau bahwa setiap jadwalnya merupakan waktu keberangkatan pasti.

## 1. Dataset lokal yang diperiksa

### Konfigurasi delapan operator rel

Pemeriksaan read-only pada seluruh `route.json` dan `stops.csv` yang diminta:

| Dataset | Nama/relasi lokal | Baris stasiun |
|---|---|---:|
| `mrt-ns` | Lebak Bulus Grab–Bundaran HI Bank DKI | 13 |
| `lrt-jakarta` | Pegangsaan Dua–Velodrome | 6 |
| `lrt-jabodebek-bk` | Jatimulya–Dukuh Atas | 14 |
| `lrt-jabodebek-cb` | Harjamukti–Dukuh Atas | 12 |
| `krl-bogor` | Bogor–Jakarta Kota; `branch_stops.nambo` = NMO, CBN, PDRG | 27 |
| `krl-cikarang` | Cikarang–Bekasi–Manggarai–Kampung Bandan | 21 |
| `krl-rangkasbitung` | Rangkasbitung–Serpong–Tanah Abang | 19 |
| `krl-tangerang` | Tangerang–Duri | 11 |

Catatan cakupan: PDF KAI Commuter menampilkan jadwal aktual per nomor KA dan per stasiun. Cakupan rute yang benar-benar dijalani perlu dicocokkan dengan tiap relasi, bukan menyimpulkan semua nomor KA melayani semua stasiun dari tabel lintas yang digabung.

### Fetcher dan GTFS lokal TransJakarta

`scripts/fetch_transjakarta_gtfs.py` menggunakan `https://gtfs.transjakarta.co.id/files/file_gtfs.zip`. Validasi script memeriksa integritas ZIP dan keberadaan `routes.txt`, `stops.txt`, `trips.txt`, `stop_times.txt`, lalu menghitung baris semua `.txt`. Ia tidak memastikan `feed_info.txt`, `calendar_dates.txt`, kalender aktif terhadap tanggal target, lisensi, atau kedaluwarsa service; tidak membandingkan snapshot dengan versi/publikasi resmi.

Metadata lokal dibaca langsung dari ZIP tanpa ekstraksi permanen:

- Ada `agency.txt`; agency `PT Transportasi Jakarta`, zona `Asia/Jakarta`, URL operator resmi.
- Ada `calendar.txt`; periode aktif utama bertanggal `20040115`–`20271231`, ada service `HJ` berakhir `20251231`, dan baris `X` hanya `20050101`–`20050102`.
- `README.md` tidak ada.
- `feed_info.txt` tidak ada; `calendar_dates.txt` tidak ada.
- Nama file lain dalam ZIP: `fare_attributes.txt`, `fare_rules.txt`, `frequencies.txt`, `routes.txt`, `shapes.txt`, `stops.txt`, `stop_times.txt`, `ticketing_deep_links.txt`, `ticketing_identifiers.txt`, `transfers.txt`, `trips.txt`.

Tidak membaca tabel lain dalam arsip karena instruksi membatasi inspeksi isi ke `agency.txt`, `calendar.txt`, dan `README.md`.

## 2. Sumber resmi operator

### MRT Jakarta

Halaman resmi “Ketentuan Perjalanan” menyatakan jam operasi 05.00–24.00; weekday headway 5 menit pada jam sibuk dan 10 menit pada jam normal; akhir pekan 10 menit. Itu informasi pola layanan, bukan jam per stasiun untuk setiap kereta. Halaman juga mengarahkan pengguna ke kanal web/media sosial. Tanggal berlaku untuk tabel per-stasiun tidak dipublikasikan pada halaman itu.

Untuk tanggal target terdapat siaran resmi 23 Desember 2026 mengenai penyesuaian Natal 2026/Tahun Baru 2027, termasuk operasi khusus sampai 02.00 dan layanan 05.00–24.00 pada 1 Januari 2027. Ini perubahan event-based, tidak menetapkan jadwal per-stasiun reguler baru.

Format yang terverifikasi: halaman HTML pola operasi dan siaran pers; PDF/laporan tahunan membahas gapeka/headway tetapi tidak menyediakan tabel per-stasiun untuk waktu tiap kereta. Lisensi penggunaan ulang jadwal tidak ditemukan pada halaman yang dibaca.

### LRT Jakarta

Sumber resmi historis/operasional menyebut jam operasi 05.30–23.00 dan headway 10 menit. Informasi resmi terbaru yang terindeks untuk 2026 menyatakan LRT Jakarta Kelapa Gading–Manggarai diresmikan September 2026; Dishub DKI menyebut operasi terbatas 05.30–20.00 pada lintas baru dengan headway 15 menit, lalu 20.01–23.00 layanan pada lintas Kelapa Gading–Velodrome. Pengumuman menyebut 11 stasiun; dataset lokal masih mempunyai enam stasiun fase 1A.

Tidak ditemukan jadwal per-stasiun dengan waktu keberangkatan tiap perjalanan ataupun kalender weekday/weekend lengkap. Format yang tersedia dalam sumber terverifikasi berupa halaman HTML/siaran pers dan laporan PDF. Tidak ditemukan ketentuan lisensi untuk pemakaian ulang jadwal.

### LRT Jabodebek

Halaman resmi peta rute menyebut lintas Cibubur/Depok (Harjamukti–Dukuh Atas, 12 stasiun) dan Bekasi (Jatimulya–Dukuh Atas, 14 stasiun), waktu tempuh perkiraan, dan headway peak sekitar 6 menit dari ujung lintas menuju Cawang serta 3 menit pada segmen Cawang–Dukuh Atas. Halaman itu tidak memberi waktu per kereta di setiap stasiun, headway off-peak lengkap, kalender hari kerja/akhir pekan/libur, atau tanggal berlaku jadwal.

Bukti format: HTML informasi rute/headway dan pengumuman pola layanan. Tidak ditemukan file resmi jadwal statis yang memenuhi kriteria tabel per-stasiun. Ketentuan lisensi reuse jadwal tidak ditemukan.

### KAI Commuter / KRL Jabodetabek

PDF resmi “Jadwal Commuter Line Jabodetabek – Mulai 13 Desember 2025” ditemukan di situs `commuterline.id`. Isinya terindeks sebagai tabel teks dan memuat nomor KA, relasi, kolom kode stasiun serta waktu. Contoh yang terbaca di tabel Bogor: KA `1520`, relasi `Jakk-Nmo`, dengan waktu di JAKK, JAY, MGB, SW, JUA, GDD, CKI, MRI, dan seterusnya sampai NMO. PDF juga mempunyai jadwal tujuan Jakarta Kota dan tabel Bogor/Nambo; baris tertentu diberi keterangan batal pada Sabtu/Minggu/libur nasional. Jadi variasi kalender tercantum per perjalanan, bukan hanya headway.

Situs resmi KAI Commuter pada hasil yang dibaca masih menampilkan berita bertanggal 6 Juli 2026 dengan label “Jadwal Commuter Line Terbaru Berdasarkan GAPEKA 2025”. Ini mendukung bahwa PDF Gapeka 2025 masih dipakai/ditautkan pada 2026, tetapi tidak membuktikan tidak ada perubahan setelah pembaruan halaman itu hingga 30 Desember 2026. Tidak ditemukan pengumuman resmi jadwal baru yang efektif awal 2027 pada sesi pencarian.

PDF berformat tabel teks, bukan gambar infografis saja. Tabel multi-lintas cukup besar dan dapat diparsing, dengan catatan perlu mempertahankan kode stasiun, sel kosong, `Ls`, relasi, dan label layanan yang batal. Cakupan Nambo mencakup Pondok Rajeg, Cibinong, Nambo; relasi pendek juga tampak pada tabel. Tidak ditemukan pernyataan lisensi reuse spesifik pada dokumen yang dibaca; akses publik pada situs operator bukan otomatis lisensi terbuka.

### TransJakarta

Sumber resmi PPID menyajikan GTFS Static dan menyatakan lisensi CC BY 4.0 serta atribusi kepada PT Transportasi Jakarta. Tautan unduh resmi ada pada halaman PPID. URL di script lokal sama dengan URL unduh yang tercantum di sumber tersebut. Katalog pihak ketiga tidak dipakai sebagai bukti lisensi atau jadwal.

Salinan lokal berlaku kalender sampai 31 Desember 2027, tetapi tidak punya `feed_info.txt`/`calendar_dates.txt`, mempunyai service lama `X` dari 2005 dan `HJ` yang berakhir pada 2025, serta `README.md` absen. Dengan demikian tidak ada versi/publikasi yang tercantum di metadata lokal untuk membuktikan snapshot itu “rilis terbaru” secara mandiri. Feed resmi tetap merupakan sumber mesin yang legal dipakai dengan atribusi CC BY 4.0.

## 3. Kandidat real-time resmi (terpisah dari statis)

- **KAI Commuter:** halaman resmi menyebut aplikasi C-Access menyediakan pelacakan kereta secara real-time. Itu layanan untuk pengguna, bukan dokumentasi API/GTFS-RT publik yang bisa dipanggil tanpa login/key. Tidak ditemukan dokumentasi API terbuka resmi atau ketentuan akses komersial/nonkomersial pada pencarian ini.
- **MRT Jakarta:** ada aplikasi/kanal informasi resmi; tidak ditemukan dokumentasi feed GTFS-RT atau API posisi/keterlambatan publik yang dapat digunakan bebas.
- **LRT Jakarta dan LRT Jabodebek:** tidak ditemukan dokumentasi resmi API/GTFS-RT publik tanpa registrasi/kunci.
- **TransJakarta / portal Pemprov DKI:** sumber PPID yang ditemukan adalah GTFS statis; tidak ditemukan dokumentasi resmi GTFS-RT/API posisi publik pada sesi ini.

**Kesimpulan real-time:** belum ada kandidat API/GTFS-RT publik yang terdokumentasi resmi dan terbukti dapat dipakai tanpa biaya/registrasi pada audit ini. Ini kesimpulan atas sumber yang berhasil ditemukan, bukan bukti bahwa tidak ada integrasi tertutup atau akses berdasarkan kerja sama.

## 4. Akses, lisensi, dan batas verifikasi

- Sumber yang dipakai sebagai bukti jadwal berasal dari situs operator atau portal pemerintah. Katalog pihak ketiga tidak dipakai sebagai jadwal resmi.
- Lisensi eksplisit yang berhasil diverifikasi: TransJakarta GTFS Static di PPID, CC BY 4.0. Untuk MRT/LRT/KAI Commuter, tidak ditemukan lisensi reuse eksplisit pada halaman/dokumen yang diperiksa; jangan menganggap publikasi jadwal sebagai lisensi terbuka.
- Permintaan pembukaan `robots.txt` untuk domain operator/GTFS tidak berhasil melalui tool web dalam sesi ini. Catat sebagai `http_blocked/unavailable_via_browser_tool`, bukan sebagai bukti izin ataupun larangan robots. Tidak ada upaya bypass, autentikasi, endpoint privat, atau request beruntun.
- PDF KAI Commuter diakses/terbaca melalui indeks halaman PDF web; ekstraksi berkas besar tidak dilakukan ke repo. URL PDF sendiri memuat dokumen resmi dan hasil indeks memperlihatkan tabel teks.
- Status “terbaru sampai 2026-12-30” hanya diberikan bila sumber resmi yang ditemukan mendukung tanggal itu. Untuk jadwal reguler MRT/LRT, tanggal versi per-stasiun tidak tersedia. Untuk KRL, sumber resmi yang terlihat adalah Gapeka 2025 dan berita KAI Commuter bertanggal Juli 2026 yang masih menyebut jadwal itu sebagai yang terbaru; pencarian tidak membuktikan tidak ada revisi setelah itu.

## Klarifikasi klasifikasi penemuan

- `manual_review_needed` berlaku untuk ZIP TransJakarta. Inspeksi lokal pada tanggal acuan 2026-12-30 menemukan 13 berkas, 747 baris data dalam `frequencies.txt`, tanpa `feed_info.txt` dan `calendar_dates.txt`. Rentang layanan HK, HL, HM, HR dan SH mencakup tanggal acuan. HJ berakhir 2025-12-31 dan X berlaku 2005-01-01 sampai 2005-01-02. Tinjau frekuensi dan saring layanan kedaluwarsa sebelum promosi.
- KRL Bogor menjadi pilot S2b. Semua lintas KRL menunggu salinan GAPEKA 2025, verifikasi tabel langsung dari PDF secara luring dan peninjauan syarat penggunaan ulang.
- `blocked_or_unavailable` menggambarkan akses `robots.txt` melalui alat web pada audit. `no_network` menggambarkan pemeriksaan sumber secara luring di S2a.

## Sumber yang diverifikasi

1. MRT Jakarta, [Ketentuan Perjalanan](https://www.jakartamrt.co.id/ketentuan-perjalanan) — jam operasi/headway.
2. MRT Jakarta, [siaran pers Natal 2026 dan Tahun Baru 2027](https://jakartamrt.co.id/berita/mrt-jakarta-perpanjang-jam-operasional-dan-berlakukan-tarif-khusus-rp100-saat-natal-2026-dan-tahun-baru-2027) — penyesuaian khusus 23 Desember 2026.
3. LRT Jabodebek, [Informasi Peta Rute](https://lrtjabodebek.kai.id/informasi-peta-rute) — dua lintas, jumlah stasiun, waktu tempuh, headway peak.
4. KAI Commuter, [Jadwal Commuter Line Jabodetabek mulai 13 Desember 2025 (PDF)](https://www.commuterline.id/files/download/documents/Jadwal%20Commuter%20Line%20Jabodetabek%20-%20Mulai%2013%20Desember%202025.pdf) — tabel nomor KA/per-stasiun.
5. KAI Commuter, [beranda](https://kaicommuter.com/) — berita “Jadwal ... GAPEKA 2025” tertanggal 6 Juli 2026 dan fasilitas pelacakan di C-Access.
6. LRT Jakarta, [rilis rute Kelapa Gading–Manggarai](https://lrtjakarta.co/lrt_jakarta_resmi_terhubung_hingga_manggarai_siap_dukung_mobilitas_dan_konektivitas_masyarakat_jakarta_pers485.html) — peresmian/operasi awal September 2026.
7. Dishub DKI, [operasi terbatas LRT Kelapa Gading–Manggarai](https://dishub.jakarta.go.id/sejak-diresmikan-lrt-jakarta-kelapa-gading-manggarai-layani-100-343-penumpang/) — 11 stasiun, headway 15 menit, jam operasi terbatas.
8. PPID TransJakarta, [Informasi Berkala](https://ppid.transjakarta.co.id/informasi/berkala) — unduh GTFS dan lisensi CC BY 4.0.
9. LRT Jakarta, [FAQ operasi](https://lrtjakarta.co/faq21.html?action=FAQ.list&id=21&page=2) dan [Laporan Tahunan 2025](https://lrtjakarta.co/download-laporan/LRT%20Jakarta%20Laporan%20Tahunan%202025.pdf) — jam operasi/headway dan status fase.
