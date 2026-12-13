"""
Mission thread pool saturation/shutdown and the duplicate-start claim used by
/missions/{id}/start and /resume.

Run with:  PYTHONPATH=maestro_backend python -m pytest tests/test_mission_runtime_guards.py
"""
import threading
import time

import pytest

from services.mission_thread_pool import MissionThreadPool


def test_pool_reports_saturation_and_releases_slots():
    pool = MissionThreadPool(max_workers=2)
    release = threading.Event()
    try:
        assert not pool.is_saturated()
        futures = [pool.submit(release.wait, 5) for _ in range(2)]
        assert pool.is_saturated()          # third mission would have to wait
        extra = pool.submit(release.wait, 5)
        deadline = time.monotonic() + 2
        while pool.running_count < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert pool.stats() == {"max_workers": 2, "running": 2, "waiting": 1}
        release.set()
        for f in futures + [extra]:
            f.result(timeout=5)
        assert pool.stats() == {"max_workers": 2, "running": 0, "waiting": 0}
        assert not pool.is_saturated()
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_bounded_shutdown_cancels_queued_jobs_and_does_not_wait_forever():
    pool = MissionThreadPool(max_workers=1)
    stop = threading.Event()
    running = pool.submit(stop.wait, 30)
    queued = pool.submit(lambda: "never runs")
    deadline = time.monotonic() + 2
    while pool.running_count < 1 and time.monotonic() < deadline:
        time.sleep(0.01)

    started = time.monotonic()
    finished = pool.shutdown_bounded(timeout=0.5)
    elapsed = time.monotonic() - started

    assert finished is False                 # the long job was still running
    assert elapsed < 3
    assert queued.cancelled()
    assert pool.waiting_count == 0           # cancelled job released its slot
    stop.set()
    running.result(timeout=5)


@pytest.fixture
def missions_api(monkeypatch):
    from tests.runtime_stubs import install_heavy_dependency_stubs
    install_heavy_dependency_stubs()
    from api import missions
    from ai_researcher.agentic_layer.controller.utils import mission_lifecycle

    class FakeLifecycle:
        running = set()

        def is_mission_running(self, mission_id):
            return mission_id in self.running

    fake = FakeLifecycle()
    monkeypatch.setattr(mission_lifecycle, "get_lifecycle_manager", lambda: fake)
    missions._active_mission_runs.clear()
    yield missions, fake
    missions._active_mission_runs.clear()


def test_second_claim_is_rejected_until_released(missions_api):
    missions, _ = missions_api
    assert missions._claim_mission_run("m1") is True
    assert missions._claim_mission_run("m1") is False     # double click -> 409
    assert missions._claim_mission_run("m2") is True      # other missions unaffected
    missions._release_mission_run("m1")
    assert missions._claim_mission_run("m1") is True


def test_claim_rejected_while_lifecycle_reports_running(missions_api):
    missions, lifecycle = missions_api
    lifecycle.running = {"m1"}
    assert missions._claim_mission_run("m1") is False


def test_pool_saturation_helper_tolerates_plain_executor(missions_api):
    from concurrent.futures import ThreadPoolExecutor
    missions, _ = missions_api
    plain = ThreadPoolExecutor(max_workers=1)
    try:
        assert missions._pool_is_saturated(plain) is False
    finally:
        plain.shutdown()
