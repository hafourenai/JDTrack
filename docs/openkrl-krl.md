# Jadwal KRL via Open-KRL

Panel **Halte → Jadwal via Open-KRL** membaca bundle lokal `data/openkrl/schedule.json`. Sumbernya adalah repo eksternal `D:\jdtrack-sources\open-krl-pipeline` pada SHA `2055d818a9303e812638fb94788de7dfa3820787`. Bundle berukuran **4,135,570 byte** dengan SHA-256 `524c4802e9a40f77b6cc7bd02b5993eaafd07786c69e892b5b2d363ef962a358`. Pembuatnya adalah `scripts/build_openkrl_bundle.py`, yang membaca JSON tangkapan Open-KRL dengan Python stdlib tanpa mengubah data simulator.

Tangkapan lengkap terbaru untuk `weekday` ialah **2026-10-12** dan untuk `sunday` **2026-10-11**. `saturday` belum tersedia; panel menandai kekosongan itu dan menawarkan jadwal hari kerja atau Minggu sebagai rujukan statis. Jadwal ini bukan posisi GPS, status keterlambatan, atau konfirmasi operasi pada tanggal tertentu. Pengecualian hari libur tidak otomatis berlaku untuk tanggal yang belum ditangkap. Waktu `HH:MM:SS` dibaca sebagai jam WIB; jam sebelum 03:30 diurutkan sebagai ekor hari layanan sebelumnya.

Kode JDTrack `MTM`, `BNC`, `CCY`, dan `TTI` dibaca sebagai kode Open-KRL `TLM`, `SUDB`, `CC`, dan `THI`. `KAT` (Karet) tidak ada dalam master/tangkapan versi 2 dan ditampilkan sebagai belum tersedia, tanpa disatukan dengan BNI City. Empat lin tetap memakai daftar stasiun JDTrack masing-masing.

Repo Open-KRL menyatakan toolchain berlisensi **Apache-2.0**, data jadwal/GTFS **CC-BY 4.0**, dan koordinat OSM **ODbL**. Open-KRL dan JDTrack tidak berafiliasi dengan KAI Commuter. Pernyataan lisensi Open-KRL tidak berarti ada lisensi terbuka resmi dari KAI Commuter.

## Alur pembaruan eksternal

CLI Open-KRL berada di `src/cli/index.ts`. README menyarankan `bun run krl`, tetapi `package.json` pada SHA ini tidak mendaftarkan skrip `krl`; gunakan entry point langsung sampai upstream memperbaikinya. Bun lokal terdeteksi versi 1.4.3. Probe `bun run src/cli/index.ts detect --raw --fail-on-drift` pada audit ini gagal dengan HTTP 403 dari API stasiun upstream, sehingga tangkapan baru, census, build, dan export belum dijalankan.

Jalankan dari workspace eksternal saat endpoint upstream dapat diakses dan pada tipe hari yang sebenarnya:

```text
bun run src/cli/index.ts detect --raw --fail-on-drift
bun run src/cli/index.ts capture --day-type weekday --region jabodetabek --no-commit
bun run src/cli/index.ts census --day-type weekday
bun run src/cli/index.ts capture --day-type saturday --region jabodetabek --no-commit
bun run src/cli/index.ts census --day-type saturday
bun run src/cli/index.ts capture --day-type sunday --region jabodetabek --no-commit
bun run src/cli/index.ts census --day-type sunday
bun run src/cli/index.ts build
bun run src/cli/index.ts export --require-resolved-calendar --require-census-complete
```

Jalankan baris Sabtu pada Sabtu dan baris Minggu pada Minggu. Tinjau hasil setiap tahap sebelum tahap berikutnya; `census` dibutuhkan untuk waktu henti per stasiun. Alur pemeriksaan mingguan adalah `bun run krl detect --fail-on-drift` setelah upstream mendaftarkan skrip `krl`, atau perintah entry point pada blok di atas saat ini. Periksa akses `kci.id` dari runner cloud dan pantau perubahan kecil tiap lin, termasuk Tangerang. Alur ini belum dihubungkan ke CI JDTrack.

Pada staging, Dockerfile backend menyalin `data/openkrl/` ke `/app/data/openkrl/`; paketkan bersama backend ketika rollout API dan frontend dilakukan. Migrasi provenance S2a `005_schedule_provenance.sql` tetap terpisah, dan nilai simulator `synthetic_estimate` tidak diubah.
