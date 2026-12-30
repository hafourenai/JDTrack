"""On-demand BMKG Open Data. See docs/bmkg-open-data.md for verified paths and coverage."""
import json
import logging
import os
import re
from datetime import datetime, timezone
from time import monotonic
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from backend.api import osint

WIB = ZoneInfo("Asia/Jakarta")
HOST = "www.bmkg.go.id"
ROOT = "https://" + HOST
QUAKE = "/publik/gempa"
WEATHER = "/publik/cuaca/{adm4}"
RSS = "/alerts/nowcast/id"
PATHS = {"earthquakes": QUAKE, "weather": WEATHER, "warnings": RSS}
AREAS = frozenset("31.71.03.1001 31.72.02.1001 31.73.01.1006 31.74.08.1001 31.75.02.1005 32.76.01.1008 32.71.02.1002 32.75.01.1002 36.71.01.1007".split())
# Inclusive display envelope, not an administrative boundary: includes offshore Kepulauan Seribu,
# Jakarta, Kota/Kab. Bogor, Depok, Tangerang/Tangsel and Bekasi. West=106.30 deliberately
# retains Banten poly[7] (106.241..106.526); polygons entirely west/south are excluded individually.
JABODETABEK_BBOX = (106.30, -6.95, 107.30, -5.15)
log = logging.getLogger(__name__)


class BudgetExhausted(TimeoutError):
    pass


REGION = re.compile(r"\b(?:jabodetabek|jakarta|bogor|depok|tangerang|bekasi|tangsel|kepulauan seribu)\b", re.I)
PROVINCES = re.compile(r"\b(?:jawa barat|banten|dki jakarta)\b", re.I)


def now():
    return datetime.now(WIB)


def stamp(value, *, utc=False):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        if not utc:
            raise ValueError("Missing offset")
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).isoformat()


def shakemap(value):
    # Official JSON normally returns a filename, not a complete URL.
    if isinstance(value, str):
        name = value.removeprefix("https://cdn.bmkg.go.id/")
        if re.fullmatch(r"[0-9]{14}\.mmi\.jpg", name):
            return "https://cdn.bmkg.go.id/" + name
    return None


def quakes(get, codes):
    unique = {}
    for path in (QUAKE, QUAKE + "/dirasakan"):
        records = json.loads(get(path))["Infogempa"]["gempa"]
        for row in records if isinstance(records, list) else [records]:
            lat, lon = row["Coordinates"].split(",")
            when = stamp(row["DateTime"])
            depth = str(row.get("Kedalaman") or "").lower().removesuffix("km").strip()
            feature = osint.point(lon, lat, time=when, mag=osint.number(row.get("Magnitude")),
                                  depth=osint.number(depth), place=row.get("Wilayah"),
                                  felt=row.get("Dirasakan"), shakemap=shakemap(row.get("Shakemap")))
            key = (when, *feature["geometry"]["coordinates"])
            old = unique.setdefault(key, feature)["properties"]
            if not old["felt"]:
                old["felt"] = row.get("Dirasakan")
    return list(unique.values())


def weather(get, codes):
    items = []
    for code in codes:
        area = json.loads(get(WEATHER.format(adm4=code)))["data"][0]
        loc = area["lokasi"]
        if loc["adm4"] != code:
            raise ValueError("Mismatched forecast area")
        slots = []
        for group in area["cuaca"]:
            for row in group:
                valid = stamp(row.get("datetime") or row["utc_datetime"], utc=True)
                slots.append(dict(valid=valid, issued=stamp(row["analysis_date"], utc=True)
                                  if row.get("analysis_date") else None,
                                  temperature=osint.number(row.get("t")), humidity=osint.number(row.get("hu")),
                                  wind=osint.number(row.get("ws")), direction=row.get("wd"),
                                  condition=row.get("weather_desc")))
        if not slots:
            raise ValueError("Missing forecast")
        items.append(dict(code=code, village=loc.get("desa"), city=loc.get("kotkab"),
                          lon=loc.get("lon"), lat=loc.get("lat"), slots=sorted(slots, key=lambda s: s["valid"])))
    return items


def xml(body):
    # Accept only UTF-8 and reject declarations before Expat sees any input.
    text = body.decode("utf-8-sig")
    if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("Unsafe XML")
    root = ElementTree.fromstring(text)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    return root


def polygon(text):
    ring = []
    for pair in text.split():
        lat, lon = pair.split(",")
        ring.append(osint.point(lon, lat)["geometry"]["coordinates"])
    if len(ring) < 4 or len(ring) > 10000 or ring[0] != ring[-1]:
        raise ValueError("Invalid CAP ring")
    return {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def intersects(feature):
    ring = feature["geometry"]["coordinates"][0]
    west, south, east, north = JABODETABEK_BBOX
    return (max(p[0] for p in ring) >= west and min(p[0] for p in ring) <= east
            and max(p[1] for p in ring) >= south and min(p[1] for p in ring) <= north)


def warnings(get, codes):
    feed = xml(get(RSS))
    if feed.tag != "rss" or feed.find("channel") is None:
        raise ValueError("Expected RSS")
    links = {}
    result = dict(items=[], partial=False, outside_region_count=0, text_only_count=0,
                  failed_count=0, skipped_count=0, invalid_info_count=0, invalid_polygon_count=0)
    for item in feed.findall("channel/item"):
        title = item.findtext("title") or ""
        summary = item.findtext("description") or ""
        url = (item.findtext("link") or "").strip()
        if not re.fullmatch(re.escape(ROOT + RSS) + r"/[A-Za-z0-9_-]{1,80}_alert\.xml", url):
            result["partial"] = True
            result["failed_count"] += 1
            continue
        rank = 0 if REGION.search(title + " " + summary) else 1 if PROVINCES.search(title) else 2
        path = url[len(ROOT):]
        links[path] = min(rank, links.get(path, 2))
    seen_items = set()
    for index, path in enumerate(sorted(links, key=links.get)):
        try:
            alert = xml(get(path))
            if alert.tag != "alert" or alert.find("info") is None:
                raise ValueError("Expected CAP")
            if alert.findtext("status") != "Actual" or alert.findtext("msgType") not in ("Alert", "Update"):
                continue
            for info in alert.findall("info"):
                try:
                    if info.findtext("language", "id").split("-")[0] != "id":
                        continue
                    areas = [node.text for node in info.findall("area/areaDesc") if node.text]
                    headline = info.findtext("headline") or info.findtext("event") or ""
                    description = info.findtext("description") or ""
                    shapes, seen_shapes = [], set()
                    raw_shapes = info.findall("area/polygon")
                    outside = 0
                    for p in raw_shapes:
                        try:
                            shape = polygon(p.text or "")
                            if not intersects(shape):
                                outside += 1
                                continue
                            key = json.dumps(shape["geometry"], sort_keys=True)
                            if key not in seen_shapes:
                                shapes.append(shape)
                                seen_shapes.add(key)
                        except (ValueError, TypeError, OverflowError):
                            result["partial"] = True
                            result["invalid_polygon_count"] += 1
                    # Broad province labels never bypass the final per-polygon check.
                    if raw_shapes and not shapes:
                        result["outside_region_count"] += outside
                        continue
                    if not raw_shapes and not REGION.search(" ".join([headline, description, *areas])):
                        result["outside_region_count"] += 1
                        continue
                    row = dict(headline=headline, description=description, areas=areas,
                               severity=info.findtext("severity"), issued=stamp(alert.findtext("sent")),
                               effective=stamp(info.findtext("effective")), expires=stamp(info.findtext("expires")),
                               id=alert.findtext("identifier"), event=info.findtext("event"), polygons=shapes)
                    key = json.dumps(row, sort_keys=True)
                    if key not in seen_items:
                        result["items"].append(row)
                        result["outside_region_count"] += outside
                        result["text_only_count"] += not shapes
                        seen_items.add(key)
                except (ValueError, TypeError, AttributeError, OverflowError):
                    result["partial"] = True
                    result["invalid_info_count"] += 1
        except BudgetExhausted:
            result["partial"] = True
            result["skipped_count"] = len(links) - index
            break
        except Exception:
            result["partial"] = True
            result["failed_count"] += 1
    if result["failed_count"] or result["invalid_info_count"] or result["invalid_polygon_count"]:
        # One bounded summary per refresh; never log URLs, XML, descriptions or exception text.
        log.warning("BMKG CAP skips: details=%d info=%d polygons=%d", result["failed_count"],
                    result["invalid_info_count"], result["invalid_polygon_count"])
    if (not result["items"] and not result["outside_region_count"]
            and (result["invalid_info_count"] or result["invalid_polygon_count"])):
        raise ValueError("No usable CAP fields")
    if links and result["failed_count"] == len(links):
        raise ValueError("No readable CAP details")
    if not links and result["failed_count"]:
        raise ValueError("No trusted CAP links")
    if result["skipped_count"] == len(links) and links:
        raise ValueError("No CAP details within budget")
    return result


def handler(kind, normalize, ttl):
    prefix = "OSINT_BMKG_" + kind.upper()

    def refresh(codes):
        deadline = monotonic() + 18
        remaining = osint.MAX_BYTES

        def get(path):
            nonlocal remaining
            seconds = deadline - monotonic()
            if seconds <= 0 or remaining <= 0:
                raise BudgetExhausted()
            try:
                data = osint.download(HOST, path, max_bytes=remaining, timeout=min(5, seconds))
            except osint.DownloadLimitError:
                remaining = 0
                raise BudgetExhausted() from None
            except Exception as exc:
                remaining -= getattr(exc, "bytes_read", 0)
                raise
            remaining -= len(data)
            if remaining < 0 or monotonic() > deadline:
                raise BudgetExhausted()
            return data

        try:
            rows = normalize(get, codes)
            return rows, now().isoformat()
        except Exception:
            return None, None

    read = osint.resilient_reader(refresh, ttl)

    async def snapshot():
        def response(status, message, fetched=None, items=None, features=None, stale=False, partial=False, **metadata):
            return dict(source="BMKG", attribution="Sumber: BMKG", status=status, message=message,
                        fetched_at=fetched, count=len((features if kind == "earthquakes" else items) or []),
                        items=items or [], features=features or [], stale=stale, partial=partial, **metadata)

        if os.getenv(prefix + "_ENABLED") != "1":
            return response("disabled", "Feed dinonaktifkan")
        codes = ()
        if kind == "weather":
            codes = tuple(s.strip() for s in os.getenv(prefix + "_AREAS", "").split(","))
            if len(codes) > 9 or len(set(codes)) != len(codes) or not AREAS.issuperset(codes):
                return response("unconfigured", "Belum dikonfigurasi")
        if os.getenv(prefix + "_URL") != ROOT + PATHS[kind]:
            return response("unconfigured", "Belum dikonfigurasi")

        rows, fetched, stale = await read(codes)
        if rows is None:
            return response("unavailable", "Tidak tersedia")
        instant = now().isoformat()
        if kind == "earthquakes":
            return response("ok", "Refresh gagal; snapshot terakhir" if stale else "" if rows else "Tidak ada data gempa",
                            fetched, features=rows, stale=stale)
        if kind == "weather":
            items, features = [], []
            for area in rows:
                slot = next((s for s in area["slots"] if s["valid"] >= instant), None)
                if slot:
                    items.append({**{k: area[k] for k in ("code", "village", "city")}, **slot})
                    try:
                        features.append(osint.point(area["lon"], area["lat"], **items[-1]))
                    except (ValueError, TypeError, OverflowError):
                        # Missing or invalid optional geometry never suppresses the card.
                        continue
            return response("ok", "Refresh gagal; snapshot terakhir" if stale else "" if items else "Prakiraan tidak tersedia",
                            fetched, items, features, stale=stale)
        # Re-evaluate validity on every hit; never mutate the last-good snapshot.
        active = [a for a in rows["items"] if a["effective"] <= instant < a["expires"]]
        features = [{**p, "properties": {k: v for k, v in a.items() if k != "polygons"}}
                    for a in active for p in a["polygons"]]
        metadata = {k: v for k, v in rows.items() if k not in ("items", "partial", "text_only_count")}
        message = "" if active else "Detail CAP belum seluruhnya tersedia" if rows["partial"] else "Tidak ada peringatan aktif"
        result = response("ok", message, fetched, active, features, **metadata)
        result.update(stale=stale, partial=rows["partial"], text_only_count=sum(not a["polygons"] for a in active))
        if stale:
            result["message"] = "Refresh gagal; menampilkan snapshot terakhir yang masih berlaku"
        return result

    return snapshot


def create_bmkg_router():
    router = APIRouter(prefix="/api/osint/bmkg")
    router.get("/earthquakes")(handler("earthquakes", quakes, 300))
    router.get("/weather")(handler("weather", weather, 900))
    router.get("/warnings")(handler("warnings", warnings, 300))
    return router
