import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.comuline import create_comuline_router


def test_bogor_station_dates_and_cache(monkeypatch):
    requests = []
    row = dict(station_id="NMO", station_destination_id="JAKK", train_id="1501C",
               line="COMMUTER LINE BOGOR", departs_at="2025-03-29 22:15:00.836+00",
               arrives_at="2025-03-30T02:40:00Z")
    rows = [row, row, {**row, "line": "COMMUTER LINE CIKARANG"},
            {**row, "station_destination_id": "NMO"}, {**row, "station_id": "MRI"}]

    def upstream(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"metadata": {"success": True}, "data": rows})

    client_factory = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client_factory(
        transport=httpx.MockTransport(upstream), **kwargs))
    app = FastAPI()
    app.include_router(create_comuline_router())
    with TestClient(app) as client:
        assert client.get("/api/comuline/bogor/XXX").status_code == 404
        for _ in range(2):
            result = client.get("/api/comuline/bogor/NMO")
            assert result.json()["days"] == {"2025-03-30": [
                {"time": "05:15:00", "train": "1501C", "destination": "JAKK"}]}
        rows.append({**row, "station_id": "MRI", "departs_at": "06:30"})
        assert client.get("/api/comuline/bogor/MRI").status_code == 503
    assert requests == ["https://api.comuline.com/v1/schedule/NMO", "https://api.comuline.com/v1/schedule/MRI"]
