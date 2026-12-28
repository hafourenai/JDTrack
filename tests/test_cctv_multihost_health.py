import asyncio
import httpx
import pytest
from backend.cctv_registry import CctvCameraSpec
from backend.store import MemoryStore
from backend.workers import cctv_health as health


@pytest.mark.parametrize("code", [403,429])
def test_provider_suspension_and_html(monkeypatch,code):
    monkeypatch.setenv("CCTV_PROBE_ALLOWED_HOSTS","restreamer2.kotabogor.go.id")
    monkeypatch.setattr(health,"validate_upstream_url",lambda *a,**k:None)
    monkeypatch.setattr(health.asyncio,"sleep",_sleep)
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(code)
    original=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    cam=CctvCameraSpec(camera_id="test",provider_id="bsw_kotabogor",name="fixture",corridor="",zone="",
        lat=0,lon=0,featured=True,enabled=True,stream_type="hls",delivery_mode="proxy_hls",
        upstream_stream_url="https://restreamer2.kotabogor.go.id/memfs/fixture.m3u8")
    result=asyncio.run(health.check_once(MemoryStore(),[cam,cam.model_copy(update={"camera_id":"two"})]))
    assert len(calls)==1 and result["test"]["status"]=="degraded" and "two" not in result


async def _sleep(_):pass
