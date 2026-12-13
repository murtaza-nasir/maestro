"""AsyncTaskManager must work when tasks live on a mission loop and /stop runs on another loop."""
import asyncio
import threading

from ai_researcher.agentic_layer.controller.utils.async_task_manager import AsyncTaskManager


def test_cancel_from_another_loop_and_thread():
    manager = AsyncTaskManager()
    registered = threading.Event()
    finished = threading.Event()
    outcome = {}

    def mission_thread():
        async def run():
            async def long_step():
                await asyncio.sleep(30)

            task = await manager.create_cancellable_task("m1", long_step())
            registered.set()
            try:
                await task
                outcome["result"] = "completed"
            except asyncio.CancelledError:
                outcome["result"] = "cancelled"

        asyncio.run(run())
        finished.set()

    t = threading.Thread(target=mission_thread, daemon=True)
    t.start()
    assert registered.wait(5)

    # Simulate the /stop endpoint on the main loop
    cancelled = asyncio.run(manager.cancel_mission_tasks("m1"))

    assert cancelled == 1
    assert finished.wait(5), "mission task was not cancelled across loops"
    assert outcome["result"] == "cancelled"


def test_cancel_unknown_mission_is_zero():
    assert asyncio.run(AsyncTaskManager().cancel_mission_tasks("nope")) == 0
