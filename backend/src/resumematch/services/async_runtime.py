import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar


T = TypeVar("T")


def run_coroutine_from_sync(coroutine: Coroutine[Any, Any, T]) -> T:
    """Run async provider work from a synchronous Celery task.

    Normal workers have no active event loop. Celery eager mode may execute the
    same task inside FastAPI's loop, where asyncio.run() is invalid; isolate that
    exceptional path in a short-lived worker thread.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-async-bridge") as executor:
        return executor.submit(asyncio.run, coroutine).result()
