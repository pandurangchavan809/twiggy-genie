"""Moves orders through PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED.

Due times live in the database, so a restart loses nothing. The worker sleeps until the next due
time and never polls: an idle app sends no queries, which lets Neon scale to zero.
"""
import asyncio
import heapq
import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal, utcnow
from .events import hub
from .models import Order

FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
log = logging.getLogger("twiggy.simulator")


def _seconds_in(status: str) -> float:
    s = get_settings()
    return {"PLACED": s.sim_placed_seconds, "ACCEPTED": s.sim_accepted_seconds, "PREPARING": s.sim_preparing_seconds,
            "OUT_FOR_DELIVERY": s.sim_delivery_seconds}[status]


def first_transition(placed_at: datetime) -> datetime:
    return placed_at + timedelta(seconds=_seconds_in("PLACED"))


def advance(order: Order, now: datetime) -> bool:
    """Apply every transition that is due. Returns True if the order changed."""
    changed = False
    while order.next_transition_at and order.next_transition_at <= now:
        at = order.next_transition_at
        order.status = FLOW[FLOW.index(order.status) + 1]
        order.history = [*order.history, {"status": order.status, "at": at.isoformat(timespec="seconds") + "Z"}]
        order.next_transition_at = None if order.status == "DELIVERED" else at + timedelta(seconds=_seconds_in(order.status))
        changed = True
    return changed


class Simulator:
    def __init__(self) -> None:
        self._due: list[tuple[datetime, str]] = []
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    def watch(self, order_id: str, due: datetime | None) -> None:
        """Safe from any thread."""
        if due and self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._push, order_id, due)

    def _push(self, order_id: str, due: datetime) -> None:
        heapq.heappush(self._due, (due, order_id))
        self._wake.set()

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        for order_id, due in await asyncio.to_thread(self._load_active):
            heapq.heappush(self._due, (due, order_id))
        while True:
            self._wake.clear()
            wait = (self._due[0][0] - utcnow()).total_seconds() if self._due else None
            if wait is None or wait > 0:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=wait)
                except TimeoutError:
                    pass
                continue
            _, order_id = heapq.heappop(self._due)
            try:
                next_due = await asyncio.to_thread(self._step, order_id)
            except Exception:  # e.g. the database is waking up: retry shortly
                log.exception("could not advance %s", order_id)
                next_due = utcnow() + timedelta(seconds=5)
            if next_due:
                heapq.heappush(self._due, (next_due, order_id))

    @staticmethod
    def _load_active() -> list[tuple[str, datetime]]:
        with SessionLocal() as db:
            return [tuple(r) for r in db.execute(select(Order.id, Order.next_transition_at)
                                                 .where(Order.next_transition_at.is_not(None)))]

    @staticmethod
    def _step(order_id: str) -> datetime | None:
        from .commerce import order_out
        with SessionLocal() as db:
            order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
            if not order or not order.next_transition_at:
                return None
            advance(order, utcnow())
            db.commit()
            # Always publish: a read may have advanced the order a moment before we did.
            hub.publish(f"user:{order.user_id}", "order", order_out(order).model_dump())
            return order.next_transition_at


simulator = Simulator()
