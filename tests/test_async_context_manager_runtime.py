"""
Runtime behaviour of AsyncContextManager: throttled context persistence,
single-path log delivery and restart recovery. The database layer is faked.

Run with:  PYTHONPATH=maestro_backend python -m pytest tests/test_async_context_manager_runtime.py
"""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from tests.runtime_stubs import install_heavy_dependency_stubs

install_heavy_dependency_stubs()

from ai_researcher.agentic_layer import async_context_manager as acm  # noqa: E402


class FakeCrud:
    """Records calls made by AsyncContextManager to database.async_crud."""

    def __init__(self, missions=()):
        self.calls = []
        self.missions = list(missions)

    def __getattr__(self, name):
        async def recorder(*args, **kwargs):
            self.calls.append((name, kwargs))
            if name == "get_missions_excluding_statuses":
                return self.missions
            return None
        return recorder

    def count(self, name):
        return sum(1 for call_name, _ in self.calls if call_name == name)


@asynccontextmanager
async def fake_get_async_db():
    yield object()


@pytest.fixture
def manager(monkeypatch):
    fake_crud = FakeCrud()
    monkeypatch.setattr(acm, "crud", fake_crud)
    monkeypatch.setattr(acm, "get_async_db", fake_get_async_db)
    monkeypatch.setattr(acm, "CONTEXT_SAVE_INTERVAL_SECONDS", 60.0)
    sent = []
    monkeypatch.setattr(acm, "_send_websocket_update", lambda coro: (sent.append(coro), coro.close()))
    mgr = acm.AsyncContextManager()
    mgr._fake_crud = fake_crud
    mgr._sent = sent
    yield mgr
    for task in list(acm._background_tasks):
        task.cancel()


def _add_mission(mgr, mission_id="m1", **fields):
    mission = acm.MissionContext(mission_id=mission_id, user_request="test request", **fields)
    mgr._missions[mission_id] = mission
    return mission


@pytest.mark.asyncio
async def test_log_execution_step_does_not_rewrite_context_per_log(manager):
    _add_mission(manager, status="running")

    for i in range(20):
        await manager.log_execution_step("m1", "Agent", f"step {i}", full_output={"big": "x" * 100})

    crud = manager._fake_crud
    assert crud.count("create_execution_log") == 20          # every log still goes to its table
    assert crud.count("update_mission_context") == 1         # first write only, then throttled
    assert crud.count("get_chat") == 0 and crud.count("get_mission") == 0
    assert "m1" in manager._dirty_contexts
    assert len(manager.get_mission_context("m1").execution_log) == 20

    # Pending changes are written by a flush (deferred save / status change / shutdown)
    await manager.flush_mission_context("m1")
    assert crud.count("update_mission_context") == 2
    assert "m1" not in manager._dirty_contexts


@pytest.mark.asyncio
async def test_status_change_writes_immediately_and_clears_dirty_state(manager, monkeypatch):
    import api.websockets
    async def no_ws(*args, **kwargs):
        return None
    monkeypatch.setattr(api.websockets, "send_status_update", no_ws)
    _add_mission(manager, status="running")
    await manager.log_execution_step("m1", "Agent", "a")
    await manager.log_execution_step("m1", "Agent", "b")
    assert "m1" in manager._dirty_contexts

    await manager.update_mission_status("m1", "completed")

    crud = manager._fake_crud
    assert crud.count("update_mission_status") == 1
    assert crud.count("update_mission_context") == 2
    assert "m1" not in manager._dirty_contexts


@pytest.mark.asyncio
async def test_log_delivered_once_via_callback_when_provided(manager):
    _add_mission(manager, status="running")
    received = []

    await manager.log_execution_step(
        "m1", "Agent", "with callback",
        log_queue=object(), update_callback=lambda q, entry: received.append(entry)
    )
    assert len(received) == 1
    assert received[0] is manager.get_mission_context("m1").execution_log[-1]  # no deep copy
    assert manager._sent == []                                                  # no second send

    await manager.log_execution_step("m1", "Agent", "without callback")
    assert len(manager._sent) == 1


@pytest.mark.asyncio
async def test_restart_recovery_marks_interrupted_missions_stopped(monkeypatch):
    def row(mission_id, **fields):
        ctx = acm.MissionContext(mission_id=mission_id, user_request="r", **fields)
        return SimpleNamespace(id=mission_id, mission_context=ctx.model_dump(mode="json"),
                               status=ctx.status, user_request="r", created_at=None,
                               updated_at=None, error_info=None)

    rows = [
        row("running", status="running"),
        row("fresh", status="planning"),                                   # never started
        row("preparing", status="planning", metadata={"status": "planning"}),  # /start began
        row("phase", status="planning", execution_phase="initial_research"),
        row("paused", status="paused"),
    ]
    fake_crud = FakeCrud(rows)
    monkeypatch.setattr(acm, "crud", fake_crud)
    monkeypatch.setattr(acm, "get_async_db", fake_get_async_db)

    mgr = acm.AsyncContextManager()
    await mgr.async_init()

    statuses = {mid: m.status for mid, m in mgr._missions.items()}
    assert statuses == {"running": "stopped", "fresh": "planning", "preparing": "stopped",
                        "phase": "stopped", "paused": "paused"}
    assert mgr._missions["running"].metadata["interrupted_by_restart"]["previous_status"] == "running"
    updated = sorted(kw["mission_id"] for name, kw in fake_crud.calls if name == "update_mission_status")
    assert updated == ["phase", "preparing", "running"]
    assert all(kw["status"] == "stopped" for name, kw in fake_crud.calls if name == "update_mission_status")


@pytest.mark.asyncio
async def test_terminal_status_releases_per_mission_caches(manager, monkeypatch):
    import api.websockets
    async def no_ws(*args, **kwargs):
        return None
    monkeypatch.setattr(api.websockets, "send_status_update", no_ws)
    _add_mission(manager, status="running")
    manager._processed_documents_per_mission["m1"] = {"web:x"}
    await manager.update_mission_stats("m1", {"call_id": "c1", "cost": 0.01})
    assert "c1" in manager.tracked_calls

    await manager.update_mission_status("m1", "failed", "boom")

    assert "m1" not in manager._processed_documents_per_mission
    assert "c1" not in manager.tracked_calls
