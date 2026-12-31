import pytest

from scripts.mrt_schedule_audit import Departure, departure_list, match_departures


def test_linkage_preserves_departures_and_detects_short_turn():
    chains = match_departures([
        ("A", [100, 700]),
        ("B", [30, 200]),
        ("C", [130, 400]),
    ])
    assert chains == [
        [Departure("A", 100), Departure("B", 200), Departure("C", 400)],
        [Departure("A", 700)],
        [Departure("B", 30), Departure("C", 130)],
    ]


def test_ambiguous_links_are_not_guessed():
    with pytest.raises(ValueError, match="Ambiguous"):
        match_departures([("A", [100]), ("B", [200, 250])])


@pytest.mark.parametrize("raw", ["25:00:00", "12:00:00;12:00:00", "12:00:00;11:00:00"])
def test_invalid_departure_list(raw):
    with pytest.raises(ValueError):
        departure_list(raw)


def test_missing_station_rejected():
    from scripts.mrt_schedule_audit import SOURCE, STATIONS, audit

    records = [{"code": code, "slug": slug} for code, slug in STATIONS.items()]
    with pytest.raises(ValueError, match="station coverage"):
        audit({"source": SOURCE, "stations": records[:-1]})


def test_capture_stops_on_rate_limit(monkeypatch, tmp_path):
    import httpx
    from scripts.mrt_schedule_audit import capture

    requests = []

    def rate_limited(url, **kwargs):
        requests.append(url)
        return httpx.Response(429, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", rate_limited)
    with pytest.raises(httpx.HTTPStatusError):
        capture(tmp_path)
    assert len(requests) == 1
    assert not list(tmp_path.iterdir())
