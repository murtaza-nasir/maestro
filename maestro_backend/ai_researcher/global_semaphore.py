"""
Global semaphore for limiting concurrent requests to LLM endpoints.
This ensures we don't overwhelm the VLLM server regardless of how many users/chats are active.
"""

import asyncio
import os
import logging
import threading

logger = logging.getLogger(__name__)


class ProcessWideSemaphore:
    """
    A concurrency limit that binds across threads AND event loops.

    Every mission runs in its own thread with its own event loop, and asyncio.Semaphore is
    bound to a single loop, so per-loop semaphores never limit anything globally. This wraps a
    threading.BoundedSemaphore and waits for it without blocking the loop or occupying an
    executor thread (non-blocking acquire + short async sleeps), so cancellation can't leak a
    permit. Usable as `async with sem:`.
    """

    def __init__(self, limit: int):
        self.limit = max(1, int(limit))
        self._sem = threading.BoundedSemaphore(self.limit)

    async def acquire(self) -> bool:
        delay = 0.005
        while not self._sem.acquire(blocking=False):
            await asyncio.sleep(delay)
            delay = min(delay * 2, 0.1)
        return True

    def release(self) -> None:
        self._sem.release()

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.release()


_llm_semaphore = None
_llm_semaphore_lock = threading.Lock()

def get_global_llm_semaphore(max_concurrent: int = None) -> ProcessWideSemaphore:
    """
    Get or create the process-wide LLM semaphore (shared by all threads and event loops).
    
    Args:
        max_concurrent: Maximum concurrent requests, used only when the semaphore is first
            created. If not provided, uses env var or default.
    
    Returns:
        The global semaphore instance
    """
    global _llm_semaphore
    with _llm_semaphore_lock:
        if _llm_semaphore is None:
            if max_concurrent is None:
                max_concurrent = int(os.getenv("GLOBAL_MAX_CONCURRENT_LLM_REQUESTS", "200"))  # Higher default to prevent bottlenecks
            _llm_semaphore = ProcessWideSemaphore(max_concurrent)
            logger.info(f"Created process-wide LLM semaphore with limit: {_llm_semaphore.limit}")
        return _llm_semaphore

def reset_global_semaphore():
    """Reset the global semaphore (mainly for testing)."""
    global _llm_semaphore
    with _llm_semaphore_lock:
        _llm_semaphore = None
    logger.info("Reset global LLM semaphore")
