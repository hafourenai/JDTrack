"""Offline excerpts from BMKG public responses, never used as fallback data."""
import asyncio
import json
import socket
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI

from backend.api import bmkg, osint

BASE = "https://www.bmkg.go.id"
URLS = {"earthquakes": BASE + "/publik/gempa", "weather": BASE + "/publik/cuaca/{adm4}",
        "warnings": BASE + "/alerts/nowcast/id"}
CODE = "31.71.03.1001"
QUAKE = {"Coordinates": "-6.72,107.37", "DateTime": "2026-12-27T20:48:32+00:00",
         "Magnitude": "3.2", "Kedalaman": "5 km", "Dirasakan": "II - III Plered",
         "Shakemap": "20261228034832.mmi.jpg"}
CAP_URL = URLS["warnings"] + "/CJK20261228003_alert.xml"
RSS = f"<rss><channel><item><title>Hujan Lebat disertai Petir di Jakarta</title><link>{CAP_URL}</link></item></channel></rss>"
CAP = """<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><status>Actual</status>
<msgType>Alert</msgType><scope>Public</scope><sent>2026-12-28T14:05:00+07:00</sent>
<info><language>id</language><severity>Moderate</severity>
<effective>2026-12-28T14:15:00+07:00</effective><expires>2026-12-28T16:15:00+07:00</expires>
<headline>Hujan Lebat disertai Petir di Jakarta</headline><area><areaDesc>Jakarta</areaDesc>
<polygon>-6.515,106.786 -6.546,106.793 -6.547,106.799 -6.543,106.801 -6.560,106.809 -6.571,106.807 -6.580,106.799 -6.581,106.795 -6.573,106.788 -6.576,106.784 -6.570,106.780 -6.534,106.765 -6.517,106.767 -6.515,106.786</polygon>
</area></info></alert>"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for kind in URLS:
        for suffix in ("ENABLED", "URL", "AREAS"):
            monkeypatch.delenv(f"OSINT_BMKG_{kind.upper()}_{suffix}", raising=False)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("network disabled"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("127.0.0.1", 443))])
    monkeypatch.setattr(bmkg, "now", lambda: datetime.fromisoformat("2026-12-28T14:25:00+07:00"))


def enable(mp, kind, url=None):
    mp.setenv(f"OSINT_BMKG_{kind.upper()}_ENABLED", "1")
    mp.setenv(f"OSINT_BMKG_{kind.upper()}_URL", url or URLS[kind])


def client():
    app = FastAPI()
    app.include_router(bmkg.create_bmkg_router())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/osint/bmkg/")


def read(kind):
    async def fetch():
        async with client() as c:
            return (await c.get(kind)).json()
    return asyncio.run(fetch())


@pytest.mark.parametrize("kind", URLS)
def test_default(kind, monkeypatch):
    result = read(kind)
    assert result["status"] == "disabled" and result["attribution"] == "Sumber: BMKG"
    assert not result["count"] and result["features"] == [] and result["items"] == []
    monkeypatch.setenv(f"OSINT_BMKG_{kind.upper()}_ENABLED", "1")
    assert read(kind)["status"] == "unconfigured"


@pytest.mark.parametrize("host", ["http://www.bmkg.go.id", "https://www.bmkg.go.id.example",
                                  "https://127.0.0.1", "https://user@www.bmkg.go.id", "https://*.go.id"])
def test_reject_host(monkeypatch, host):
    enable(monkeypatch, "earthquakes", host + "/publik/gempa")
    assert read("earthquakes")["status"] == "unconfigured"


def test_dns(monkeypatch):
    enable(monkeypatch, "earthquakes")
    assert read("earthquakes")["status"] == "unavailable"


@pytest.mark.parametrize("code", [302, 403, 429, 500, "timeout", "oversize"])
def test_transport(monkeypatch, code):
    enable(monkeypatch, "earthquakes")
    calls = []

    class Response:
        status = 200 if isinstance(code, str) else code

        def getheader(self, key, default):
            return "https://example.org/private" if key == "Location" else default

        def read1(self, size):
            if code == "timeout":
                raise TimeoutError("private")
            return b"x" * size

    monkeypatch.setattr(osint.PublicConnection, "request", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(osint.PublicConnection, "getresponse", lambda self: Response())
    result = read("earthquakes")
    assert result["status"] == "unavailable" and "private" not in str(result) and len(calls) == 1


def test_latest_and_felt(monkeypatch):
    enable(monkeypatch, "earthquakes")
    def get(host, path, **kw):
        item = QUAKE if path.endswith("gempa") else [QUAKE]
        return json.dumps({"Infogempa": {"gempa": item}}).encode()
    monkeypatch.setattr(osint, "download", get)
    data = read("earthquakes")
    assert data["count"] == 1
    feature = data["features"][0]
    assert feature["geometry"]["coordinates"] == [107.37, -6.72]
    props = feature["properties"]
    assert props["depth"] == 5 and props["mag"] == 3.2 and props["felt"] == QUAKE["Dirasakan"]
    assert props["time"].endswith("03:48:32+07:00")
    assert props["shakemap"] == "https://cdn.bmkg.go.id/" + QUAKE["Shakemap"]
    for bad in ["https://example.org/a.jpg", "../x.jpg", "http://cdn.bmkg.go.id/x.jpg"]:
        assert bmkg.shakemap(bad) is None


def test_weather_cache(monkeypatch):
    enable(monkeypatch, "weather")
    monkeypatch.setenv("OSINT_BMKG_WEATHER_AREAS", CODE)
    calls = []
    clock = [0.]
    monkeypatch.setattr(osint, "monotonic", lambda: clock[0])

    def fetch(host, path, **kw):
        calls.append(path)
        return json.dumps({"data": [{"lokasi": {"adm4": CODE, "desa": "Kemayoran"},
                                     "cuaca": [[{"utc_datetime": "2026-12-28 08:00:00", "t": 30,
                                                 "analysis_date": "2026-12-28T00:00:00"}]]}]}).encode()
    monkeypatch.setattr(osint, "download", fetch)

    async def check():
        async with client() as c:
            batch = await asyncio.gather(*(c.get("weather") for _ in range(10)))
            assert calls == ["/publik/cuaca/" + CODE]
            row = batch[0].json()["items"][0]
            assert row["valid"].endswith("15:00:00+07:00") and row["humidity"] is None
            assert row["issued"].endswith("07:00:00+07:00") and row["temperature"] == 30
            clock[0] += 901
            await c.get("weather")
            assert len(calls) == 2
    asyncio.run(check())


@pytest.mark.parametrize("codes", ["", "invalid", ",".join([CODE] * 10)])
def test_bounded_areas(monkeypatch, codes):
    enable(monkeypatch, "weather")
    monkeypatch.setenv("OSINT_BMKG_WEATHER_AREAS", codes)
    assert read("weather")["status"] == "unconfigured"


@pytest.mark.parametrize("bad", ["<!DOCTYPE rss [<!ENTITY evil SYSTEM 'file:///a'>]>",
                                  "<!DOCTYPE rss [<!ENTITY a '123'><!ENTITY b '&a;&a;'>]>"])
def test_xml_rejection(monkeypatch, bad):
    enable(monkeypatch, "warnings")
    monkeypatch.setattr(osint, "download", lambda *a, **kw: (bad + RSS).encode())
    assert read("warnings")["status"] == "unavailable"


def test_active_expires_inside_cache(monkeypatch):
    enable(monkeypatch, "warnings")
    calls = []
    def get(host, path, **kw):
        calls.append(path)
        return (CAP if path.endswith(".xml") else RSS).encode()
    monkeypatch.setattr(osint, "download", get)

    async def check():
        async with client() as c:
            data = (await c.get("warnings")).json()
            assert data["count"] == 1 and data["items"][0]["severity"] == "Moderate"
            assert data["features"][0]["geometry"]["coordinates"][0][0] == [106.786, -6.515]
            monkeypatch.setattr(bmkg, "now", lambda: datetime.fromisoformat("2026-12-28T16:15:00+07:00"))
            expired = (await c.get("warnings")).json()
            assert not expired["items"] and not expired["features"] and len(calls) == 2
    asyncio.run(check())


def test_empty_vs_untrusted_link(monkeypatch):
    enable(monkeypatch, "warnings")
    monkeypatch.setattr(osint, "download", lambda *a, **kw: b"<rss><channel/></rss>")
    assert read("warnings")["message"] == "Tidak ada peringatan aktif"
    monkeypatch.setattr(osint, "download", lambda *a, **kw: RSS.replace(BASE, "https://example.org").encode())
    assert read("warnings")["status"] == "unavailable"


def test_multi_area_sequential_and_total_deadline(monkeypatch):
    enable(monkeypatch, "weather")
    monkeypatch.setenv("OSINT_BMKG_WEATHER_AREAS", CODE + ",32.76.01.1008")
    clock = [0]
    monkeypatch.setattr(bmkg, "monotonic", lambda: clock[0])
    calls = []

    def get(host, path, **kwargs):
        code = path.split("/")[-1]
        calls.append((code, kwargs["max_bytes"]))
        if code != CODE:
            clock[0] += 19
        return json.dumps({"data": [{"lokasi": {"adm4": code},
                                    "cuaca": [[{"datetime": "2026-12-28T08:00:00Z"}]]}]}).encode()

    monkeypatch.setattr(osint, "download", get)
    assert read("weather")["status"] == "unavailable"
    assert [c[0] for c in calls] == [CODE, "32.76.01.1008"]
    assert calls[1][1] < calls[0][1]


def test_no_invented_polygon_or_unrelated_alert(monkeypatch):
    enable(monkeypatch, "warnings")
    text = CAP.split("<polygon>")[0] + "</area></info></alert>"
    monkeypatch.setattr(osint, "download", lambda h, p, **kw: (RSS if p == bmkg.RSS else text).encode())
    result = read("warnings")
    assert len(result["items"]) == 1 and not result["features"]
    text = text.replace("Jakarta", "Jawa Barat")
    assert read("warnings")["count"] == 0


@pytest.mark.parametrize("coords", [
    {"lon": 106.8064944459, "lat": -6.4043463942}, {}, {"lat": 0},
    {"lat": 91, "lon": 0}, {"lat": 0, "lon": -181}, {"lat": "nan", "lon": 0},
    {"lat": False, "lon": 0}, {"lat": 0, "lon": "inf"},
])
def test_weather_point(monkeypatch, coords):
    enable(monkeypatch, "weather")
    code = "32.76.01.1008"
    monkeypatch.setenv("OSINT_BMKG_WEATHER_AREAS", code)
    area = {"lokasi": {"adm4": code, **coords}, "cuaca": [[
        {"datetime": "2026-12-28T08:00:00Z", "ws": 6.3, "wd": "W", "weather_desc": "Hujan Ringan"}]]}
    monkeypatch.setattr(osint, "download", lambda *a, **kw: json.dumps({"data": [area]}).encode())
    result = read("weather")
    assert result["count"] == 1
    item, = result["items"]
    assert item["wind"] == 6.3 and item["direction"] == "W" and "lat" not in item
    if coords.get("lon") == 106.8064944459:
        assert result["features"] == [osint.point(coords["lon"], coords["lat"], **item)]
    else:
        assert result["features"] == []
