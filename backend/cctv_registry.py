"""CCTV provider & camera registry models, PostGIS loader, and file fallback."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.config import Settings

log = logging.getLogger(__name__)

SourceType = Literal["kemenhub", "atcs_dishub", "toll_operator", "other"]
DeliveryMode = Literal["direct", "proxy_snapshot", "proxy_hls", "embed"]
StreamType = Literal["hls", "snapshot"]


class CctvProvider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str
    name: str
    source_type: SourceType
    cors_policy: str = "unknown"
    referer_required: bool = False
    tos_note: str = ""


class CctvCameraSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_id: str
    provider_id: str
    name: str
    corridor: str
    zone: str
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    bearing: float | None = Field(default=None, ge=0, lt=360)
    delivery_mode: DeliveryMode
    stream_type: StreamType
    upstream_stream_url: str | None = None
    upstream_snapshot_url: str | None = None
    referer_header: str | None = None
    poll_ttl_sec: int = Field(default=8, ge=1, le=300)
    enabled: bool = True
    featured: bool = True


@dataclass(frozen=True)
class CctvRegistry:
    providers: dict[str, CctvProvider]
    cameras: dict[str, CctvCameraSpec]

    @classmethod
    def empty(cls) -> "CctvRegistry":
        return cls(providers={}, cameras={})


def parse_registry_payload(raw: dict[str, Any]) -> CctvRegistry:
    """Validate a parsed JSON/YAML registry dict, ignoring `_`-prefixed metadata keys."""
    raw_providers = raw.get("providers") or []
    raw_cameras = raw.get("cameras") or []
    providers = {
        p.provider_id: p for p in (CctvProvider.model_validate(item) for item in raw_providers)
    }
    cameras: dict[str, CctvCameraSpec] = {}
    for item in raw_cameras:
        cam = CctvCameraSpec.model_validate(item)
        if cam.provider_id not in providers:
            raise ValueError(f"Camera {cam.camera_id!r} references unknown provider {cam.provider_id!r}")
        cameras[cam.camera_id] = cam
    return CctvRegistry(providers=providers, cameras=cameras)


def load_registry_file(path: Path) -> CctvRegistry:
    if not path.is_file():
        return CctvRegistry.empty()
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        import yaml
        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Registry file {path} must contain a JSON/YAML object")
    return parse_registry_payload(data)


def write_registry_file(payload: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        import yaml
        path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def import_registry_db(database_url: str, registry: CctvRegistry) -> None:
    import psycopg

    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for p in registry.providers.values():
            cur.execute(
                """
                INSERT INTO cctv_providers (
                    provider_id, name, source_type, cors_policy, referer_required, tos_note
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (provider_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    source_type = EXCLUDED.source_type,
                    cors_policy = EXCLUDED.cors_policy,
                    referer_required = EXCLUDED.referer_required,
                    tos_note = EXCLUDED.tos_note
                """,
                (p.provider_id, p.name, p.source_type, p.cors_policy, p.referer_required, p.tos_note),
            )
        for c in registry.cameras.values():
            cur.execute(
                """
                INSERT INTO cctv_cameras (
                    camera_id, provider_id, name, corridor, zone, geom, bearing,
                    delivery_mode, stream_type, upstream_stream_url, upstream_snapshot_url,
                    referer_header, poll_ttl_sec, enabled, featured
                ) VALUES (
                    %s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s,
                    %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (camera_id) DO UPDATE SET
                    provider_id = EXCLUDED.provider_id,
                    name = EXCLUDED.name,
                    corridor = EXCLUDED.corridor,
                    zone = EXCLUDED.zone,
                    geom = EXCLUDED.geom,
                    bearing = EXCLUDED.bearing,
                    delivery_mode = EXCLUDED.delivery_mode,
                    stream_type = EXCLUDED.stream_type,
                    upstream_stream_url = EXCLUDED.upstream_stream_url,
                    upstream_snapshot_url = EXCLUDED.upstream_snapshot_url,
                    referer_header = EXCLUDED.referer_header,
                    poll_ttl_sec = EXCLUDED.poll_ttl_sec,
                    enabled = EXCLUDED.enabled,
                    featured = EXCLUDED.featured
                """,
                (
                    c.camera_id,
                    c.provider_id,
                    c.name,
                    c.corridor,
                    c.zone,
                    c.lon,
                    c.lat,
                    c.bearing,
                    c.delivery_mode,
                    c.stream_type,
                    c.upstream_stream_url,
                    c.upstream_snapshot_url,
                    c.referer_header,
                    c.poll_ttl_sec,
                    c.enabled,
                    c.featured,
                ),
            )


def load_registry_db(database_url: str, registry_file: Path | None = None) -> CctvRegistry:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=2) as conn:
        providers = {
            row["provider_id"]: CctvProvider.model_validate(row)
            for row in conn.execute(
                "SELECT provider_id, name, source_type, cors_policy, referer_required, tos_note FROM cctv_providers ORDER BY provider_id"
            ).fetchall()
        }
        try:
            rows = conn.execute(
                """SELECT camera_id, provider_id, name, corridor, zone, ST_X(geom) AS lon, ST_Y(geom) AS lat,
                          bearing, delivery_mode, stream_type, upstream_stream_url, upstream_snapshot_url,
                          referer_header, poll_ttl_sec, enabled, featured FROM cctv_cameras ORDER BY camera_id"""
            ).fetchall()
        except psycopg.errors.UndefinedColumn:
            rows = conn.execute(
                """SELECT camera_id, provider_id, name, corridor, zone, ST_X(geom) AS lon, ST_Y(geom) AS lat,
                          bearing, delivery_mode, stream_type, upstream_stream_url, upstream_snapshot_url,
                          referer_header, poll_ttl_sec, enabled FROM cctv_cameras ORDER BY camera_id"""
            ).fetchall()
        cameras = {row["camera_id"]: CctvCameraSpec.model_validate(row) for row in rows}
    if registry_file is not None:
        try:
            local = load_registry_file(registry_file)
            cameras = {cid: cam.model_copy(update={"featured": local.cameras[cid].featured}) if cid in local.cameras else cam for cid, cam in cameras.items()}
        except Exception as exc:
            log.warning("Featured flags unavailable from %s: %s", registry_file, exc)
    return CctvRegistry(providers=providers, cameras=cameras)


def is_camera_curated(cam: CctvCameraSpec, settings: Settings) -> bool:
    override = {item.strip() for item in settings.depok_featured_camera_ids.split(",") if item.strip()}
    if cam.provider_id == "atcs_depok" and override:
        return cam.camera_id in override
    if cam.provider_id == "atcs_depok" and not settings.cctv_curated_only:
        return True
    if cam.provider_id == "bsw_kotabogor":
        return cam.featured
    return cam.featured


def load_active_registry(settings: Settings) -> CctvRegistry:
    """Load CCTV registry from local file when SIM_USE_SNAPSHOTS=1, else PostGIS with file fallback."""
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        return load_registry_file(settings.cctv_registry_path)
    try:
        return load_registry_db(settings.database_url, settings.cctv_registry_path)
    except Exception as exc:
        log.warning("CCTV DB unavailable (%s); falling back to %s", exc, settings.cctv_registry_path)
        return load_registry_file(settings.cctv_registry_path)


def build_jabodetabek_seed() -> dict[str, Any]:
    """Return clearly-marked illustrative Jabodetabek CCTV sample registry."""
    providers = [
        {
            "provider_id": "kemenhub_rttmc",
            "name": "Kemenhub RTTMC",
            "source_type": "kemenhub",
            "cors_policy": "restricted",
            "referer_required": True,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi RTTMC & ketentuan aksesnya.",
        },
        {
            "provider_id": "dishub_dki",
            "name": "Dishub DKI Jakarta",
            "source_type": "atcs_dishub",
            "cors_policy": "open_direct_or_proxy",
            "referer_required": False,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi Dishub DKI / Jakarta Smart City.",
        },
        {
            "provider_id": "atcs_depok",
            "name": "ATCS Dishub Depok",
            "source_type": "atcs_dishub",
            "cors_policy": "restricted",
            "referer_required": True,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi ATCS Kota Depok.",
        },
        {
            "provider_id": "atcs_bekasi",
            "name": "ATCS Dishub Bekasi",
            "source_type": "atcs_dishub",
            "cors_policy": "restricted",
            "referer_required": False,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi ATCS Kota Bekasi.",
        },
        {
            "provider_id": "atcs_tangsel",
            "name": "ATCS Dishub Tangsel",
            "source_type": "atcs_dishub",
            "cors_policy": "open",
            "referer_required": False,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi ATCS Kota Tangerang Selatan.",
        },
        {
            "provider_id": "jasamarga_tol",
            "name": "Jasa Marga",
            "source_type": "toll_operator",
            "cors_policy": "restricted",
            "referer_required": True,
            "tos_note": "SAMPEL ILUSTRATIF — ganti dengan endpoint resmi operator jalan tol.",
        },
    ]

    cameras = [
        {
            "camera_id": "cam-dki-bundaran-hi",
            "provider_id": "dishub_dki",
            "name": "[SAMPEL] Bundaran HI",
            "corridor": "Sudirman–Thamrin",
            "zone": "Jakarta Pusat",
            "lon": 106.8230,
            "lat": -6.1950,
            "bearing": 180.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.dishub-dki.example/snap/bundaran-hi.jpg",
            "referer_header": None,
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-dki-dukuh-atas",
            "provider_id": "dishub_dki",
            "name": "[SAMPEL] Dukuh Atas",
            "corridor": "Sudirman–Thamrin",
            "zone": "Jakarta Pusat",
            "lon": 106.8226,
            "lat": -6.2038,
            "bearing": 10.0,
            "delivery_mode": "direct",
            "stream_type": "hls",
            "upstream_stream_url": "https://cctv-sample.dishub-dki.example/hls/dukuh-atas/index.m3u8",
            "upstream_snapshot_url": "https://cctv-sample.dishub-dki.example/snap/dukuh-atas.jpg",
            "referer_header": None,
            "poll_ttl_sec": 10,
            "enabled": True,
        },
        {
            "camera_id": "cam-dki-semanggi",
            "provider_id": "dishub_dki",
            "name": "[SAMPEL] Simpang Semanggi",
            "corridor": "Gatot Subroto",
            "zone": "Jakarta Selatan",
            "lon": 106.8141,
            "lat": -6.2202,
            "bearing": 90.0,
            "delivery_mode": "proxy_hls",
            "stream_type": "hls",
            "upstream_stream_url": "https://cctv-sample.dishub-dki.example/hls/semanggi/index.m3u8",
            "upstream_snapshot_url": "https://cctv-sample.dishub-dki.example/snap/semanggi.jpg",
            "referer_header": "https://cctv-sample.dishub-dki.example/",
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-dki-kuningan",
            "provider_id": "dishub_dki",
            "name": "[SAMPEL] Flyover Kuningan",
            "corridor": "Gatot Subroto",
            "zone": "Jakarta Selatan",
            "lon": 106.8266,
            "lat": -6.2356,
            "bearing": 270.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.dishub-dki.example/snap/kuningan.jpg",
            "referer_header": None,
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-kmh-cawang-uki",
            "provider_id": "kemenhub_rttmc",
            "name": "[SAMPEL] Simpang Cawang UKI",
            "corridor": "Cawang",
            "zone": "Jakarta Timur",
            "lon": 106.8712,
            "lat": -6.2489,
            "bearing": 45.0,
            "delivery_mode": "proxy_hls",
            "stream_type": "hls",
            "upstream_stream_url": "https://cctv-sample.dephub.example/rttmc/cawang-uki/index.m3u8",
            "upstream_snapshot_url": "https://cctv-sample.dephub.example/rttmc/cawang-uki/thumb.jpg",
            "referer_header": "https://cctv-sample.dephub.example/",
            "poll_ttl_sec": 10,
            "enabled": True,
        },
        {
            "camera_id": "cam-dki-grogol",
            "provider_id": "dishub_dki",
            "name": "[SAMPEL] Simpang Grogol",
            "corridor": "Grogol",
            "zone": "Jakarta Barat",
            "lon": 106.7905,
            "lat": -6.1670,
            "bearing": 135.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.dishub-dki.example/snap/grogol.jpg",
            "referer_header": None,
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-dpk-margonda-juanda",
            "provider_id": "atcs_depok",
            "name": "[SAMPEL] Margonda – Juanda",
            "corridor": "Margonda Depok",
            "zone": "Depok",
            "lon": 106.8322,
            "lat": -6.3738,
            "bearing": 350.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.depok.example/atcs/margonda-juanda.jpg",
            "referer_header": "https://cctv-sample.depok.example/",
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-dpk-margonda-ui",
            "provider_id": "atcs_depok",
            "name": "[SAMPEL] Gerbang UI Depok",
            "corridor": "Margonda Depok",
            "zone": "Depok",
            "lon": 106.8295,
            "lat": -6.3626,
            "bearing": 180.0,
            "delivery_mode": "proxy_hls",
            "stream_type": "hls",
            "upstream_stream_url": "https://cctv-sample.depok.example/hls/gerbang-ui/index.m3u8",
            "upstream_snapshot_url": "https://cctv-sample.depok.example/atcs/gerbang-ui.jpg",
            "referer_header": "https://cctv-sample.depok.example/",
            "poll_ttl_sec": 10,
            "enabled": True,
        },
        {
            "camera_id": "cam-bks-barat",
            "provider_id": "atcs_bekasi",
            "name": "[SAMPEL] Simpang Bekasi Barat",
            "corridor": "Bekasi Barat",
            "zone": "Bekasi",
            "lon": 106.9923,
            "lat": -6.2478,
            "bearing": 265.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.bekasi.example/atcs/bekasi-barat.jpg",
            "referer_header": None,
            "poll_ttl_sec": 8,
            "enabled": True,
        },
        {
            "camera_id": "cam-tgs-serpong-bsd",
            "provider_id": "atcs_tangsel",
            "name": "[SAMPEL] Bundaran Serpong BSD",
            "corridor": "Serpong/BSD",
            "zone": "Tangerang Selatan",
            "lon": 106.6634,
            "lat": -6.3016,
            "bearing": 60.0,
            "delivery_mode": "direct",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.tangsel.example/atcs/serpong-bsd.jpg",
            "referer_header": None,
            "poll_ttl_sec": 10,
            "enabled": True,
        },
        {
            "camera_id": "cam-jm-dalkot-slipi",
            "provider_id": "jasamarga_tol",
            "name": "[SAMPEL] Tol Dalkot KM 11 Slipi",
            "corridor": "Tol Dalam Kota",
            "zone": "Jakarta Barat",
            "lon": 106.7980,
            "lat": -6.2015,
            "bearing": 110.0,
            "delivery_mode": "proxy_snapshot",
            "stream_type": "snapshot",
            "upstream_stream_url": None,
            "upstream_snapshot_url": "https://cctv-sample.jasamarga.example/tol/dalkot-km11.jpg",
            "referer_header": "https://cctv-sample.jasamarga.example/",
            "poll_ttl_sec": 8,
            "enabled": True,
        },
    ]

    return {
        "_illustrative_sample": True,
        "_notice": (
            "DATA SAMPEL ILUSTRATIF — Bukan endpoint CCTV resmi. "
            "Ganti upstream_stream_url/upstream_snapshot_url dengan URL resmi "
            "dari penyedia publik (Kemenhub, ATCS/Dishub, operator tol) sebelum produksi."
        ),
        "providers": providers,
        "cameras": cameras,
    }
