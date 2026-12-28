import asyncio
import json
import socket

import httpx
import pytest
from fastapi import FastAPI

from backend.api import osint

URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
# USGS event hv75090557. Only the fields read by the adapter are retained.
POINT = [-155.485504150391, 19.4115009307861, 8.5600004196167]
EVENT = {"type": "Feature", "geometry": {"type": "Point", "coordinates": POINT},
         "properties": {"type": "earthquake", "time": 1798440973040, "mag": 1.99,
                        "place": "23 km N of Pāhala, Hawaii"}}
BODY = json.dumps({"type": "FeatureCollection", "features": [EVENT]}).encode()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("EARTHQUAKES_ENABLED", "EARTHQUAKES_URL", "WILDFIRES_ENABLED", "WILDFIRES_URL", "FIRMS_MAP_KEY"):
        monkeypatch.delenv("OSINT_" + name, raising=False)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("network disabled"))


def client():
    app = FastAPI()
    app.include_router(osint.create_osint_router())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/osint/")


async def read(kind="earthquakes"):
    async with client() as c:
        return (await c.get(kind)).json()


@pytest.mark.parametrize("kind", ["earthquakes", "wildfires"])
def test_defaults(kind, monkeypatch):
    result = asyncio.run(read(kind))
    assert result["status"] == "disabled" and result["features"] == [] and result["count"] == 0
    assert result["fetched_at"] is None
    monkeypatch.setenv(f"OSINT_{kind.upper()}_ENABLED", "1")
    assert asyncio.run(read(kind))["status"] == "unconfigured"


def enable(monkeypatch, url=URL):
    monkeypatch.setenv("OSINT_EARTHQUAKES_ENABLED", "1")
    monkeypatch.setenv("OSINT_EARTHQUAKES_URL", url)


@pytest.mark.parametrize("bad", [URL.replace("https:", "http:"), URL.replace(".gov", ".gov.example"),
                                 URL.replace("earthquake.usgs.gov", "127.0.0.1"),
                                 URL.replace("earthquake.", "user@earthquake."), URL + "?secret",
                                 URL.replace(".gov", ".gov:8443")])
def test_invalid_config(monkeypatch, bad):
    enable(monkeypatch, bad)
    result = asyncio.run(read())
    assert result["status"] == "unconfigured" and "secret" not in str(result)


def test_mixed_private_dns(monkeypatch):
    enable(monkeypatch)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443))
                                                              for ip in ("8.8.8.8", "::1")])
    assert asyncio.run(read())["status"] == "unavailable"


def test_singleflight_expiry(monkeypatch):
    enable(monkeypatch)
    calls = []
    now = [0.]
    monkeypatch.setattr(osint, "monotonic", lambda: now[0])

    def fetch(*args):
        calls.append(args)
        return BODY

    monkeypatch.setattr(osint, "download", fetch)

    async def exercise():
        async with client() as c:
            responses = await asyncio.gather(*(c.get("earthquakes") for _ in range(10)))
            assert len(calls) == 1
            data = responses[0].json()
            assert data["count"] == 1 and data["source"] == "USGS" and data["fetched_at"]
            event = data["features"][0]
            assert event["geometry"]["coordinates"] == POINT[:2]
            assert event["properties"]["depth"] == POINT[2] and event["properties"]["mag"] == 1.99
            assert event["properties"]["time"] == EVENT["properties"]["time"]
            now[0] += 301
            await c.get("earthquakes")
            assert len(calls) == 2

    asyncio.run(exercise())


@pytest.mark.parametrize("code", [302, 403, 429, 503])
def test_no_redirects_or_error_leaks(monkeypatch, code):
    enable(monkeypatch)
    calls = []

    class Response:
        status = code
        headers = {"Location": "https://example.org/secret", "Content-Encoding": "identity"}

        def getheader(self, name, default=None):
            return self.headers.get(name, default)

    monkeypatch.setattr(osint.PublicConnection, "request", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(osint.PublicConnection, "getresponse", lambda self: Response())

    async def exercise():
        async with client() as c:
            for _ in range(2):
                result = (await c.get("earthquakes")).json()
                assert result["status"] == "unavailable" and result["features"] == []
                assert "secret" not in str(result)
        assert len(calls) == 1

    asyncio.run(exercise())


def test_firms_fields_and_empty():
    # Parser fixture only. Reuse the test point as a coordinate round-trip, no satellite assertion.
    header = b"longitude,latitude,acq_date,acq_time,bright_ti4,confidence,frp\n"
    assert osint.hotspots(header) == []
    row = f"{POINT[0]},{POINT[1]},,,,n,\n".encode()
    point = osint.hotspots(header + row)[0]
    assert point["geometry"]["coordinates"] == POINT[:2]
    assert point["properties"] == {"time": None, "confidence": "n", "brightness": None, "frp": None}


@pytest.mark.parametrize("body", [b"invalid", b'{"features":[]}', b'{"type":"FeatureCollection","features":[{}]}'])
def test_bad_upstream(monkeypatch, body):
    enable(monkeypatch)
    monkeypatch.setattr(osint, "download", lambda *args: body)
    assert asyncio.run(read())["status"] == "unavailable"


def test_firms_key_confined_to_request(monkeypatch):
    monkeypatch.setenv("OSINT_WILDFIRES_ENABLED", "1")
    monkeypatch.setenv("OSINT_WILDFIRES_URL", f"https://{osint.FIRMS}/api/area/csv/{{MAP_KEY}}/TEST/world/1")
    assert asyncio.run(read("wildfires"))["status"] == "unconfigured"
    monkeypatch.setenv("OSINT_FIRMS_MAP_KEY", "test-only")

    def fetch(host, path):
        assert host == osint.FIRMS and "/test-only/" in path
        return b"latitude,longitude,acq_date,acq_time,confidence"

    monkeypatch.setattr(osint, "download", fetch)
    result = asyncio.run(read("wildfires"))
    assert result["status"] == "ok" and not result["count"] and "test-only" not in str(result)


def test_oversize_rejected(monkeypatch):
    class Response:
        status = 200

        def getheader(self, name, default):
            return default

        def read1(self, size):
            return b"x" * size

    monkeypatch.setattr(osint.PublicConnection, "request", lambda *a, **kw: None)
    monkeypatch.setattr(osint.PublicConnection, "getresponse", lambda self: Response())
    with pytest.raises(ValueError):
        osint.download(osint.USGS, "/")
