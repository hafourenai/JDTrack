import asyncio
import json
import socket

import httpx
import pytest

from backend.cctv_registry import parse_registry_payload
from backend.store import MemoryStore
from backend.workers import cctv_health
from scripts import probe_djka_trafiklive as cli

SLUG = "manggarai-602"
URL = "https://trafik.live/api/djka/manggarai-602/stream.m3u8"
MIME = "application/vnd.apple.mpegurl"
MEDIA = "#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\npart.ts\n"
MASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nlow/index.m3u8\n"
# Fixture values only, never exported into the application registry.
ROW = {"slug": SLUG, "name": "O'Brien", "lat": -6.20, "lon": 106.81, "featured": True}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(None, None, None, None, ("8.8.8.8", 443))])
    connect = socket.socket.connect

    def local_only(sock, address):
        if address[0] not in ("127.0.0.1", "::1"):
            pytest.fail("network disabled")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)


def run(handler, rows=None, **options):
    manifest = cli.manifest(rows or [{"url": URL}])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        cli.probe(manifest, client, **options)
    return manifest["_review"]


def response(text=MEDIA, mime=MIME):
    return httpx.Response(200, text=text, headers={"Content-Type": mime})


@pytest.mark.parametrize("bad", [
    URL.replace("https:", "http:"), URL.replace("trafik.live", "trafik.live.example"),
    URL.replace("trafik.live", "evil@trafik.live"), URL.replace("trafik.live", "127.0.0.1"),
    URL.replace("trafik.live", "[::1]"), URL.replace("trafik.live", "trafik.live:444"),
    URL + "?token=test", URL + "#x", URL.replace(SLUG, "../x"), URL.replace(SLUG, "%2f"),
    URL.replace("trafik", "tra\nfik"), "file:///x", "//trafik.live/x",
])
def test_reject_noncanonical(bad):
    with pytest.raises(ValueError):
        cli.manifest([{"url": bad}])


def test_dry_and_missing_coordinates(tmp_path):
    output = tmp_path / "review.json"
    sql = tmp_path / "review.sql"
    assert cli.main(["--url", URL, "--output-json", str(output), "--output-sql", str(sql)]) == 0
    data = json.loads(output.read_text())
    assert data == cli.manifest([SLUG])
    item = data["_review"][0]
    assert item["camera_id"] == "cam-djka-manggarai-602"
    assert item["needs_coordinates"] and not item["enabled"] and item["status"] == "unchecked"
    assert not data["cameras"] and "INSERT" not in sql.read_text()
    assert not cli.manifest([{"slug": SLUG, "lat": 0}])["cameras"]


def test_csv_json_and_sql(tmp_path):
    csv_path = tmp_path / "input.csv"
    csv_path.write_text("slug,lat,lon,name,featured\nmanggarai-602,-6.20,106.81,O'Brien,true\n")
    path = tmp_path / "input.json"
    path.write_text(json.dumps([ROW]))
    data = cli.manifest(cli.read_rows(csv_path))
    assert data == cli.manifest(cli.read_rows(path))
    camera = next(iter(parse_registry_payload(data).cameras.values()))
    assert camera.featured and not camera.enabled and camera.upstream_stream_url == URL
    assert camera.delivery_mode == "proxy_hls" and camera.provider_id == "djka_trafiklive"
    assert not cli.manifest([{**ROW, "featured": "false"}])["cameras"][0]["featured"]
    sql = cli.sql_export(data)
    assert sql == cli.sql_export(data)
    assert "ON CONFLICT (camera_id) DO NOTHING" in sql and "O''Brien" in sql
    assert "ST_SetSRID(ST_MakePoint(106.81, -6.2), 4326)" in sql
    assert "featured" in sql and "status" not in sql


@pytest.mark.parametrize("row", [{"lat": "nan"}, {"lon": 181}, {"lat": True}, {"featured": "maybe"}])
def test_invalid_metadata(row):
    with pytest.raises(ValueError):
        cli.manifest([{**ROW, **row}])


@pytest.mark.parametrize("text,kind", [(MASTER, "master"), (MEDIA, "media")])
def test_playlist_only(text, kind):
    calls = []
    def handler(req):
        calls.append(req.method)
        assert str(req.url) == URL and "JDTrack" in req.headers["user-agent"]
        return response(text)
    report = run(handler)[0]
    assert report["kind"] == kind and report["proxy_compatible"]
    assert report["segments"] == int(kind == "media") and report["variants"] == int(kind == "master")
    assert report["status"] == "standby" and calls == ["GET"]


@pytest.mark.parametrize("body,mime", [("html", MIME), ("#EXTM3U\n", MIME), (MEDIA, "text/html"),
                                        (MEDIA + MASTER, MIME), ("#EXTM3U\n#EXTINF:4,\n", MIME),
                                        (MEDIA + "x" * 524288, MIME)])
def test_invalid_playlist(body, mime):
    assert run(lambda req: response(body, mime))[0]["status"] == "degraded"


@pytest.mark.parametrize("code", [403, 429])
def test_stop_batch(code):
    calls = []
    def handler(req):
        calls.append(req)
        return httpx.Response(code, text="private", headers={"Retry-After": "60"})
    reports = run(handler, [SLUG, "fixture-2"])
    assert len(calls) == 1 and reports[0]["http"] == code and reports[1]["status"] == "unchecked"
    assert "private" not in str(reports)


def test_dns_and_redirect(monkeypatch):
    def redirect(req):
        assert str(req.url) == URL
        return httpx.Response(302, headers={"Location": "https://example.org/x?token=private"})
    item = run(redirect)[0]
    assert item["http"] == 302 and "private" not in str(item) and item["status"] == "degraded"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("10.0.0.1", 443))])
    assert run(lambda req: pytest.fail("unsafe"))[0]["status"] == "degraded"


def test_head_confined_and_redacted():
    calls = []
    def handler(req):
        calls.append(req.method)
        return response(MEDIA.replace("part.ts", "part.ts?expires=private"))
    item = run(handler, head=True)[0]
    assert calls == ["GET", "HEAD"] and item["head_http"] == 200
    assert item["query_present"] and "private" not in str(item)
    for ref in ("https://example.org/a.ts?token=private", "../part.ts", "%2e%2e/part.ts"):
        def external(req):
            assert req.method == "GET"
            return response(MEDIA.replace("part.ts", ref))
        item = run(external, head=True)[0]
        assert not item["proxy_compatible"] and "private" not in str(item)


def test_robots_deny():
    def robots(req):
        assert req.url.path == "/robots.txt"
        return httpx.Response(200, text="User-agent: *\nDisallow: /api/")
    assert run(robots, robots=True)[0]["status"] == "unchecked"


def test_delay_and_blocked_head(monkeypatch):
    sleeps = []
    monkeypatch.setattr(cli.time, "sleep", sleeps.append)
    calls = []

    def handler(req):
        calls.append(req.method)
        return response() if req.method == "GET" else httpx.Response(429)

    items = run(handler, [SLUG, "fixture-2"], head=True, delay=3)
    assert sleeps == [3] and calls == ["GET", "HEAD"]
    assert items[0]["head_http"] == 429 and items[1]["status"] == "unchecked"


def test_secret_free_failure_and_external_key():
    def fail(req):
        raise httpx.ReadTimeout("private")

    assert "private" not in str(run(fail))
    body = MEDIA.replace("#EXTINF", '#EXT-X-KEY:METHOD=AES-128,URI="https://example.org/key?private"\n#EXTINF')
    item = run(lambda req: response(body))[0]
    assert item["external_hosts"] == ["example.org"]
    assert not item["proxy_compatible"] and "private" not in str(item)


@pytest.mark.parametrize("body", [MEDIA.replace(":5,", ":bad,"), MASTER.replace("BANDWIDTH=1000", "x")])
def test_invalid_tags(body):
    assert run(lambda req: response(body))[0]["status"] == "degraded"


def test_health_rejects_html_and_skips_mock(monkeypatch):
    cam = next(iter(parse_registry_payload(cli.manifest([ROW])).cameras.values())).model_copy(update={"enabled": True})
    replies = iter([response("html"), response()])
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
        transport=httpx.MockTransport(lambda req: next(replies)), **kw))
    store = MemoryStore()
    assert not asyncio.run(cctv_health.check_once(store, [cam], mock_mode=True))
    assert asyncio.run(cctv_health.check_once(store, [cam]))[cam.camera_id]["status"] == "degraded"
    assert asyncio.run(cctv_health.check_once(store, [cam]))[cam.camera_id]["status"] == "online"


@pytest.mark.parametrize("code", [403, 429])
def test_health_stops_provider_on_block(code, monkeypatch):
    cam = next(iter(parse_registry_payload(cli.manifest([ROW])).cameras.values())).model_copy(update={"enabled": True})
    other = cam.model_copy(update={"camera_id": "fixture-2"})
    original = httpx.AsyncClient
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(code)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    results = asyncio.run(cctv_health.check_once(MemoryStore(), [cam, other]))
    assert calls == ["GET"] and results[cam.camera_id]["status"] == "degraded"
    assert other.camera_id not in results


def test_health_blocks_bad_origin():
    cam = next(iter(parse_registry_payload(cli.manifest([ROW])).cameras.values()))
    with pytest.raises(ValueError):
        asyncio.run(cctv_health.default_http_probe(cam.model_copy(update={
            "upstream_stream_url": URL.replace("trafik.live", "example.org")
        })))
