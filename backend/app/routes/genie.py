"""Chat, live events and time-of-day suggestions."""
import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..agent.genie import chat
from ..commerce import order_history
from ..events import hub
from ..geo import locate
from ..security import limiter
from .deps import SSE_HEADERS, User, sse

router = APIRouter(prefix="/api", tags=["genie"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(None, max_length=36)
    confirmation_id: str | None = Field(None, max_length=60, description="Set by the Confirm button")
    dish_id: str | None = Field(None, max_length=20, description="Set when the user taps a dish card")
    drop_rules: bool = Field(False, description="The user cleared the limits stated earlier in this chat")


@router.post("/genie/chat")
async def genie_chat(body: ChatRequest, caller: User) -> StreamingResponse:
    limiter.check(f"chat:{caller.user_id}", 40)

    async def events():
        async for event, data in chat(caller, body.message.strip() or "hi", body.conversation_id, body.confirmation_id,
                                      body.dish_id, body.drop_rules):
            yield sse(event, data)

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


def event_stream(channel: str) -> StreamingResponse:
    async def events():
        queue = hub.subscribe(channel)
        try:
            yield sse("ready", {})
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20)
                    yield sse(message["event"], message["data"])
                except TimeoutError:
                    yield ": keep-alive\n\n"  # stops proxies from closing a quiet connection
        finally:
            hub.unsubscribe(channel, queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/events")
async def events(caller: User) -> StreamingResponse:
    """Cart and order updates for this user, including changes made from Claude or Cursor over MCP."""
    return event_stream(f"user:{caller.user_id}")


# --- Suggestions ------------------------------------------------------------------------------
_weather_cache: dict[str, tuple[float, dict | None]] = {}


async def _weather(city: str) -> dict | None:
    """Current weather from Open-Meteo (no key). Only the city centre is sent, never the user's address."""
    cached = _weather_cache.get(city)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    _, lat, lng = locate(city)
    result = None
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            r = await client.get("https://api.open-meteo.com/v1/forecast",
                                 params={"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation"})
            now = r.json()["current"]
            result = {"temperature": round(now["temperature_2m"]), "raining": now["precipitation"] > 0.1}
    except (httpx.HTTPError, KeyError, ValueError):
        pass  # suggestions still work from the time of day
    _weather_cache[city] = (time.monotonic() + (1800 if result else 120), result)
    return result


@router.get("/suggestions")
async def suggestions(caller: User) -> dict:
    weather, history = await asyncio.gather(_weather(caller.city), asyncio.to_thread(order_history, caller))
    hour = datetime.now(ZoneInfo("Asia/Kolkata")).hour
    meal, ideas = (
        ("breakfast", ["Idli sambar for breakfast", "A light breakfast under ₹200"]) if 5 <= hour < 11 else
        ("lunch", ["A filling lunch under ₹300", "Something healthy in 35 minutes"]) if 11 <= hour < 16 else
        ("evening snack", ["Street food snack under ₹200", "Something spicy to munch"]) if 16 <= hour < 19 else
        ("dinner", ["Biryani for two", "A comforting dinner under ₹350"]) if 19 <= hour < 23 else
        ("late-night bite", ["A dessert under ₹200", "Something quick, in 30 minutes"]))
    if weather and weather["raining"]:
        ideas.insert(0, "It's raining, get me something hot and spicy")
    elif weather and weather["temperature"] >= 32:
        ideas.insert(0, "It's hot out, something light")
    usual = next((u for u in history.usual if u.available), None)
    if usual:
        ideas.insert(0, f"My usual {usual.name} from {usual.restaurant_name}")
    ideas.append("Mujhe kuch teekha chahiye ₹300 ke andar")
    return {"meal": meal, "weather": weather, "ideas": ideas[:4]}
