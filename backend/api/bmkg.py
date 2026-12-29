"""On-demand BMKG Open Data. See docs/bmkg-open-data.md for verified paths and coverage."""
import json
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
REGION = re.compile(r"\b(?:jabodetabek|jakarta|bogor|depok|tangerang|bekasi|tangsel)\b", re.I)
PROVINCES = re.compile(r"\b(?:jawa barat|banten)\b", re.I)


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


def warnings(get, codes):
    feed = xml(get(RSS))
    if feed.tag != "rss" or feed.find("channel") is None:
        raise ValueError("Expected RSS")
    links = {}
    for item in feed.findall("channel/item"):
        title = item.findtext("title") or ""
        summary = item.findtext("description") or ""
        if not (REGION.search(title + " " + summary) or PROVINCES.search(title)):
            continue
        url = (item.findtext("link") or "").strip()
        if not re.fullmatch(re.escape(ROOT + RSS) + r"/[A-Za-z0-9_-]{1,80}_alert\.xml", url):
            raise ValueError("Untrusted CAP link")
        links[url[len(ROOT):]] = None
    if len(links) > 8:
        raise ValueError("Too many CAP details")
    results = []
    for path in links:
        alert = xml(get(path))
        if alert.tag != "alert" or alert.find("info") is None:
            raise ValueError("Expected CAP")
        if alert.findtext("status") != "Actual" or alert.findtext("msgType") not in ("Alert", "Update"):
            continue
        for info in alert.findall("info"):
            if info.findtext("language", "id").split("-")[0] != "id":
                continue
            areas = [node.text for node in info.findall("area/areaDesc") if node.text]
            headline = info.findtext("headline") or info.findtext("event") or ""
            description = info.findtext("description") or ""
            if not REGION.search(" ".join([headline, description, *areas])):
                continue
            results.append(dict(headline=headline, description=description, areas=areas,
                                severity=info.findtext("severity"), issued=stamp(alert.findtext("sent")),
                                effective=stamp(info.findtext("effective")), expires=stamp(info.findtext("expires")),
                                polygons=[polygon(p.text) for p in info.findall("area/polygon")]))
    return results


def handler(kind, normalize, ttl):
    prefix = "OSINT_BMKG_" + kind.upper()

    def refresh(codes):
        deadline = monotonic() + 18
        remaining = osint.MAX_BYTES

        def get(path):
            nonlocal remaining
            seconds = deadline - monotonic()
            if seconds <= 0 or remaining <= 0:
                raise TimeoutError
            data = osint.download(HOST, path, max_bytes=remaining, timeout=min(5, seconds))
            remaining -= len(data)
            if remaining < 0 or monotonic() > deadline:
                raise TimeoutError
            return data

        try:
            rows = normalize(get, codes)
            return rows, now().isoformat()
        except Exception:
            return None, None

    read = osint.cached_reader(refresh, ttl)

    async def snapshot():
        def response(status, message, fetched=None, items=None, features=None):
            return dict(source="BMKG", attribution="Sumber: BMKG", status=status, message=message,
                        fetched_at=fetched, count=len((features if kind == "earthquakes" else items) or []),
                        items=items or [], features=features or [])

        if os.getenv(prefix + "_ENABLED") != "1":
            return response("disabled", "Feed dinonaktifkan")
        codes = ()
        if kind == "weather":
            codes = tuple(s.strip() for s in os.getenv(prefix + "_AREAS", "").split(","))
            if len(codes) > 9 or len(set(codes)) != len(codes) or not AREAS.issuperset(codes):
                return response("unconfigured", "Belum dikonfigurasi")
        if os.getenv(prefix + "_URL") != ROOT + PATHS[kind]:
            return response("unconfigured", "Belum dikonfigurasi")

        rows, fetched = await read(codes)
        if rows is None:
            return response("unavailable", "Tidak tersedia")
        instant = now().isoformat()
        if kind == "earthquakes":
            return response("ok", "" if rows else "Tidak ada data gempa", fetched, features=rows)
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
            return response("ok", "" if items else "Prakiraan tidak tersedia", fetched, items, features)
        # Re-evaluate validity even on cache hits, without modifying the cached CAP documents.
        active = [a for a in rows if a["effective"] <= instant < a["expires"]]
        items = [{k: v for k, v in a.items() if k != "polygons"} for a in active]
        features = [{**p, "properties": {"expires": a["expires"]}} for a in active for p in a["polygons"]]
        return response("ok", "" if active else "Tidak ada peringatan aktif", fetched, items, features)

    return snapshot


def create_bmkg_router():
    router = APIRouter(prefix="/api/osint/bmkg")
    router.get("/earthquakes")(handler("earthquakes", quakes, 300))
    router.get("/weather")(handler("weather", weather, 900))
    router.get("/warnings")(handler("warnings", warnings, 300))
    return router
