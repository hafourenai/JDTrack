# BMKG Open Data

All three layers are opt-in snapshots. In **Peta → Lapisan & filter**, enable Gempa BMKG, choose a Cuaca BMKG metric or enable Peringatan Dini BMKG. Switch off and back on to request a fresh snapshot subject to cache expiry. Voice examples include “nyalakan gempa BMKG”, “cuaca on”, “weather off”, “warnings on” and “matikan peringatan”. The existing Gempa command still selects USGS.

## Verified sources

Read-only checks returned HTTP 200 for each listed feed, all nine forecast codes and sampled CAP details. No API key is required. BMKG specifies **60 requests per minute per IP** and requires credit in the application. Keep **Sumber: BMKG** visible and review the [terms of use](https://www.bmkg.go.id/ketentuan-penggunaan) before public or commercial deployment. Use documented open-data services only.

| JDTrack GET under /api/osint/bmkg | Official source and response | BMKG updates | Worker cache |
| --- | --- | --- | --- |
| /earthquakes | [Latest JSON](https://www.bmkg.go.id/publik/gempa) and [15 felt events JSON](https://www.bmkg.go.id/publik/gempa/dirasakan) | Event-driven | 5 min |
| /weather | [Forecast JSON](https://www.bmkg.go.id/publik/cuaca/31.71.03.1001) per village | Twice daily, three-day horizon | 15 min |
| /warnings | [Active RSS XML](https://www.bmkg.go.id/alerts/nowcast/id) and linked CAP XML | As issued | 5 min |

- [Earthquake fields](https://www.bmkg.go.id/data/gempabumi) use latitude then longitude. The adapter reverses these for GeoJSON and deduplicates by instant and coordinates. It displays felt intensity only when supplied. A validated returned filename may link to `https://cdn.bmkg.go.id/{Shakemap}`. JDTrack never fetches the image.
- [Forecast fields](https://www.bmkg.go.id/data/prakiraan-cuaca) describe forecasts, not station observations. The panel shows the next valid forecast per configured village with issue and valid times in WIB. Missing measurements are shown as a dash. Representative villages do not describe an entire city.
- [Warning format](https://www.bmkg.go.id/data/cap) uses the Indonesian RSS directory and `https://www.bmkg.go.id/alerts/nowcast/id/{kode_detail_cap}_alert.xml` links returned there. The parser accepts UTF-8 XML without DTDs or entity declarations. Only Actual Alert/Update notices within their effective and expiry times are displayed. CAP polygons are drawn only when supplied. Expiry removes old warnings without another network request.
- Regional selection checks Jakarta, West Java and Banten RSS entries and looks for Jabodetabek, Jakarta, Bogor, Depok, Tangerang, Tangsel or Bekasi in CAP text or area names. It is a text filter, not an administrative boundary intersection. District-only descriptions can be missed and polygons can extend outside the metro area. “Tidak ada peringatan aktif” means no matches in the snapshot. Check [BMKG](https://www.bmkg.go.id/) directly for safety decisions.

## Forecast schema and map coverage

The original offline weather excerpts contained no coordinates. A public check on 29 December 2026 matched all nine codes below to numeric `data[0].lokasi.lon` and `lat` in the same records as their forecasts. The endpoint keeps its original `items` and count. For each selected forecast with finite longitude in [−180, 180] and latitude in [−90, 90], `features` adds a GeoJSON Point in longitude, latitude order with the item as properties. Missing or invalid coordinates leave a card with no marker. There is no coordinate lookup or interpolation.

[BMKG's parameter definitions](https://www.bmkg.go.id/data/prakiraan-cuaca) specify `ws` in km/h and `wd` as the direction of origin. JDTrack passes these through as `wind` and `direction`. Arrows point downwind using the compass code plus 180° (W points east). The Depok sample also contained `wd_deg` and `wd_to`, which are not exposed. CALM, VAR, unknown and absent directions have no arrow. The sampled slot contained no rainfall rate. The parser uses `weather_desc` as `condition` and never converts a category to mm/h. See [map and voice controls](osint-and-tactical-modes.md#display-and-voice).

## Staging setup

Manually append missing entries to the existing `.env.staging`. Edit existing keys in place. **Never overwrite the file**, duplicate entries, or commit local configuration. Start with one service and one area. The example below supplies reviewed URLs and retains the off switches. Repository URL and area defaults are empty.

```dotenv
OSINT_BMKG_EARTHQUAKES_ENABLED=0
OSINT_BMKG_EARTHQUAKES_URL=https://www.bmkg.go.id/publik/gempa
OSINT_BMKG_WEATHER_ENABLED=0
OSINT_BMKG_WEATHER_URL=https://www.bmkg.go.id/publik/cuaca/{adm4}
OSINT_BMKG_WEATHER_AREAS=31.71.03.1001
OSINT_BMKG_WARNINGS_ENABLED=0
OSINT_BMKG_WARNINGS_URL=https://www.bmkg.go.id/alerts/nowcast/id
```

Set only the desired switches to `1`. Keep the weather placeholder literal. Use a comma-separated list of distinct codes from the table below. All nine were matched against the official forecast response's `lokasi.adm4`, village and city fields.

| City | Village | adm4 |
| --- | --- | --- |
| Jakarta Pusat | Kemayoran | 31.71.03.1001 |
| Jakarta Utara | Tanjung Priok | 31.72.02.1001 |
| Jakarta Barat | Cengkareng Timur | 31.73.01.1006 |
| Jakarta Selatan | Pancoran | 31.74.08.1001 |
| Jakarta Timur | Rawamangun | 31.75.02.1005 |
| Depok | Pancoran Mas | 32.76.01.1008 |
| Bogor | Baranangsiang | 32.71.02.1002 |
| Bekasi | Margahayu | 32.75.01.1002 |
| Tangerang | Sukasari | 36.71.01.1007 |

For Stage H on EC2, rebuild the backend image and recreate the staging `api` service to install the new parser and read the environment. Deploy the updated frontend as well. Restarting the old image alone leaves weather features empty. Verify the three local routes and check the panel attribution. To roll back, set the switches to `0` and recreate the API. No migrations are needed.

Each worker shares in-flight reads and caches failures. Each refresh has an 18-second elapsed budget checked between reads, a five-second socket timeout and 2 MiB total response allowance. Upstream requests are sequential within each feed, limited to nine villages or eight CAP details plus the index. No redirects, retries or background polling. A failure yields unavailable instead of an incomplete alert list. Budget requests across workers sharing an IP, especially on cold starts. Each worker can use up to 20 requests when all three caches are cold.

## Queued, unverified candidates

Flood and water-level (TMA) data, SiPongi and official transit feeds require separate source, permissions and reliability checks. No integrations for them are included.
