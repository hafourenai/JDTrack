"""Redis storage and an in-process implementation for offline tests."""
import json
import math
import threading
import time
from collections.abc import Callable
from functools import cached_property
from typing import Protocol

from backend.models import SOURCE_RANK, SOURCE_TTL_SEC, VehicleState

try:
    from redis.exceptions import RedisError
except ImportError:  # The in-memory store also works without the optional server driver.
    class RedisError(Exception):
        pass

GRID = 0.05
STREAM_TTL_SEC = 20


def grid_key(lon: float, lat: float) -> str:
    return f"{math.floor(round(lon / GRID, 9))}:{math.floor(round(lat / GRID, 9))}"


def viewport_grids(bbox: tuple[float, float, float, float]) -> list[str]:
    w, s, e, n = bbox
    x1, y1 = map(int, grid_key(w, s).split(":"))
    x2, y2 = map(int, grid_key(e, n).split(":"))
    return [f"{x}:{y}" for x in range(x1, x2 + 1) for y in range(y1, y2 + 1)]


class Store(Protocol):
    def flush(self, states: list[VehicleState], ttl_sec: int | None = None) -> int: ...
    def get_states(self, vehicle_ids: list[str]) -> dict[str, VehicleState]: ...
    def snapshot(self, bbox: tuple[float, float, float, float]) -> list[VehicleState]: ...
    def all_states(self) -> list[VehicleState]: ...
    def reserve_call(self, day: str, limit: int) -> bool: ...
    def set_traffic(self, values: dict[str, dict], ttl: int) -> None: ...
    def traffic(self) -> dict[str, dict]: ...
    def set_feed_connected(self, connected: bool, ttl_sec: int = 90) -> None: ...
    def feed_connected(self) -> bool: ...
    def stream_active(self) -> bool: ...
    def set_cctv_health(self, camera_id: str, health: dict) -> None: ...
    def cctv_health(self) -> dict[str, dict]: ...
    def set_cctv_snapshot(self, camera_id: str, body: bytes, content_type: str, ttl_sec: int) -> None: ...
    def get_cctv_snapshot(self, camera_id: str) -> tuple[bytes, str] | None: ...
    def set_sim_time(self, iso_ts: str | None, ttl_sec: int = 30) -> None: ...
    def sim_time(self) -> str | None: ...
    def check_crowd_rate_limit(self, session_id: str, min_interval_sec: float = 4.0) -> bool: ...
    def upsert_crowd_ping(self, vehicle_id: str, session_id: str, ping: dict, ttl_sec: int = 45) -> list[dict]: ...
    def delete_crowd_ping(self, vehicle_id: str, session_id: str) -> list[dict]: ...


# Check priority locks + legacy overrides, and replace state/index atomically.
FLUSH_LUA = """
local now = tonumber(ARGV[1])
local count = 0
-- Bound unpack() arguments and preserve sequential semantics for repeated IDs.
local function apply_batch(first, ids)
  local overrides = redis.call('SMISMEMBER', 'vehicles:live_trips', unpack(ids))
  local locks = redis.call('HMGET', 'vehicles:lock', unpack(ids))
  local old = redis.call('HMGET', 'vehicles:state', unpack(ids))
  local states, new_locks, expiry, grids, removals = {}, {}, {}, {}, {}
  for j, id in ipairs(ids) do
    local i = first + (j-1)*5
    local grid, payload = ARGV[i+1], ARGV[i+2]
    local rank, ttl = tonumber(ARGV[i+3]), tonumber(ARGV[i+4])
    local blocked = rank < 4 and overrides[j] == 1
    if not blocked and locks[j] then
      local lock = cjson.decode(locks[j])
      blocked = tonumber(lock.expires_at) > now and rank < tonumber(lock.rank)
    end
    if not blocked then
      if old[j] then
        local previous = cjson.decode(old[j]).grid
        if previous ~= grid then
          removals[previous] = removals[previous] or {}
          table.insert(removals[previous], id)
        end
      end
      local expires = now + ttl
      table.insert(states, id)
      table.insert(states, payload)
      table.insert(new_locks, id)
      table.insert(new_locks, cjson.encode({rank=rank,expires_at=expires}))
      table.insert(expiry, expires)
      table.insert(expiry, id)
      grids[grid] = grids[grid] or {ids={}}
      table.insert(grids[grid].ids, id)
      grids[grid].ttl = math.max(90, ttl + 30)
      count = count + 1
    end
  end
  if #states == 0 then return end
  redis.call('HSET','vehicles:state',unpack(states))
  redis.call('HSET','vehicles:lock',unpack(new_locks))
  redis.call('ZADD','vehicles:expiry',unpack(expiry))
  for grid, members in pairs(removals) do
    redis.call('SREM','vehicles:grid:'..grid,unpack(members))
  end
  for grid, group in pairs(grids) do
    redis.call('SADD','vehicles:grid:'..grid,unpack(group.ids))
    redis.call('EXPIRE','vehicles:grid:'..grid,group.ttl)
  end
end
local first, ids, seen = 2, {}, {}
for i=2,#ARGV,5 do
  local id = ARGV[i]
  if #ids == 500 or seen[id] then
    apply_batch(first, ids)
    first, ids, seen = i, {}, {}
  end
  seen[id] = true
  table.insert(ids, id)
end
if #ids > 0 then apply_batch(first, ids) end
redis.call('EXPIRE','vehicles:state',300)
redis.call('EXPIRE','vehicles:expiry',300)
redis.call('EXPIRE','vehicles:lock',300)
if count > 0 then redis.call('SET','vehicles:stream_active','1','EX',20) end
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
  redis.call('HDEL','vehicles:lock',id)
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
    def raw_client(self):
        import redis
        return redis.Redis.from_url(self.url, decode_responses=False,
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

    def flush(self, states: list[VehicleState], ttl_sec: int | None = None) -> int:
        if not states:
            return 0
        args: list[str | float | int] = [time.time()]
        for s in states:
            rank = SOURCE_RANK[s.source]
            ttl = max(1, int(ttl_sec if ttl_sec is not None else SOURCE_TTL_SEC[s.source]))
            args.extend([s.vehicle_id, s.grid, s.model_dump_json(), rank, ttl])
        return int(self._flush(args=args))

    def _clean(self) -> None:
        self._prune(args=[time.time()])

    def get_states(self, vehicle_ids: list[str]) -> dict[str, VehicleState]:
        if not vehicle_ids:
            return {}
        self._clean()
        raw = self.client.hmget("vehicles:state", vehicle_ids)
        result: dict[str, VehicleState] = {}
        for vid, item in zip(vehicle_ids, raw):
            if item:
                result[vid] = VehicleState.model_validate_json(item)
        return result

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
        return bool(self._quota(keys=["traffic:quota:" + day], args=[limit]))

    def set_traffic(self, values: dict[str, dict], ttl: int) -> None:
        if values:
            with self.client.pipeline() as p:
                p.hset("traffic:corridors", mapping={k: json.dumps(v) for k, v in values.items()})
                p.expire("traffic:corridors", ttl)
                p.execute()

    def traffic(self) -> dict[str, dict]:
        return {k: json.loads(v) for k, v in self.client.hgetall("traffic:corridors").items()}

    def set_feed_connected(self, connected: bool, ttl_sec: int = 90) -> None:
        if connected:
            self.client.set("vehicles:live_feed_connected", "1", ex=max(1, int(ttl_sec)))
        else:
            self.client.delete("vehicles:live_feed_connected")

    def feed_connected(self) -> bool:
        return self.client.get("vehicles:live_feed_connected") == "1"

    def stream_active(self) -> bool:
        return bool(self.client.exists("vehicles:stream_active"))

    def set_cctv_health(self, camera_id: str, health: dict) -> None:
        self.client.hset("cctv:health", camera_id, json.dumps(health))

    def cctv_health(self) -> dict[str, dict]:
        return {k: json.loads(v) for k, v in self.client.hgetall("cctv:health").items()}

    def set_cctv_snapshot(self, camera_id: str, body: bytes, content_type: str, ttl_sec: int) -> None:
        payload = content_type.encode("utf-8") + b"\n" + body
        self.raw_client.set(f"cctv:snap:{camera_id}", payload, ex=max(1, int(ttl_sec)))

    def get_cctv_snapshot(self, camera_id: str) -> tuple[bytes, str] | None:
        raw = self.raw_client.get(f"cctv:snap:{camera_id}")
        if not raw or b"\n" not in raw:
            return None
        header, body = raw.split(b"\n", 1)
        return body, header.decode("utf-8")

    def set_sim_time(self, iso_ts: str | None, ttl_sec: int = 30) -> None:
        if iso_ts is None:
            self.client.delete("vehicles:sim_time")
        else:
            self.client.set("vehicles:sim_time", iso_ts, ex=max(1, int(ttl_sec)))

    def sim_time(self) -> str | None:
        return self.client.get("vehicles:sim_time")

    def check_crowd_rate_limit(self, session_id: str, min_interval_sec: float = 4.0) -> bool:
        ttl = max(1, int(math.ceil(min_interval_sec)))
        return bool(self.client.set(f"crowd:rl:{session_id}", "1", nx=True, ex=ttl))

    def _active_crowd_pings(self, vehicle_id: str) -> list[dict]:
        skey = f"crowd:sessions:{vehicle_id}"
        session_ids = list(self.client.smembers(skey))
        if not session_ids:
            return []
        keys = [f"crowd:ping:{vehicle_id}:{sid}" for sid in session_ids]
        raw = self.client.mget(keys)
        active: list[dict] = []
        stale: list[str] = []
        for sid, val in zip(session_ids, raw):
            if val:
                active.append(json.loads(val))
            else:
                stale.append(sid)
        if stale:
            self.client.srem(skey, *stale)
        return active

    def upsert_crowd_ping(self, vehicle_id: str, session_id: str, ping: dict, ttl_sec: int = 45) -> list[dict]:
        ttl = max(1, int(ttl_sec))
        skey = f"crowd:sessions:{vehicle_id}"
        pkey = f"crowd:ping:{vehicle_id}:{session_id}"
        with self.client.pipeline() as pipe:
            pipe.set(pkey, json.dumps(ping), ex=ttl)
            pipe.sadd(skey, session_id)
            pipe.expire(skey, max(90, ttl + 30))
            pipe.execute()
        return self._active_crowd_pings(vehicle_id)

    def delete_crowd_ping(self, vehicle_id: str, session_id: str) -> list[dict]:
        skey = f"crowd:sessions:{vehicle_id}"
        pkey = f"crowd:ping:{vehicle_id}:{session_id}"
        with self.client.pipeline() as pipe:
            pipe.delete(pkey)
            pipe.srem(skey, session_id)
            pipe.execute()
        return self._active_crowd_pings(vehicle_id)


def filter_states(states: list[VehicleState], bbox: tuple[float, float, float, float]) -> list[VehicleState]:
    w, s, e, n = bbox
    return sorted((v for v in states if w <= v.lon <= e and s <= v.lat <= n),
                  key=lambda v: v.vehicle_id)


class MemoryStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.states: dict[str, VehicleState] = {}
        self.expiry: dict[str, float] = {}
        self.locks: dict[str, tuple[int, float]] = {}
        self.live_override_ids: set[str] = set()
        self.calls: dict[str, int] = {}
        self.values: dict[str, dict] = {}
        self.traffic_expiry = 0.0
        self.connected = False
        self.connected_expiry: float | None = None
        self.stream_expiry = 0.0
        self.on_tick: Callable[[], None] | None = None
        self.cctv_health_map: dict[str, dict] = {}
        self.cctv_snapshots: dict[str, tuple[bytes, str, float]] = {}
        self._sim_time: tuple[str, float] | None = None
        self.crowd_rate_limits: dict[str, float] = {}
        self.crowd_pings: dict[str, dict[str, tuple[dict, float]]] = {}

    def flush(self, states: list[VehicleState], ttl_sec: int | None = None) -> int:
        now = time.time()
        with self.lock:
            count = 0
            for s in states:
                rank = SOURCE_RANK[s.source]
                ttl = max(1, int(ttl_sec if ttl_sec is not None else SOURCE_TTL_SEC[s.source]))
                if rank < 4 and s.vehicle_id in self.live_override_ids:
                    continue
                existing_lock = self.locks.get(s.vehicle_id)
                if existing_lock is not None:
                    lock_rank, lock_exp = existing_lock
                    if lock_exp > now and rank < lock_rank:
                        continue
                self.states[s.vehicle_id] = s
                self.expiry[s.vehicle_id] = now + ttl
                self.locks[s.vehicle_id] = (rank, now + ttl)
                count += 1
            if count:
                self.stream_expiry = now + STREAM_TTL_SEC
            if self.on_tick:
                self.on_tick()
            return count

    def all_states(self) -> list[VehicleState]:
        now = time.time()
        with self.lock:
            for k in list(self.expiry):
                if self.expiry[k] <= now:
                    self.states.pop(k, None)
                    self.locks.pop(k, None)
                    del self.expiry[k]
            return list(self.states.values())

    def stream_active(self) -> bool:
        return time.time() < self.stream_expiry

    def get_states(self, vehicle_ids: list[str]) -> dict[str, VehicleState]:
        with self.lock:
            active = {s.vehicle_id: s for s in self.all_states()}
            return {vid: active[vid] for vid in vehicle_ids if vid in active}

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

    def set_feed_connected(self, connected: bool, ttl_sec: int = 90) -> None:
        with self.lock:
            self.connected = connected
            self.connected_expiry = time.time() + max(1, int(ttl_sec)) if connected else None

    def feed_connected(self) -> bool:
        with self.lock:
            if not self.connected:
                return False
            if self.connected_expiry is not None and time.time() >= self.connected_expiry:
                self.connected = False
                self.connected_expiry = None
                return False
            return True

    def set_cctv_health(self, camera_id: str, health: dict) -> None:
        with self.lock:
            self.cctv_health_map[camera_id] = dict(health)

    def cctv_health(self) -> dict[str, dict]:
        with self.lock:
            return {k: dict(v) for k, v in self.cctv_health_map.items()}

    def set_cctv_snapshot(self, camera_id: str, body: bytes, content_type: str, ttl_sec: int) -> None:
        with self.lock:
            self.cctv_snapshots[camera_id] = (body, content_type, time.monotonic() + max(1, int(ttl_sec)))

    def get_cctv_snapshot(self, camera_id: str) -> tuple[bytes, str] | None:
        with self.lock:
            entry = self.cctv_snapshots.get(camera_id)
            if entry is None:
                return None
            body, content_type, expires_at = entry
            if time.monotonic() >= expires_at:
                self.cctv_snapshots.pop(camera_id, None)
                return None
            return body, content_type

    def set_sim_time(self, iso_ts: str | None, ttl_sec: int = 30) -> None:
        with self.lock:
            self._sim_time = None if iso_ts is None else (iso_ts, time.monotonic() + max(1, int(ttl_sec)))

    def sim_time(self) -> str | None:
        with self.lock:
            if self._sim_time is None:
                return None
            iso_ts, expires_at = self._sim_time
            if time.monotonic() >= expires_at:
                self._sim_time = None
                return None
            return iso_ts

    def check_crowd_rate_limit(self, session_id: str, min_interval_sec: float = 4.0) -> bool:
        now = time.monotonic()
        with self.lock:
            exp = self.crowd_rate_limits.get(session_id, 0.0)
            if now < exp:
                return False
            self.crowd_rate_limits[session_id] = now + min_interval_sec
            return True

    def _prune_crowd_pings_locked(self, vehicle_id: str, now: float) -> list[dict]:
        bucket = self.crowd_pings.get(vehicle_id)
        if not bucket:
            return []
        for sid in [k for k, (_, exp) in bucket.items() if exp <= now]:
            del bucket[sid]
        if not bucket:
            self.crowd_pings.pop(vehicle_id, None)
            return []
        return [dict(p) for p, _ in bucket.values()]

    def upsert_crowd_ping(self, vehicle_id: str, session_id: str, ping: dict, ttl_sec: int = 45) -> list[dict]:
        now = time.monotonic()
        with self.lock:
            bucket = self.crowd_pings.setdefault(vehicle_id, {})
            bucket[session_id] = (dict(ping), now + max(1, int(ttl_sec)))
            return self._prune_crowd_pings_locked(vehicle_id, now)

    def delete_crowd_ping(self, vehicle_id: str, session_id: str) -> list[dict]:
        now = time.monotonic()
        with self.lock:
            bucket = self.crowd_pings.get(vehicle_id)
            if bucket:
                bucket.pop(session_id, None)
            return self._prune_crowd_pings_locked(vehicle_id, now)
