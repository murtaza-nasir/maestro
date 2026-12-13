"""ProcessWideSemaphore must bind across threads and event loops."""
import asyncio
import threading
import time

from ai_researcher.global_semaphore import ProcessWideSemaphore, get_global_llm_semaphore, reset_global_semaphore


def test_limit_binds_across_threads_and_loops():
    sem = ProcessWideSemaphore(2)
    active = 0
    peak = 0
    lock = threading.Lock()

    async def worker():
        nonlocal active, peak
        async with sem:
            with lock:
                active += 1
                peak = max(peak, active)
            await asyncio.sleep(0.03)
            with lock:
                active -= 1

    def run_loop():
        async def many():
            await asyncio.gather(*[worker() for _ in range(4)])
        asyncio.run(many())

    threads = [threading.Thread(target=run_loop) for _ in range(3)]  # 3 separate loops
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert peak == 2


def test_cancelled_waiter_does_not_leak_a_permit():
    sem = ProcessWideSemaphore(1)

    async def main():
        await sem.acquire()
        waiter = asyncio.create_task(sem.acquire())
        await asyncio.sleep(0.02)
        waiter.cancel()
        try:
            await waiter
        except asyncio.CancelledError:
            pass
        sem.release()
        await asyncio.wait_for(sem.acquire(), 1)  # would hang if the cancelled waiter had taken it
    asyncio.run(main())


def test_global_llm_semaphore_is_a_singleton(monkeypatch):
    reset_global_semaphore()
    monkeypatch.setenv("GLOBAL_MAX_CONCURRENT_LLM_REQUESTS", "7")
    a = get_global_llm_semaphore()
    assert a is get_global_llm_semaphore() and a.limit == 7
    reset_global_semaphore()
