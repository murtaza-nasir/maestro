"""
gather_with_status_check: ordered results, cancellation on pause/stop while
waiting, error propagation and cleanup when the caller is cancelled.

Run with:  PYTHONPATH=maestro_backend python -m pytest tests/test_gather_with_status_check.py
"""
import asyncio
from types import SimpleNamespace

import pytest

from tests.runtime_stubs import install_heavy_dependency_stubs

install_heavy_dependency_stubs()

from ai_researcher.agentic_layer.controller import core_controller  # noqa: E402


class FakeController:
    def __init__(self, status="running"):
        self.mission = SimpleNamespace(status=status)
        self.subtasks = set()
        self.context_manager = SimpleNamespace(get_mission_context=lambda mission_id: self.mission)

    def add_mission_subtask(self, mission_id, task):
        self.subtasks.add(task)

    def remove_mission_subtask(self, mission_id, task):
        self.subtasks.discard(task)


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setattr(core_controller, "GATHER_STATUS_POLL_SECONDS", 0.05)


async def _value_after(value, delay):
    await asyncio.sleep(delay)
    return value


@pytest.mark.asyncio
async def test_results_keep_argument_order():
    controller = FakeController()
    results = await core_controller.gather_with_status_check(
        controller, "m1", _value_after("slow", 0.2), _value_after("fast", 0.01)
    )
    assert results == ["slow", "fast"]


@pytest.mark.asyncio
async def test_pause_while_waiting_cancels_pending_tasks():
    controller = FakeController()
    long_task_cancelled = asyncio.Event()

    async def long_running():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            long_task_cancelled.set()
            raise

    async def pause_soon():
        await asyncio.sleep(0.1)
        controller.mission.status = "paused"
        return "paused it"

    results = await asyncio.wait_for(
        core_controller.gather_with_status_check(controller, "m1", long_running(), pause_soon()),
        timeout=5,
    )
    assert long_task_cancelled.is_set()
    assert results == ["paused it"]
    assert controller.subtasks == set()


@pytest.mark.asyncio
async def test_exception_cancels_siblings_and_propagates():
    controller = FakeController()

    async def boom():
        await asyncio.sleep(0.01)
        raise ValueError("boom")

    sibling = _value_after("never", 30)
    with pytest.raises(ValueError):
        await asyncio.wait_for(core_controller.gather_with_status_check(controller, "m1", boom(), sibling), 5)
    await asyncio.sleep(0)
    assert all(t.done() for t in list(controller.subtasks))


@pytest.mark.asyncio
async def test_return_exceptions_collects_errors_in_order():
    controller = FakeController()

    async def boom():
        raise KeyError("k")

    results = await core_controller.gather_with_status_check(
        controller, "m1", boom(), _value_after(1, 0.01), return_exceptions=True
    )
    assert isinstance(results[0], KeyError) and results[1] == 1


@pytest.mark.asyncio
async def test_caller_cancellation_cancels_children():
    controller = FakeController()
    child_cancelled = asyncio.Event()

    async def child():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            child_cancelled.set()
            raise

    outer = asyncio.ensure_future(core_controller.gather_with_status_check(controller, "m1", child()))
    await asyncio.sleep(0.1)
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    await asyncio.sleep(0.01)
    assert child_cancelled.is_set()


@pytest.mark.asyncio
async def test_already_stopped_mission_runs_nothing():
    controller = FakeController(status="stopped")
    coro = _value_after("x", 0)
    try:
        assert await core_controller.gather_with_status_check(controller, "m1", coro) == []
    finally:
        coro.close()
