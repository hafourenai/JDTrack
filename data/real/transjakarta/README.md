# TransJakarta GTFS Data

- **Official Source**: `https://gtfs.transjakarta.co.id/files/file_gtfs.zip`
- **Publisher**: PT Transportasi Jakarta (PPID Open Data Portal, `https://ppid.transjakarta.co.id/`)
- **License**: Creative Commons Attribution 4.0 International (CC BY 4.0)
- **Local Path**: `data/real/transjakarta/gtfs.zip` (excluded from Git via `.gitignore`)

> Note: The upstream server returns HTTP 500 on `HEAD` requests (`curl -I`), so always fetch using `GET`.

## Fetch & Validate

```powershell
.\.venv\Scripts\python.exe -m scripts.fetch_transjakarta_gtfs
```

The script downloads atomically via a `.part` file, verifies ZIP integrity (`testzip()`), confirms required tables (`routes.txt`, `stops.txt`, `trips.txt`, `stop_times.txt`), and prints byte size, SHA-256, and per-table row counts.

## Service Tiers (`--gtfs-tier`) for VPS Sizing (2 vCPU / 4 GB RAM)

In `scripts.build_jabodetabek`, `--gtfs-tier` controls which TransJakarta routes are ingested:

| Tier | Routes Included | Purpose |
|------|-----------------|---------|
| `brt` | BRT corridors only (~31 routes) | Lowest memory & WebSocket payload profile |
| `bus` *(CLI default)* | BRT + Angkutan Umum Integrasi (Non-BRT) + Transjabodetabek + Royaltrans + Rusun + Bus Wisata (~143 routes; excludes `Mikrotrans` / `JAK.*`) | Recommended default for 2 vCPU / 4 GB RAM VPS (cuts ~68% of `stop_times` and ~2,938 simultaneous angkot) |
| `all` | All 241 routes including 98 `Mikrotrans` (`JAK.*`) | Full network dataset (heavier DB/RAM/snapshot footprint) |

Example multimodal rebuild:

```powershell
.\.venv\Scripts\python.exe -m scripts.build_jabodetabek `
  --database-url "postgresql://transit:transit@127.0.0.1:5433/transit" `
  --timetable-dir data/real/mrt-ns `
  --timetable-dir data/real/krl-bogor `
  --timetable-dir data/real/krl-cikarang `
  --timetable-dir data/real/krl-rangkasbitung `
  --timetable-dir data/real/krl-tangerang `
  --timetable-dir data/real/lrt-jabodebek-bk `
  --timetable-dir data/real/lrt-jabodebek-cb `
  --timetable-dir data/real/lrt-jakarta `
  --gtfs-zip data/real/transjakarta/gtfs.zip `
  --gtfs-tier bus `
  --corridors-preset jabodetabek-30 `
  --clean
```
