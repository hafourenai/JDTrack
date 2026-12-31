import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import comuline
from backend.api.comuline import MAX_RESPONSE_BYTES, create_comuline_router


def make_client(monkeypatch, handler):
    client_factory = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs["timeout"] == 8
        assert kwargs["follow_redirects"] is False
        return client_factory(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    app = FastAPI()
    app.include_router(create_comuline_router())
    return TestClient(app)


def payload(rows=()):
    return {"metadata": {"success": True}, "data": list(rows)}


def test_filter_timezone_rollover_and_arrives_at_is_not_returned(monkeypatch):
    requests = []
    row = dict(station_id="NMO", station_destination_id="JAKK", train_id="1501C",
               line="COMMUTER LINE BOGOR", departs_at="2025-03-29 22:15:00.836+00",
               arrives_at="2025-03-30T02:40:00Z")
    rows = [row, row, {**row, "line": "COMMUTER LINE CIKARANG"},
            {**row, "station_destination_id": "NMO"}, {**row, "station_id": "MRI", "departs_at": "06:30"}]

    def upstream(request):
        requests.append(str(request.url))
        return httpx.Response(200, json=payload(rows))

    with make_client(monkeypatch, upstream) as client:
        for _ in range(2):
            result = client.get("/api/comuline/bogor/NMO")
            assert result.json()["days"] == {"2025-03-30": [
                {"time": "05:15:00", "train": "1501C", "destination": "JAKK"}]}
            assert result.json()["stale"] is False
            assert "arrives_at" not in result.text
        assert client.get("/api/comuline/bogor/MRI").status_code == 503
    assert requests == ["https://api.comuline.com/v1/schedule/NMO", "https://api.comuline.com/v1/schedule/MRI"]


def test_station_ids_normalize_and_invalid_ids_do_not_call_upstream(monkeypatch):
    requests = []

    def upstream(request):
        requests.append(str(request.url))
        return httpx.Response(200, json=payload())

    with make_client(monkeypatch, upstream) as client:
        assert client.get("/api/comuline/bogor/%20nmo%20").json()["station"] == "NMO"
        assert client.get("/api/comuline/bogor/boo").json()["station"] == "BOO"
        for station in ("XYZ", "../BOO"):
            assert client.get(f"/api/comuline/bogor/{station}").status_code == 404
    assert requests == ["https://api.comuline.com/v1/schedule/NMO", "https://api.comuline.com/v1/schedule/BOO"]


class OversizedStream(httpx.AsyncByteStream):
    def __init__(self):
        self.read = False

    async def __aiter__(self):
        self.read = True
        yield b"x" * (MAX_RESPONSE_BYTES + 1)

    async def aclose(self):
        pass


@pytest.mark.parametrize("kind", ["content-length", "chunked"])
def test_oversized_response_is_aborted_and_generic(monkeypatch, kind):
    streams = []

    def upstream(request):
        stream = OversizedStream()
        streams.append(stream)
        headers = {"Content-Length": str(MAX_RESPONSE_BYTES + 1)} if kind == "content-length" else {}
        return httpx.Response(200, headers=headers, stream=stream)

    with make_client(monkeypatch, upstream) as client:
        result = client.get("/api/comuline/bogor/BOO")
    assert result.status_code == 503
    assert "Comuline" in result.json()["detail"]
    assert "x" not in result.text
    assert streams[0].read is (kind == "chunked")


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="upstream secret malformed body"),
    httpx.Response(200, json=["wrong root type"]),
    httpx.Response(200, json={"metadata": [], "data": []}),
    httpx.Response(200, json={"metadata": {"success": True}, "data": {"bad": "type"}}),
    httpx.Response(200, json={"metadata": {"success": True}, "data": ["wrong row type"]}),
    httpx.Response(500, text="upstream secret server error"),
    httpx.Response(302, headers={"Location": "https://example.invalid/redirect"}),
    httpx.Response(307, headers={"Location": "https://example.invalid/redirect"}),
])
def test_invalid_or_error_responses_are_generic_503(monkeypatch, response):
    calls = []

    def upstream(request):
        calls.append(str(request.url))
        return response

    with make_client(monkeypatch, upstream) as client:
        result = client.get("/api/comuline/bogor/BOO")
    assert result.status_code == 503
    assert "upstream secret" not in result.text
    assert calls == ["https://api.comuline.com/v1/schedule/BOO"]


def test_timeout_is_generic_503(monkeypatch):
    def upstream(request):
        raise httpx.TimeoutException("private upstream timeout details")

    with make_client(monkeypatch, upstream) as client:
        result = client.get("/api/comuline/bogor/BOO")
    assert result.status_code == 503
    assert "private upstream" not in result.text


def test_failure_backoff_suppresses_calls_and_retries_after_45_seconds(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(comuline, "monotonic", lambda: clock[0])
    calls = []

    def upstream(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            raise httpx.ConnectError("private detail")
        return httpx.Response(200, json=payload())

    with make_client(monkeypatch, upstream) as client:
        assert client.get("/api/comuline/bogor/BOO").status_code == 503
        assert client.get("/api/comuline/bogor/BOO").status_code == 503
        assert len(calls) == 1
        clock[0] = 45
        assert client.get("/api/comuline/bogor/BOO").json()["stale"] is False
    assert len(calls) == 2


def test_empty_success_cache_uses_300_second_ttl(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(comuline, "monotonic", lambda: clock[0])
    calls = []

    def upstream(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=payload())

    with make_client(monkeypatch, upstream) as client:
        assert client.get("/api/comuline/bogor/BOO").json()["days"] == {}
        clock[0] = 299
        assert client.get("/api/comuline/bogor/BOO").json()["stale"] is False
        assert len(calls) == 1
        clock[0] = 300
        client.get("/api/comuline/bogor/BOO")
    assert len(calls) == 2


def test_failed_refresh_returns_last_good_snapshot_with_original_fetch_time(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(comuline, "monotonic", lambda: clock[0])
    calls = []
    rows = [dict(station_id="BOO", station_destination_id="JAKK", train_id="1001",
                 line="COMMUTER LINE BOGOR", departs_at="2025-03-30T01:00:00+07:00")]

    def upstream(request):
        calls.append(request.url.path)
        if len(calls) > 1:
            raise httpx.ConnectError("private detail")
        return httpx.Response(200, json=payload(rows))

    with make_client(monkeypatch, upstream) as client:
        first = client.get("/api/comuline/bogor/BOO").json()
        clock[0] = 301
        stale = client.get("/api/comuline/bogor/BOO").json()
        assert stale["stale"] is True
        assert stale["days"] == first["days"]
        assert stale["fetched_at"] == first["fetched_at"]
        assert client.get("/api/comuline/bogor/BOO").json()["stale"] is True
        assert len(calls) == 2
        clock[0] = 346
        refreshed = client.get("/api/comuline/bogor/BOO").json()
        assert refreshed["stale"] is True
    assert len(calls) == 3
