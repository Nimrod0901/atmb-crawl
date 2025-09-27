from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable


# All comments are in English per user's preference.


async def retry_async[T](
    func: Callable[[], Awaitable[T]],
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 5.0,
    jitter: float = 0.3,
) -> T:
    """Simple exponential backoff with jitter for async call."""
    attempt = 0
    while True:
        try:
            return await func()
        except Exception as e:
            attempt += 1
            if attempt > retries:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay *= 1.0 + random.random() * jitter
            logging.getLogger("atmb").warning(f"retrying (attempt {attempt}): {e}")
            await asyncio.sleep(delay)
