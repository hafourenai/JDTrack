"""Redis storage and an in-process implementation for offline tests."""
import json
import math
import threading
import time
from collections.abc import Callable
from functools import cached_property
from typing import Protocol

from backend.models import VehicleState

try:
    from redis.exceptions import RedisError
except ImportError:  # The in-memory store also works without the optional server driver.
    class RedisError(Exception):
        pass

GRID = 0.05


def grid_key(lon: float, lat: float) -> str:
    return f"{math.floor(round(lon / GRID, 9))}:{math.floor(round(lat / GRID, 9))}"


def viewport_grids(bbox: tuple[float, float, float, float]) -> list[str]:
    w, s, e, n = bbox
    x1, y1 = map(int, grid_key(w, s).split(":"))
    x2, y2 = map(int, grid_key(e, n).split(":"))
    return [f"{x}:{y}" for x in range(x1, x2 + 1) for y in range(y1, y2 + 1)]


class Store(Protocol):
    def flush(self, states: list[VehicleState]) -> int: ...
    def snapshot(self, bbox: tuple[float, float, float, float]) -> list[VehicleState]: ...
    def all_states(self) -> list[VehicleState]: ...
    def reserve_call(self, day: str, limit: int) -> bool: ...
    def set_traffic(self, values: dict[str, dict], ttl: int) -> None: ...
    def traffic(self) -> dict[str, dict]: ...
    def feed_connected(self) -> bool: ...


# Check overrides and replace state/index atomically, including removal from the old grid.
FLUSH_LUA = """
local now = tonumber(ARGV[1])
local count = 0
for i=2,#ARGV,3 do
  local id, grid, payload = ARGV[i], ARGV[i+1], ARGV[i+2]
  if redis.call('SISMEMBER','vehicles:live_trips',id) == 0 then
    local old = redis.call('HGET','vehicles:state',id)
    if old then
      local g = cjson.decode(old)['grid']
      if g ~= grid then redis.call('SREM','vehicles:grid:'..g,id) end
    end
    redis.call('HSET','vehicles:state',id,payload)
    redis.call('SADD','vehicles:grid:'..grid,id)
    redis.call('EXPIRE','vehicles:grid:'..grid,30)
    redis.call('ZADD','vehicles:expiry',now+30,id)
    count = count + 1
  end
end
redis.call('EXPIRE','vehicles:state',30)
redis.call('EXPIRE','vehicles:expiry',30)
redis.call('PUBLISH','vehicles:tick',ARGV[1])
return count
"""
PRUNE_LUA = """
local ids = redis.call('ZRANGEBYSCORE','vehicles:expiry','-inf',ARGV[1])
for _,id in ipairs(ids) do
  local old = redis.call('HGET','vehicles:state',id)
  if old then
    redis.call('SREM','vehicles:grid:'..cjson.decode(old)['grid'],id)
    redis.call('HDEL','vehicles:state',id)
  end
  redis.call('ZREM','vehicles:expiry',id)
end
return #ids
"""
QUOTA_LUA = """
local n = tonumber(redis.call('GET',KEYS[1]) or '0')
if n >= tonumber(ARGV[1]) then return 0 end
redis.call('INCR',KEYS[1])
redis.call('EXPIRE',KEYS[1],172800)
return 1
"""


class RedisStore:
    def __init__(self, url: str):
        self.url = url

    @cached_property
    def client(self):
        import redis
        return redis.Redis.from_url(self.url, decode_responses=True,
                                    socket_connect_timeout=2, socket_timeout=3)

    @cached_property
    def _flush(self):
        return self.client.register_script(FLUSH_LUA)

    @cached_property
    def _prune(self):
        return self.client.register_script(PRUNE_LUA)

    @cached_property
    def _quota(self):
        return self.client.register_script(QUOTA_LUA)

    def flush(self, states: list[VehicleState]) -> int:
        args: list[str | float] = [time.time()]
        for s in states:
            args.extend([s.vehicle_id, s.grid, s.model_dump_json()])
        return int(self._flush(args=args))

    def _clean(self) -> None:
        self._prune(args=[time.time()])

    def snapshot(self, bbox: tuple[float, float, float, float]) -> list[VehicleState]:
        self._clean()
        grids = viewport_grids(bbox)
        with self.client.pipeline() as pipe:
            for g in grids:
                pipe.smembers("vehicles:grid:" + g)
            sets = pipe.execute()
        ids = set().union(*sets) if sets else set()
        raw = self.client.hmget("vehicles:state", list(ids)) if ids else []
        return filter_states([VehicleState.model_validate_json(x) for x in raw if x], bbox)

    def all_states(self) -> list[VehicleState]:
        self._clean()
        return [VehicleState.model_validate_json(x) for x in self.client.hvals("vehicles:state")]

    def reserve_call(self, day: str, limit: int) -> bool:
        return bool(self._quota(keys=["traffic:api:calls:" + day], args=[limit]))

    def set_traffic(self, values: dict[str, dict], ttl: int) -> None:
        if values:
            with self.client.pipeline() as p:
                p.hset("traffic:corridors", mapping={k: json.dumps(v) for k, v in values.items()})
                p.expire("traffic:corridors", ttl)
                p.execute()

    def traffic(self) -> dict[str, dict]:
        return {k: json.loads(v) for k, v in self.client.hgetall("traffic:corridors").items()}

    def feed_connected(self) -> bool:
        return self.client.get("vehicles:live_feed_connected") == "1"


def filter_states(states: list[VehicleState], bbox: tuple[float, float, float, float]) -> list[VehicleState]:
    w, s, e, n = bbox
    return sorted((v for v in states if w <= v.lon <= e and s <= v.lat <= n),
                  key=lambda v: v.vehicle_id)


class MemoryStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.states: dict[str, VehicleState] = {}
        self.expiry: dict[str, float] = {}
        self.live_override_ids: set[str] = set()
        self.calls: dict[str, int] = {}
        self.values: dict[str, dict] = {}
        self.traffic_expiry = 0.0
        self.connected = False
        self.on_tick: Callable[[], None] | None = None

    def flush(self, states: list[VehicleState]) -> int:
        with self.lock:
            count = 0
            for s in states:
                if s.vehicle_id not in self.live_override_ids:
                    self.states[s.vehicle_id] = s
                    self.expiry[s.vehicle_id] = time.time() + 30
                    count += 1
            if self.on_tick:
                self.on_tick()
            return count

    def all_states(self) -> list[VehicleState]:
        with self.lock:
            for k in list(self.expiry):
                if self.expiry[k] <= time.time():
                    self.states.pop(k, None)
                    del self.expiry[k]
            return list(self.states.values())

    def snapshot(self, bbox: tuple[float, float, float, float]) -> list[VehicleState]:
        return filter_states(self.all_states(), bbox)

    def reserve_call(self, day: str, limit: int) -> bool:
        with self.lock:
            if self.calls.get(day, 0) >= limit:
                return False
            self.calls[day] = self.calls.get(day, 0) + 1
            return True

    def set_traffic(self, values: dict[str, dict], ttl: int) -> None:
        self.values = values.copy()
        self.traffic_expiry = time.time() + ttl

    def traffic(self) -> dict[str, dict]:
        return self.values.copy() if time.time() < self.traffic_expiry else {}

    def feed_connected(self) -> bool:
        return self.connected
