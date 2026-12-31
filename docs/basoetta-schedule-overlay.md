# Basoetta airport rail dated snapshot

The 31 December KCI capture contains 36 Basoetta itineraries: 30 Manggarai to Soekarno-Hatta, three Bogor to Soekarno-Hatta, and three Soekarno-Hatta to Bogor. No regular Soekarno-Hatta to Manggarai rows were captured. Do not infer missing reverse departures or extrapolate the capture to another date.

KCI's [operator list of passenger stops](https://www.kci.id/informasi-publik/berita/catat-6-450-pengguna-per-hari-tarif-promo-commuter-line-basoetta-3-ribu-rupiah-masih-berlaku) names Manggarai, BNI City, Duri, Rawa Buaya, Batuceper and Basoetta. The [DJKA announcement of the Bogor extension](https://djka.kemenhub.go.id/post/view?id=4091) adds Bogor and Depok Baru. The existing capture contains timestamps at stations that trains merely pass. The builder retains the 228 passenger station anchors only, omitting 408 through-station anchors. The single published timestamp at each passenger station remains source data, estimated arrival/dwell and position remain estimates. Train IDs are from KCI, no invented formation sizes. The standard KCI read-only trip endpoint returns the filtered itinerary; existing KCI station departure board is unchanged.

Use real OSM geometry already audited for the Bogor, Cikarang and Tangerang corridors. For the Batuceper–airport branch, save the following Overpass JSON under `.tmp/basoetta-overpass.json`. The branch graph excludes yard/siding/airport Skytrain and validates station-distance and continuity. Geometry © OpenStreetMap contributors, ODbL; station joins and opposite-direction offsets are visual estimates, not track or platform assignments.

```text
[out:json][timeout:25];(way[railway=rail][service!~"yard|siding|spur|crossover"](-6.178,106.610,-6.108,106.685);node[railway~"station|halt"](-6.178,106.610,-6.108,106.685);node[public_transport=station](-6.178,106.610,-6.108,106.685););out body;>;out skel qt;
```

Build a new separate artifact, never overwrite the existing deployed one:

```powershell
.\.venv\Scripts\python.exe -m scripts.build_basoetta_overlay data/openkrl/manual_snapshots/kci-2026-12-31-8cb818ce90007fb8.json --date 2026-12-31 --base data/static-kci/2026-12-31-kci-lrtj-audited --geometry-base data/static --branch .tmp/basoetta-overpass.json --output data/static-kci/2026-12-31-kci-lrtj-basoetta-audited --allow-partial
```

The resulting static bundle uses the same strict dated KCI provenance; prior KCI and LRT Jakarta data, routes, trips and itinerary endpoints are retained. No production deployment, DB or CCTV writes occur during build.

## Remaining source gaps

- [KAI's dated Nataru notice](https://www.kai.id/publikasi/siaran-pers/dirut-kai-pemerintah-gratiskan-krl-dan-lrt-di-jabodetabek-pada-31-desember-dan-1-januari) confirms LRT Jabodebek service extension until approximately 02:13 on 1 January. The operator's [station schedule page](https://lrtjabodebek.kai.id/jadwal-keberangkatan) could not be accessed directly; its indexed normal weekday/weekend timetable cannot establish actual Dec31 service. Capture the operator's current dated full schedule (or a valid service-day table from Access by KAI), including direction/line and all times, before mapping those trains.
- [TransJakarta's official open-data listing](https://ppid.transjakarta.co.id/informasi/berkala) publishes CC BY 4.0 GTFS Static. Nearly all frequency intervals lack exact departures and do not qualify for individual vehicle simulations. Official [real-time tracking is provided in Google Maps](https://transjakarta.co.id/berita/informasi-real-time-transjakarta-kini-tersedia-di-google-maps) and the operator's [TJ app](https://transjakarta.co.id/berita/aplikasi-tj-transjakarta-bawa-pulang-penghargaan-indonesia-digital-sustainability-awards-2025), but there is no verified public redistributable real-time feed. Request an authorized GTFS-RT or live GPS feed through PPID/partnership; do not scrape/replay app credentials or claim static headways as live vehicles.
