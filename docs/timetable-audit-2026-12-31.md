# Audit kelayakan jadwal aktif - 31 Desember 2026 WIB

Tujuan: peta hanya mensimulasikan posisi dari data jadwal yang memiliki bukti dan cakupan tanggal. Jam operasi/headway tidak sama dengan jam keberangkatan tiap kendaraan. Tidak ada jadwal statis yang dapat dijamin tidak akan berubah; perubahan resmi harus dipantau dan data kedaluwarsa tidak boleh diulang.

## Hasil audit data lokal

| Moda | Entri jadwal lama | Keputusan |
|---|---:|---|
| TransJakarta BRT/non-BRT/feeder | 34.068 | Keluarkan dari tracking jadwal. GTFS lokal resmi secara asal, tetapi seluruh 694 trip dasar berbasis frequencies; 746 dari 747 baris exact_times=0, satu exact_times=1, tanpa feed_info/calendar_dates. Ada HJ dan X kedaluwarsa. Jadwal yang diperluas dari headway bukan jadwal keberangkatan pasti. |
| KRL Rangkasbitung/Tangerang | 718 | Keluarkan: timetable lokal hasil generator; arsip Open-KRL Oktober mendahului GAPEKA 2026 efektif 1 Desember. Tidak dapat menganggap PDF Februari 2026 berlaku sekarang. |
| MRT Jakarta | 494 | Keluarkan: generator, sumber reguler menerbitkan jam operasi/headway dan ada penyesuaian Nataru; tidak ada bukti bahwa setiap waktu lokal cocok. |
| LRT Jabodebek | 604 | Keluarkan: generator. Ada halaman resmi jadwal keberangkatan, tetapi tabel lokal belum dicocokkan, dan operator mengumumkan penyesuaian Nataru. |
| LRT Jakarta | 410 | Keluarkan: generator dan peta lokal 6 stasiun, sedangkan operator terbaru mengumumkan layanan 11 stasiun sampai Manggarai. |
| KRL Bogor/Cikarang snapshot | 579 | Pertahankan sebagai estimasi snapshot parsial KCI, terbatas tanggal 31 Desember serta tail yang ditinjau. Bukan GAPEKA lengkap atau layanan pasti. |

Total 36.294 template lama dikeluarkan dari overlay aktif. Semua rute, stasiun, pola rel, arsip HAR dan dataset dasar disimpan untuk pemulihan dan validasi selanjutnya. GPS langsung dan laporan pengguna tetap boleh tampil.

## Sumber operator

- KCI: [jam reguler 04.00-24.00](https://www.kci.id/id/informasi-publik/berita/hampir-24-jam-layanan-commuter-line-jabodetabek-setiap-harinya-dan-1-063-jadwal-perjalanan-di-seluruh-lintas-kai-commuter-imbau-pengguna-jaga-kertertiban-saat-menunggu-jadwal-perjalanan-pertama-di-stasiun).
- KAI: [GAPEKA 2026 efektif 1 Desember dan penyesuaian 4 Desember](https://www.kai.id/publikasi/siaran-pers/perbaikan-terus-dilakukan-kai-tambah-perjalanan-commuter-line-dan-percepat-pengadaan-krl-baru).
- TransJakarta: [GTFS Static CC BY 4.0](https://ppid.transjakarta.co.id/informasi/berkala) dan [penyesuaian Nataru 2026](https://transjakarta.co.id/berita/permudah-mobilitas-libur-nataru-transjakarta-perpanjang-jam-layanan-dan-kerahkan-4-ribu-armada). Hash arsip lokal 6f0c4f9161f3e930efe72d0cefc205dcbcb5fd74d9b8f013a3343d23131fc297; belum dibuktikan identik publikasi terbaru.
- MRT: [ketentuan perjalanan reguler](https://www.jakartamrt.co.id/ketentuan-perjalanan) dan [penyesuaian Nataru](https://jakartamrt.co.id/berita/mrt-jakarta-perpanjang-jam-operasional-dan-berlakukan-tarif-khusus-rp100-saat-natal-2026-dan-tahun-baru-2027).
- LRT Jakarta: [siaran pers Desember 2026, lintas Kelapa Gading-Manggarai 11 stasiun](https://www.lrtjakarta.co.id/press_conference/1056).
- LRT Jabodebek: [jadwal keberangkatan operator](https://lrtjabodebek.kai.id/jadwal-keberangkatan), [peta dan headway](https://lrtjabodebek.kai.id/informasi-peta-rute), serta [penyesuaian jam Nataru KAI](https://www.kai.id/publikasi/siaran-pers/dirut-kai-pemerintah-gratiskan-krl-dan-lrt-di-jabodetabek-pada-31-desember-dan-1-januari).

## Kebijakan runtime

API dan simulator normal memblokir jadwal yang tidak punya bukti provenance dan rentang validitas eksplisit. Overlay KCI parsial hanya untuk tanggal pengambilan yang dipilih dan perjalanan lintas tengah malam yang sudah ditinjau. Cache kendaraan sintetis lama juga disaring dari feed publik. Rute yang tidak mempunyai jadwal terverifikasi tetap terlihat, tetapi tanpa kendaraan simulasi palsu atau arsip jadwal yang ditampilkan seolah berlaku hari ini. Rebuild overlay baru setelah mendapat bukti jadwal baru. Mode preview lokal dan tes tetap tersedia tanpa data produksi.
