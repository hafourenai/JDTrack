import httpx
import pytest
from backend.cctv_djka import allowed_hosts, validate_candidate
from scripts import probe_djka_trafiklive as cli

HOST = "restreamer2.kotabogor.go.id"
URL = "https://" + HOST + "/memfs/7e657898-5798-48c3-8f62-63f360243ad9.m3u8"


@pytest.mark.parametrize("host", ["*.go.id", "https://example.org", "example.org:443", "example.org/a",
                                  "example.org.", "127.0.0.1", "::1", " example.org", ""])
def test_bad_allowlist(host):
    with pytest.raises(ValueError):
        allowed_hosts([host])


@pytest.mark.parametrize("url", [URL.replace("https", "http"), URL.replace(HOST, "example.org"),
                                 URL.replace(HOST, "user@" + HOST), URL.replace(HOST, "127.0.0.1")])
def test_block(url):
    with pytest.raises(ValueError):
        validate_candidate(url, [HOST])


def test_manifest_and_sql():
    options = dict(hosts=[HOST], provider="bsw_kotabogor")
    review = cli.manifest([{"url": URL, "slug": "verified-camera"}], **options)
    row = review["_review"][0]
    assert row["camera_id"] == "cam-bsw_kotabogor-verified-camera"
    assert not row["enabled"] and row["needs_coordinates"] and not row["featured"]
    assert not review["cameras"]
    with pytest.raises(ValueError):
        cli.manifest([{"url": URL}], hosts=[HOST], provider="bad provider")


@pytest.mark.parametrize("code", [403,429,302])
def test_stop_or_redirect(monkeypatch, code):
    monkeypatch.setattr(cli.time, "sleep", lambda _:None)
    monkeypatch.setattr(cli, "validate_upstream_url", lambda *a,**k:None)
    data=cli.manifest([{"url": URL, "slug":"one"},{"url":URL,"slug":"two"}],
                      hosts=[HOST],provider="bsw_kotabogor")
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(code, headers={"Location":"https://example.org/private"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        cli.probe(data,client)
    assert len(calls)==(2 if code==302 else 1)
    assert all("private" not in str(item) for item in data["_review"])


def test_complete_disabled_idempotent_export():
    # Coordinate values are a test fixture, never seeded into a registry.
    data=cli.manifest([{"url":URL,"slug":"one","name":"fixture","lat":0,"lon":0}],
                      hosts=[HOST],provider="bsw_kotabogor")
    camera=data["cameras"][0]
    assert not camera["enabled"] and not camera["featured"]
    sql=cli.sql_export(data)
    assert sql==cli.sql_export(data)
    assert "bsw_kotabogor" in sql and "FALSE" in sql
    assert "ON CONFLICT (camera_id) DO NOTHING" in sql


def test_public_dns_still_required(monkeypatch):
    import socket
    monkeypatch.setattr(socket,"getaddrinfo",lambda *a,**k:[(0,0,0,"",("127.0.0.1",443))])
    data=cli.manifest([{"url":URL,"slug":"one"}],hosts=[HOST],provider="bsw_kotabogor")
    with httpx.Client(transport=httpx.MockTransport(lambda r:pytest.fail("unsafe fetch"))) as client:
        cli.probe(data,client)
    assert data["_review"][0]["status"]=="degraded"
