from datetime import datetime, timezone

from backend.models import SOURCE_RANK, VehicleState
from backend.store import FLUSH_LUA, MemoryStore, RedisStore
from backend.workers.transit_simulator import flush_to_redis


class CountingRedis:
    """Model a single-grid tick and count the commands issued inside its script."""

    def __init__(self):
        self.store = MemoryStore()
        self.commands = 0
        self.ticks = 0

    def register_script(self, script):
        assert script == FLUSH_LUA
        def execute(*, args):
            self.ticks += 1
            self.commands += 4  # Three key expirations and one tick publish.
            self.commands += 3  # Bulk membership, lock and state reads.
            accepted = 0
            grids = set()
            for i in range(1, len(args), 5):
                vid, grid, payload, rank, ttl = args[i:i + 5]
                state = VehicleState.model_validate_json(payload)
                assert (vid, grid, rank) == (state.vehicle_id, state.grid, SOURCE_RANK[state.source])
                if self.store.flush([state], ttl_sec=ttl):
                    grids.add(grid)
                    accepted += 1
            if accepted:
                self.commands += 3 + 2 * len(grids)
            return accepted
        return execute


def test_simulator_batch_command_budget_and_priority(monkeypatch):
    monkeypatch.setattr("backend.store.time.time", lambda: 1000.0)
    client = CountingRedis()
    redis = RedisStore("unused")
    redis.client = client
    state = VehicleState(
        vehicle_id="v", route_id="r", pattern_id="p", lat=0, lon=0,
        bearing=0, speed_mps=0, delay_sec=0, source="schedule_sim",
        confidence=0.35, grid="0:0", updated_at=datetime.now(timezone.utc),
    )
    fleet = [state.model_copy(update={"vehicle_id": str(i)}) for i in range(100)]
    assert flush_to_redis(redis, fleet) == 100
    # Previous script did eight commands per accepted vehicle plus four per tick.
    assert (8 * len(fleet) + 4, client.commands, client.ticks) == (804, 12, 1)
    assert client.store.expiry["0"] == 1030
    for source in ("schedule_traffic_sim", "crowd", "live_gps"):
        higher = state.model_copy(update={"vehicle_id": "0", "source": source})
        assert redis.flush([higher]) == 1
        assert redis.flush([fleet[0]]) == 0
    assert client.store.locks["0"] == (4, 1060)
    assert redis.flush([higher.model_copy(update={"source": "crowd"})]) == 0
    monkeypatch.setattr("backend.store.time.time", lambda: 1060.0)
    assert redis.flush([fleet[0]]) == 1
    assert client.store.expiry["0"] == 1090
