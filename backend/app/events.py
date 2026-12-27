"""In-process publish/subscribe behind every live update (cart, order status, group order)."""
import asyncio
from collections import defaultdict


class Hub:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, channel: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers[channel].add(queue)
        return queue

    def unsubscribe(self, channel: str, queue: asyncio.Queue) -> None:
        self._subscribers[channel].discard(queue)
        if not self._subscribers[channel]:
            del self._subscribers[channel]

    def publish(self, channel: str, event: str, data: dict) -> None:
        """Safe from any thread: commerce code runs in worker threads."""
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._deliver, channel, {"event": event, "data": data})

    def _deliver(self, channel: str, message: dict) -> None:
        for queue in self._subscribers.get(channel, ()):
            if not queue.full():  # a stuck client loses updates instead of eating memory
                queue.put_nowait(message)


hub = Hub()
