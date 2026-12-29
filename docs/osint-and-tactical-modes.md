# Hazard snapshots, display filters and voice commands

Open **Lapisan & filter** in the map toolbar. On mobile, select **Peta** first. Both hazard layers start off, the display starts in Normal and the microphone is idle. MapLibre GL JS 4.7.1 stays on Mercator. This installed version has no globe projection switch.

## Configure read-only feeds

Set these backend environment variables before starting the API. Both switches default to `0`, all other fields to empty. No browser key, background worker or scheduled polling is needed.

| Variable | Configuration |
| --- | --- |
| `OSINT_EARTHQUAKES_ENABLED` | Set to `1` to permit requests |
| `OSINT_EARTHQUAKES_URL` | A [USGS GeoJSON summary](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php), for example [all events from the past day](https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson). No key required. |
| `OSINT_WILDFIRES_ENABLED` | Set to `1` to permit requests |
| `OSINT_WILDFIRES_URL` | Copy an authorized [NASA FIRMS Area CSV](https://firms.modaps.eosdis.nasa.gov/api/area/) URL. Replace the key path component with the literal `{MAP_KEY}`. Use a supported product, a verified small bounding box in west,south,east,north order, and 1–5 days. Omit the optional date. |
| `OSINT_FIRMS_MAP_KEY` | Supply the free NASA MAP_KEY separately through server secret configuration. Never put it in a client variable, log or committed file. |

These two adapters accept only the official USGS and FIRMS HTTPS hosts and supported paths. See [BMKG Open Data](bmkg-open-data.md) for separate earthquake, forecast and CAP warning controls. Follow provider attribution and transaction limits. Smaller regions and shorter windows help avoid the 2 MiB and 10,000-point limits. Oversized responses fail closed.

Switching a layer on requests one snapshot from `GET /api/osint/earthquakes` or `GET /api/osint/wildfires`. Switch it off and on to refresh. One API worker shares concurrent requests and caches both successes and failures for 5 minutes (USGS) or 20 minutes (FIRMS). Multiple workers have independent caches. Disabled layers do not poll. An explicit voice request can still read a snapshot without enabling a layer. The API returns disabled, unconfigured, unavailable or ok. An empty result is never filled with simulated events.

FIRMS shows the fetch time. Quake summaries show the newest event time per source. Click a point for its observation time in WIB. A dash indicates missing data. USGS depth is in km. FIRMS brightness is in kelvin, fire radiative power in MW, and confidence retains the product's original scale or category. A satellite hotspot alone does not confirm a wildfire. Use official alerts for safety decisions.

## Display and voice

Choose a preset to replace the situational layers. **Normal** clears them and keeps the transit and traffic controls intact. Each layer requests a snapshot when enabled. The light canvas frame leaves credits and controls readable. These modes use area forecasts and reported events, with no radar, infrared or night-vision camera feed.

| Preset | Requested data |
| --- | --- |
| FLIR · mode suhu | BMKG temperature and NASA FIRMS hotspots |
| NVG · mode cuaca | BMKG conditions, wind and early warnings |
| CRT · mode gempa | BMKG and USGS earthquakes. Size encodes magnitude and color encodes depth. Grey indicates missing depth. |

Use **Cuaca BMKG** to select Suhu, Kelembapan, Angin or Kondisi / Hujan independently. **Mati** removes weather. Click a forecast for village, city, measurements, issue and validity times in WIB. Cards remain available when coordinates are missing. The panel reports disabled or unavailable sources separately.

**Ringkasan Suara** works without a microphone. It reads one representative forecast (first configured village available), the active warning count and up to three headlines, the newest BMKG quake with USGS fallback, and the last fleet counts. The fleet summary separates GPS, community, traffic-adjusted schedule simulation and schedule simulation. It does not measure road congestion.

For commands, select ID or EN and press **Tekan dan bicara**. Recognition uses a secure browser context and microphone permission, with an eight-second limit and English fallback for unsupported Indonesian. JDTrack sends no audio or transcript to its backend. The [browser recognition engine](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition) may process audio online. Speech synthesis prefers Indonesian. Visible text and polite live announcements carry results even without a voice. Recognition errors and permission denials use assertive announcements. Use **Stop Audio** or **Escape** to stop playback, listening and pending answers. Escape leaves editable fields and selects alone.

| Action | Example phrases |
| --- | --- |
| Status | Cuaca Depok, suhu Bekasi, angin Jakarta Pusat, kelembapan Tangerang, hujan Bogor |
| Briefings | Peringatan dini, cuaca ekstrem, cek gempa, gempa terbaru, ringkasan armada, status lalu lintas, bantuan |
| Navigate | Ke Depok, pergi ke Monas, fly to Bogor, go to Manggarai, reset Jabodetabek |
| Layers | Nyalakan gempa, matikan karhutla, lalu lintas mati, earthquakes off, wildfires on, hotspot on, traffic off |
| Display | FLIR, NVG, CRT, normal, matikan filter |
| Theme | Tema terang, gelap, otomatis, light, dark theme, auto |

Destinations use existing [transit seed coordinates](../scripts/build_static_transit.py) for Bogor, Depok, Depok Baru, Manggarai and Monas. Jakarta and the wider Jabodetabek reset use the [initial map center](../frontend/src/components/TransitMap.tsx). The reset also restores north-up orientation and flat pitch.

Run the offline checks with `.venv\Scripts\python.exe -m pytest -q` from the root and `node --test tests/osint.cjs` from frontend.
