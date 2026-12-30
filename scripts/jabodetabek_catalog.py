"""Shared Jabodetabek rail catalog: station codes, aliases, presets, and geometry writers.

Station coordinates are approximate (used for OSM station matching hints and an offline
fallback geometry). Real track/station geometry should come from `scripts.fetch_osm_rail`.
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from backend.geometry import Coord, offset_polyline_m

TIMETABLE_FIELDS = [
    "train_number",
    "headsign",
    "direction_id",
    "service_mask",
    "stop_id",
    "arrival_hhmmss",
    "departure_hhmmss",
    "car_count",
    "car_length_m",
]


def normalize_key(text: str) -> str:
    """Lowercase, strip `Stasiun`/`St.` prefixes and MRT/KRL words, keep only [a-z0-9]."""
    t = str(text).lower().strip()
    t = re.sub(r"^(stasiun|station|stsiun|st\.|stn\.|st)\s+", "", t)
    t = re.sub(r"\b(mrt|krl|commuter line)\b", " ", t)
    return re.sub(r"[^a-z0-9]", "", t)


def format_hhmmss(sec: int) -> str:
    """Format service-day seconds as HH:MM:SS, allowing HH >= 24 for post-midnight runs."""
    sec = int(round(sec))
    if sec < 0:
        raise ValueError(f"Negative time: {sec}")
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


@dataclass(frozen=True)
class StationSpec:
    code: str
    name: str
    lon: float
    lat: float
    aliases: tuple[str, ...] = ()
    dwell_sec: int = 30
    osm_keys: tuple[str, ...] = ()

    def keys(self) -> set[str]:
        return {normalize_key(x) for x in (self.code, self.name, *self.aliases)} - {""}


@dataclass(frozen=True)
class RailPreset:
    preset: str
    namespace: str
    route_id: str
    short_name: str
    long_name: str
    operator_code: str
    color_hex: str
    car_count: int
    car_length_m: float
    dir0_headsign: str
    dir1_headsign: str
    stations: tuple[StationSpec, ...]
    overpass_way_selectors: tuple[str, ...]
    allowed_railway: tuple[str, ...]

    def route_meta(self) -> dict[str, Any]:
        return {
            "preset": self.preset,
            "namespace": self.namespace,
            "route_id": self.route_id,
            "short_name": self.short_name,
            "long_name": self.long_name,
            "operator_code": self.operator_code,
            "mode_category": "rail",
            "color_hex": self.color_hex,
            "car_count": self.car_count,
            "car_length_m": self.car_length_m,
            "dir0_headsign": self.dir0_headsign,
            "dir1_headsign": self.dir1_headsign,
        }

    def bbox(self, pad_deg: float = 0.012) -> tuple[float, float, float, float]:
        """Return (south, west, north, east) for Overpass."""
        lats = [s.lat for s in self.stations]
        lons = [s.lon for s in self.stations]
        return min(lats) - pad_deg, min(lons) - pad_deg, max(lats) + pad_deg, max(lons) + pad_deg

    def index_of(self, code: str) -> int:
        for i, s in enumerate(self.stations):
            if s.code == code:
                return i
        raise KeyError(code)


def _st(code: str, name: str, lon: float, lat: float, *aliases: str,
        dwell: int = 30, osm: Sequence[str] = ()) -> StationSpec:
    return StationSpec(code, name, lon, lat, tuple(aliases), dwell,
                       tuple(osm) if osm else (normalize_key(name),))


MRT_NS = RailPreset(
    preset="mrt-ns",
    namespace="MRT",
    route_id="NS",
    short_name="M",
    long_name="MRT Jakarta Lebak Bulus Grab – Bundaran HI Bank DKI",
    operator_code="MRTJ",
    color_hex="#1D4ED8",
    car_count=6,
    car_length_m=20.0,
    dir0_headsign="Bundaran HI",
    dir1_headsign="Lebak Bulus",
    stations=(
        _st("LBB", "Lebak Bulus Grab", 106.7745, -6.2894, "Lebak Bulus", osm=("lebakbulus",)),
        _st("FTM", "Fatmawati Indomaret", 106.7929, -6.2925, "Fatmawati", osm=("fatmawati",)),
        _st("CPR", "Cipete Raya", 106.7975, -6.2783, "Cipete", osm=("cipete",)),
        _st("HJN", "Haji Nawi", 106.7976, -6.2665, osm=("hajinawi",)),
        _st("BLA", "Blok A", 106.7975, -6.2557, osm=("bloka",)),
        _st("BLM", "Blok M BCA", 106.7982, -6.2443, "Blok M", osm=("blokm",)),
        _st("ASN", "ASEAN", 106.7993, -6.2385, "Sisingamangaraja", osm=("asean", "sisingamangaraja")),
        _st("SNY", "Senayan Mastercard", 106.8023, -6.2266, "Senayan", osm=("senayan",)),
        _st("IST", "Istora Mandiri", 106.8086, -6.2222, "Istora", osm=("istora",)),
        _st("BNH", "Bendungan Hilir", 106.8180, -6.2149, "Benhil", osm=("bendunganhilir",)),
        _st("STB", "Setiabudi Astra", 106.8215, -6.2088, "Setiabudi", osm=("setiabudi",)),
        _st("DKA", "Dukuh Atas BNI", 106.8229, -6.2009, "Dukuh Atas", osm=("dukuhatas",)),
        _st("BHI", "Bundaran HI Bank DKI", 106.8230, -6.1919, "Bundaran HI", "Bundaran Hotel Indonesia",
            osm=("bundaranhi", "bundaranhotelindonesia")),
    ),
    overpass_way_selectors=(
        'way["railway"~"^(subway|light_rail)$"]',
        'way["railway"="rail"]["name"~"MRT",i]',
    ),
    allowed_railway=("subway", "light_rail", "rail"),
)

KRL_BOGOR = RailPreset(
    preset="krl-bogor",
    namespace="KRL",
    route_id="BOGOR",
    short_name="B",
    long_name="KRL Commuter Line Bogor (Bogor – Jakarta Kota)",
    operator_code="KCI",
    color_hex="#E30A16",
    car_count=10,
    car_length_m=20.0,
    dir0_headsign="Jakarta Kota",
    dir1_headsign="Bogor",
    stations=(
        _st("BOO", "Bogor", 106.7906, -6.5950, "BOG"),
        _st("CLT", "Cilebut", 106.8006, -6.5306),
        _st("BJD", "Bojonggede", 106.7950, -6.4934, "Bojong Gede", "BJG", osm=("bojonggede",)),
        _st("CTA", "Citayam", 106.8027, -6.4487, "CTY"),
        _st("DP", "Depok", 106.8178, -6.4049, "DPK"),
        _st("DPB", "Depok Baru", 106.8219, -6.3911),
        _st("POC", "Pondok Cina", 106.8320, -6.3690, "PDC", "Pondok China", osm=("pondokcina", "pondokchina")),
        _st("UI", "Universitas Indonesia", 106.8317, -6.3609, "Univ Indonesia", "Univ. Indonesia"),
        _st("UP", "Universitas Pancasila", 106.8344, -6.3389, "UPC", "Univ Pancasila"),
        _st("LNA", "Lenteng Agung", 106.8352, -6.3306, "LA"),
        _st("TNT", "Tanjung Barat", 106.8388, -6.3077, "TB", "TJB"),
        _st("PSM", "Pasar Minggu", 106.8443, -6.2843, "PSMG"),
        _st("PSMB", "Pasar Minggu Baru", 106.8516, -6.2627, "PMB"),
        _st("DRN", "Duren Kalibata", 106.8553, -6.2552, "DRK", "Kalibata", osm=("durenkalibata", "kalibata")),
        _st("CW", "Cawang", 106.8587, -6.2427, "CWG"),
        _st("TEB", "Tebet", 106.8582, -6.2264),
        _st("MRI", "Manggarai", 106.8501, -6.2100, dwell=60),
        _st("CKI", "Cikini", 106.8413, -6.1986),
        _st("GDD", "Gondangdia", 106.8326, -6.1859),
        _st("JUA", "Juanda", 106.8305, -6.1668),
        _st("SW", "Sawah Besar", 106.8277, -6.1606, "SAW"),
        _st("MGB", "Mangga Besar", 106.8269, -6.1497),
        _st("JAY", "Jayakarta", 106.8231, -6.1413, "JAYA"),
        _st("JAKK", "Jakarta Kota", 106.8146, -6.1376, "Kota", "JAK", osm=("jakartakota",)),
    ),
    overpass_way_selectors=(
        'way["railway"="rail"]["service"!~"^(yard|siding|spur|crossover)$"]["usage"!~"^(industrial|military)$"]',
    ),
    allowed_railway=("rail",),
)

LRT_JABODEBEK_CB = RailPreset(
    preset="lrt-jabodebek-cb",
    namespace="LRT",
    route_id="CB",
    short_name="CB",
    long_name="LRT Jabodebek Lin Cibubur (Harjamukti – Dukuh Atas)",
    operator_code="LRTJ",
    color_hex="#059669",
    car_count=6,
    car_length_m=18.0,
    dir0_headsign="Dukuh Atas",
    dir1_headsign="Harjamukti",
    stations=(
        _st("HJM", "Harjamukti", 106.8968, -6.3738, "Cibubur"),
        _st("CRC", "Ciracas", 106.8856, -6.3228),
        _st("KPR", "Kampung Rambutan", 106.8813, -6.3097, "Rambutan"),
        _st("TMI", "Taman Mini", 106.8809, -6.2923, "TMII"),
        _st("CWG", "Cawang", 106.8712, -6.2458, "Cawang LRT"),
        _st("CLW", "Ciliwung", 106.8602, -6.2435),
        _st("CKO", "Cikoko", 106.8548, -6.2432, "Cikoko Stasiun Cawang"),
        _st("PCR", "Pancoran", 106.8421, -6.2422),
        _st("KNG", "Kuningan", 106.8328, -6.2286),
        _st("RSD", "Rasuna Said", 106.8315, -6.2215),
        _st("STB", "Setiabudi", 106.8300, -6.2094),
        _st("DKA", "Dukuh Atas", 106.8240, -6.2044, "Dukuh Atas BNI"),
    ),
    overpass_way_selectors=(
        'way["railway"~"^(light_rail|monorail|rail)$"]["name"~"LRT|Jabodebek",i]',
        'way["railway"="light_rail"]',
    ),
    allowed_railway=("light_rail", "monorail", "rail"),
)

LRT_JABODEBEK_BK = RailPreset(
    preset="lrt-jabodebek-bk",
    namespace="LRT",
    route_id="BK",
    short_name="BK",
    long_name="LRT Jabodebek Lin Bekasi (Jatimulya – Dukuh Atas)",
    operator_code="LRTJ",
    color_hex="#0D9488",
    car_count=6,
    car_length_m=18.0,
    dir0_headsign="Dukuh Atas",
    dir1_headsign="Jatimulya",
    stations=(
        _st("JTM", "Jatimulya", 107.0189, -6.2591, "Bekasi Timur LRT"),
        _st("BKB", "Bekasi Barat", 106.9896, -6.2537, "Revo Town"),
        _st("CK2", "Cikunir 2", 106.9685, -6.2547),
        _st("CK1", "Cikunir 1", 106.9557, -6.2557),
        _st("JBB", "Jatibening Baru", 106.9248, -6.2571),
        _st("HLM", "Halim", 106.8856, -6.2464),
        _st("CWG", "Cawang", 106.8712, -6.2458, "Cawang LRT"),
        _st("CLW", "Ciliwung", 106.8602, -6.2435),
        _st("CKO", "Cikoko", 106.8548, -6.2432),
        _st("PCR", "Pancoran", 106.8421, -6.2422),
        _st("KNG", "Kuningan", 106.8328, -6.2286),
        _st("RSD", "Rasuna Said", 106.8315, -6.2215),
        _st("STB", "Setiabudi", 106.8300, -6.2094),
        _st("DKA", "Dukuh Atas", 106.8240, -6.2044, "Dukuh Atas BNI"),
    ),
    overpass_way_selectors=(
        'way["railway"~"^(light_rail|monorail|rail)$"]["name"~"LRT|Jabodebek",i]',
        'way["railway"="light_rail"]',
    ),
    allowed_railway=("light_rail", "monorail", "rail"),
)

LRT_JAKARTA = RailPreset(
    preset="lrt-jakarta",
    namespace="LRTJ",
    route_id="S",
    short_name="S",
    long_name="LRT Jakarta (Pegangsaan Dua – Velodrome)",
    operator_code="LRTJKT",
    color_hex="#EA580C",
    car_count=2,
    car_length_m=17.0,
    dir0_headsign="Velodrome",
    dir1_headsign="Pegangsaan Dua",
    stations=(
        _st("PGD", "Pegangsaan Dua", 106.9154, -6.1553),
        _st("BVU", "Boulevard Utara", 106.9068, -6.1579),
        _st("BVS", "Boulevard Selatan", 106.9001, -6.1666),
        _st("PLM", "Pulomas", 106.8937, -6.1763),
        _st("EQS", "Equestrian", 106.8919, -6.1856),
        _st("VLD", "Velodrome", 106.8906, -6.1922),
    ),
    overpass_way_selectors=(
        'way["railway"~"^(light_rail|rail)$"]',
    ),
    allowed_railway=("light_rail", "rail"),
)

KRL_CIKARANG = RailPreset(
    preset="krl-cikarang",
    namespace="KRL",
    route_id="CIKARANG",
    short_name="C",
    long_name="KRL Commuter Line Cikarang (Cikarang – Bekasi – Manggarai – Kampung Bandan)",
    operator_code="KCI",
    color_hex="#2563EB",
    car_count=10,
    car_length_m=20.0,
    dir0_headsign="Kampung Bandan",
    dir1_headsign="Cikarang",
    stations=(
        _st("CKR", "Cikarang", 107.1450, -6.2554),
        _st("MTM", "Metland Telagamurni", 107.1128, -6.2552, "Telagamurni"),
        _st("CIT", "Cibitung", 107.0844, -6.2614),
        _st("TB", "Tambun", 107.0566, -6.2616),
        _st("BKST", "Bekasi Timur", 107.0195, -6.2454),
        _st("BKS", "Bekasi", 106.9994, -6.2363),
        _st("KRI", "Kranji", 106.9793, -6.2244),
        _st("CUK", "Cakung", 106.9522, -6.2193),
        _st("KLDB", "Klender Baru", 106.9401, -6.2178),
        _st("BUA", "Buaran", 106.9234, -6.2156),
        _st("KLD", "Klender", 106.8998, -6.2133),
        _st("JNG", "Jatinegara", 106.8703, -6.2152),
        _st("MTR", "Matraman", 106.8590, -6.2121),
        _st("MRI", "Manggarai", 106.8501, -6.2100, dwell=60),
        _st("SUD", "Sudirman", 106.8232, -6.2024),
        _st("BNC", "BNI City", 106.8204, -6.2008, "Sudirman Baru"),
        _st("KAT", "Karet", 106.8161, -6.2007),
        _st("THB", "Tanah Abang", 106.8109, -6.1857),
        _st("DU", "Duri", 106.8012, -6.1553),
        _st("AK", "Angke", 106.8007, -6.1449),
        _st("KPB", "Kampung Bandan", 106.8286, -6.1325),
    ),
    overpass_way_selectors=(
        'way["railway"="rail"]["service"!~"^(yard|siding|spur|crossover)$"]["usage"!~"^(industrial|military)$"]',
    ),
    allowed_railway=("rail",),
)

KRL_RANGKASBITUNG = RailPreset(
    preset="krl-rangkasbitung",
    namespace="KRL",
    route_id="RANGKAS",
    short_name="R",
    long_name="KRL Commuter Line Rangkasbitung (Rangkasbitung – Serpong – Tanah Abang)",
    operator_code="KCI",
    color_hex="#16A34A",
    car_count=10,
    car_length_m=20.0,
    dir0_headsign="Tanah Abang",
    dir1_headsign="Rangkasbitung",
    stations=(
        _st("RK", "Rangkasbitung", 106.2512, -6.3529),
        _st("CTR", "Citeras", 106.3401, -6.3323),
        _st("MJ", "Maja", 106.3958, -6.3315),
        _st("CKY", "Cikoya", 106.4163, -6.3292),
        _st("TGS", "Tigaraksa", 106.4408, -6.3270),
        _st("TEJ", "Tenjo", 106.4648, -6.3237),
        _st("DAR", "Daru", 106.4926, -6.3380),
        _st("CJT", "Cilejit", 106.5096, -6.3543),
        _st("PRP", "Parung Panjang", 106.5698, -6.3446),
        _st("CCY", "Cicayur", 106.6184, -6.3338),
        _st("CSK", "Cisauk", 106.6410, -6.3249),
        _st("SRP", "Serpong", 106.6656, -6.3198),
        _st("RU", "Rawa Buntu", 106.6763, -6.3144),
        _st("SDM", "Sudimara", 106.7126, -6.2966),
        _st("JMU", "Jurangmangu", 106.7294, -6.2892),
        _st("PDJ", "Pondok Ranji", 106.7445, -6.2768),
        _st("KBY", "Kebayoran", 106.7824, -6.2371),
        _st("PLM", "Palmerah", 106.7975, -6.2073),
        _st("THB", "Tanah Abang", 106.8109, -6.1857),
    ),
    overpass_way_selectors=(
        'way["railway"="rail"]["service"!~"^(yard|siding|spur|crossover)$"]["usage"!~"^(industrial|military)$"]',
    ),
    allowed_railway=("rail",),
)

KRL_TANGERANG = RailPreset(
    preset="krl-tangerang",
    namespace="KRL",
    route_id="TANGERANG",
    short_name="T",
    long_name="KRL Commuter Line Tangerang (Tangerang – Duri)",
    operator_code="KCI",
    color_hex="#9333EA",
    car_count=8,
    car_length_m=20.0,
    dir0_headsign="Duri",
    dir1_headsign="Tangerang",
    stations=(
        _st("TNG", "Tangerang", 106.6327, -6.1763),
        _st("TTI", "Tanah Tinggi", 106.6458, -6.1755),
        _st("BPR", "Batuceper", 106.6661, -6.1726),
        _st("PI", "Poris", 106.6849, -6.1695),
        _st("KDS", "Kalideres", 106.7037, -6.1664),
        _st("RW", "Rawa Buaya", 106.7235, -6.1631),
        _st("BOI", "Bojong Indah", 106.7364, -6.1610),
        _st("TKO", "Taman Kota", 106.7556, -6.1583),
        _st("PSG", "Pesing", 106.7717, -6.1613),
        _st("GGL", "Grogol", 106.7891, -6.1618),
        _st("DU", "Duri", 106.8012, -6.1553),
    ),
    overpass_way_selectors=(
        'way["railway"="rail"]["service"!~"^(yard|siding|spur|crossover)$"]["usage"!~"^(industrial|military)$"]',
    ),
    allowed_railway=("rail",),
)

PRESETS: dict[str, RailPreset] = {
    p.preset: p
    for p in (
        MRT_NS,
        KRL_BOGOR,
        LRT_JABODEBEK_CB,
        LRT_JABODEBEK_BK,
        LRT_JAKARTA,
        KRL_CIKARANG,
        KRL_RANGKASBITUNG,
        KRL_TANGERANG,
    )
}

EXTRA_STATION_ALIASES: dict[str, StationSpec] = {
    "NMO": _st("NMO", "Nambo", 106.906269, -6.466282),  # OSM node 1228345071
    "CBN": _st("CBN", "Cibinong", 106.852520, -6.464248),  # OSM node 1228345128
    "PDRG": _st("PDRG", "Pondok Rajeg", 106.824296, -6.460783),  # OSM node 1228345121
    "PSE": _st("PSE", "Pasar Senen", 106.8442, -6.1744),
}


def resolve_station(preset: RailPreset, text: str) -> StationSpec:
    """Resolve a station name/code/alias (e.g. `DP`, `Depok Baru`, `MRI`, `JAKK`) to a StationSpec."""
    key = normalize_key(text)
    if not key:
        raise ValueError(f"Empty station name: {text!r}")
    for st in preset.stations:
        if key in st.keys():
            return st
    for st in EXTRA_STATION_ALIASES.values():
        if key in st.keys():
            return st
    raise ValueError(f"Unknown {preset.preset} station {text!r} (normalized {key!r})")


def write_rail_outputs(
    preset: RailPreset,
    centerline: Sequence[Coord],
    station_points: Sequence[tuple[StationSpec, float, float]],
    out_dir: Path,
    *,
    parallel_offset_m: float = 4.5,
    source: str = "osm",
) -> dict[str, Path]:
    """Write track_dir0/1.geojson, stops.csv and route.json for a stitched rail centerline.

    `parallel_offset_m` is the total separation between the two directions (each direction is
    shifted half of it to its left), so opposing trains never overlap on single-line OSM data.
    """
    if len(centerline) < 2:
        raise ValueError("Centerline needs at least 2 coordinates")
    out_dir.mkdir(parents=True, exist_ok=True)
    half = max(0.0, parallel_offset_m) / 2.0
    coords = [(float(x), float(y)) for x, y in centerline]
    dir0 = offset_polyline_m(coords, half) if half else coords
    dir1 = offset_polyline_m(list(reversed(coords)), half) if half else list(reversed(coords))

    paths: dict[str, Path] = {}
    for direction, line, headsign in ((0, dir0, preset.dir0_headsign), (1, dir1, preset.dir1_headsign)):
        feature = {
            "type": "Feature",
            "properties": {
                "preset": preset.preset,
                "direction_id": direction,
                "headsign": headsign,
                "source": source,
                "parallel_offset_m": parallel_offset_m,
            },
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(lon, 7), round(lat, 7)] for lon, lat in line],
            },
        }
        path = out_dir / f"track_dir{direction}.geojson"
        path.write_text(json.dumps(feature, ensure_ascii=False), encoding="utf-8")
        paths[f"track_dir{direction}"] = path

    stops_path = out_dir / "stops.csv"
    with stops_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["stop_id", "name", "lat", "lon", "default_dwell_s"])
        for spec, lon, lat in station_points:
            writer.writerow([spec.code, spec.name, f"{lat:.7f}", f"{lon:.7f}", spec.dwell_sec])
    paths["stops"] = stops_path

    route_path = out_dir / "route.json"
    meta = preset.route_meta()
    meta["geometry_source"] = source
    meta["parallel_offset_m"] = parallel_offset_m
    route_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    paths["route"] = route_path
    return paths


def write_fallback_geometry(
    preset: RailPreset, out_dir: Path, *, parallel_offset_m: float = 4.5, overwrite: bool = False
) -> dict[str, Path] | None:
    """Write approximate straight-line geometry from catalog coordinates (offline fallback)."""
    if not overwrite and (out_dir / "stops.csv").is_file() and (out_dir / "track_dir0.geojson").is_file():
        return None
    centerline = [(s.lon, s.lat) for s in preset.stations]
    points = [(s, s.lon, s.lat) for s in preset.stations]
    return write_rail_outputs(
        preset, centerline, points, out_dir, parallel_offset_m=parallel_offset_m, source="catalog_fallback"
    )


def write_timetable_csv(rows: Sequence[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=TIMETABLE_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row[k] for k in TIMETABLE_FIELDS})
