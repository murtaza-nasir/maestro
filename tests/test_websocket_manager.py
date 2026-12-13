"""
Unit tests for services.websocket_manager.

Run with:  PYTHONPATH=maestro_backend python -m pytest tests/test_websocket_manager.py
"""
import asyncio
import json
import threading
from datetime import datetime, timedelta

import pytest

from services import websocket_manager as wsm


class FakeWebSocket:
    """Minimal stand-in for starlette's WebSocket."""

    def __init__(self, hang=False, fail=False):
        self.sent = []
        self.closed = False
        self.hang = hang
        self.fail = fail

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket closed")
        if self.hang:
            await asyncio.sleep(3600)
        self.sent.append(json.loads(text))

    async def close(self, *args, **kwargs):
        self.closed = True


@pytest.fixture
def manager(monkeypatch):
    """A fresh (non-singleton) manager with short timeouts."""
    monkeypatch.setattr(wsm, "SEND_TIMEOUT_SECONDS", 0.2)
    saved = wsm.WebSocketManager._instance
    wsm.WebSocketManager._instance = None
    try:
        mgr = wsm.WebSocketManager()
    finally:
        wsm.WebSocketManager._instance = saved
    yield mgr
    for conn in list(mgr._connections.values()):
        if conn.sender_task:
            conn.sender_task.cancel()
    if mgr._cleanup_task:
        mgr._cleanup_task.cancel()


async def _wait_for(predicate, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


@pytest.mark.asyncio
async def test_identical_messages_are_not_dropped(manager):
    ws = FakeWebSocket()
    conn_id = await manager.connect(ws, user_id="1", connection_type="research")
    await manager.subscribe_to_mission(conn_id, "m1")

    for _ in range(2):
        await manager.send_to_mission("m1", {"type": "logs_update", "data": [1]})

    assert await _wait_for(lambda: len(ws.sent) == 2)


@pytest.mark.asyncio
async def test_slow_client_does_not_block_others_and_is_dropped(manager):
    fast, slow = FakeWebSocket(), FakeWebSocket(hang=True)
    fast_id = await manager.connect(fast, user_id="1", connection_type="research")
    slow_id = await manager.connect(slow, user_id="2", connection_type="research")
    await manager.subscribe_to_mission(fast_id, "m1")
    await manager.subscribe_to_mission(slow_id, "m1")

    for i in range(5):
        await manager.send_to_mission("m1", {"type": "logs_update", "n": i})

    # The fast client gets everything well before the slow client's send timeout fires
    assert await _wait_for(lambda: len(fast.sent) == 5, timeout=0.15)
    assert [m["n"] for m in fast.sent] == list(range(5))
    # The slow client is disconnected once its send times out
    assert await _wait_for(lambda: slow_id not in manager._connections)
    assert slow.closed
    assert fast_id in manager._connections


@pytest.mark.asyncio
async def test_failed_send_disconnects_without_retry_sleep(manager):
    ws = FakeWebSocket(fail=True)
    conn_id = await manager.connect(ws, user_id="1", connection_type="research")
    await manager.subscribe_to_mission(conn_id, "m1")
    await manager.send_to_mission("m1", {"type": "x"})
    assert await _wait_for(lambda: conn_id not in manager._connections, timeout=0.5)
    assert "m1" not in manager._mission_subscriptions


@pytest.mark.asyncio
async def test_queue_is_bounded(manager, monkeypatch):
    monkeypatch.setattr(wsm, "CONNECTION_QUEUE_SIZE", 3)
    ws = FakeWebSocket(hang=True)
    monkeypatch.setattr(wsm, "SEND_TIMEOUT_SECONDS", 60)
    conn_id = await manager.connect(ws, user_id="1", connection_type="research")
    await manager.subscribe_to_mission(conn_id, "m1")
    for i in range(10):
        await manager.send_to_mission("m1", {"type": "x", "n": i})
    assert await _wait_for(lambda: conn_id not in manager._connections)


@pytest.mark.asyncio
async def test_send_from_foreign_thread_is_delivered_on_owning_loop(manager):
    ws = FakeWebSocket()
    conn_id = await manager.connect(ws, user_id="1", connection_type="research")
    await manager.subscribe_to_mission(conn_id, "m1")
    main_loop = asyncio.get_running_loop()
    seen_loops = []

    original = manager._queue_message

    async def spy(message, connection_ids):
        seen_loops.append(asyncio.get_running_loop())
        await original(message, connection_ids)

    manager._queue_message = spy

    def mission_thread():
        # Mimics a mission thread running its own event loop
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(manager.send_to_mission("m1", {"type": "logs_update"}))
        finally:
            loop.close()

    t = threading.Thread(target=mission_thread)
    t.start()
    await asyncio.get_running_loop().run_in_executor(None, t.join)

    assert await _wait_for(lambda: len(ws.sent) == 1)
    assert seen_loops == [main_loop]


@pytest.mark.asyncio
async def test_cleanup_pass_does_not_refresh_last_ping(manager):
    quiet, chatty = FakeWebSocket(), FakeWebSocket()
    quiet_id = await manager.connect(quiet, user_id="1", connection_type="research")
    chatty_id = await manager.connect(chatty, user_id="2", connection_type="research")
    now = datetime.now()
    manager._connections[quiet_id].last_ping = now - timedelta(minutes=1)
    manager._connections[chatty_id].last_ping = now - timedelta(minutes=1)

    # First pass: both are past the heartbeat threshold -> heartbeat sent, last_ping untouched
    await manager._cleanup_pass(now=now)
    assert await _wait_for(lambda: len(quiet.sent) == 1 and len(chatty.sent) == 1)
    assert quiet.sent[0]["type"] == "heartbeat"
    assert manager._connections[quiet_id].last_ping == now - timedelta(minutes=1)

    # Only the chatty client answers
    await manager.handle_ping(chatty_id)

    # 4.5 minutes later the quiet one has been silent for 5.5 minutes and is dropped;
    # the chatty one (pinged just now) survives
    await manager._cleanup_pass(now=now + timedelta(minutes=4, seconds=30))
    assert quiet_id not in manager._connections
    assert chatty_id in manager._connections
