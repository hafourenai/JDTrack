# Simulasi Transjakarta

Bangun ke direktori baru dengan python -m scripts.build_tj_static FEED.zip BUNDLE_KCI OUTPUT --simulate-tj.
Gunakan feed resmi https://ppid.transjakarta.co.id/informasi/berkala/gtfs (Transjakarta, CC BY 4.0).
Perubahan meliputi proyeksi halte dan waktu relatif terhadap keberangkatan awal.
Audit lokal 54e79b27b5e45602 memakai 681 pola, 734 dari 749 rentang dan 239 dari 242 kode.
Feed terkunci tanpa calendar_dates. Importir menolak perubahan kalender sampai ditinjau.
Tanggal pada panel memilih informasi interval. Peta selalu memakai waktu perangkat dalam WIB.
Fase simulasi bersifat deterministik. Posisi dan jumlah bus bukan pengamatan lapangan.
Maksimal 320 posisi per area tampilan, pilih rute untuk mengisolasi layanannya.
Bundel lama tanpa tj_offsets tetap berfungsi dengan informasi statis.

Pengecualian dalam tj-audit.json

- JAK.30-R01 di luar lintasan, tidak masuk data statis.
- Urutan halte sama dan ambigu pada 3A-L01/L03 dan 3H-R06/R07/R08/R09.
- Jarak nol pada JAK.78B-L03, JAK.110A-R02, 10-P21, JAK.27-R01, 13-L10.
- Kecepatan rata-rata segmen di atas 20 m/s pada JAK.01-R02, 9H-R16, 9H-L11.
- Waktu tidak berurutan pada JAK.19-R01.

JAK.78B, 3A dan 3H hanya memiliki informasi statis.
Untuk uji integrasi simpan keluaran baru di .tmp/tj-20270102/motion dan jalankan
node --test tests/tj-motion.cjs dari frontend. Jangan aktifkan ulang jadwal KCI di luar tanggal validnya.
