"""Speech in and out. Audio passes through this server so the Deepgram key never reaches a browser."""
import asyncio
import contextlib
import json
import logging
import re

import httpx
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from websockets.asyncio.client import connect

from ..config import get_settings
from ..errors import TwiggyError
from ..security import authenticate, limiter
from .deps import User

router = APIRouter(prefix="/api/voice", tags=["voice"])
log = logging.getLogger("twiggy.voice")

LISTEN_URL = ("wss://api.deepgram.com/v1/listen?model=nova-3&language=multi&encoding=linear16&sample_rate=16000&channels=1"
              "&interim_results=true&smart_format=true&numerals=true&endpointing=350&utterance_end_ms=1000&vad_events=true"
              "&keyterm=paneer&keyterm=biryani&keyterm=Jain&keyterm=dosa&keyterm=teekha&keyterm=Genie")
MAX_SESSION_SECONDS = 300
_http: httpx.AsyncClient | None = None


@router.websocket("/listen")
async def listen(ws: WebSocket) -> None:
    """Browser -> 16 kHz PCM frames. Server -> {type: ready | partial | final | end | error}.

    The first message must be {"token": ...}: browsers cannot set headers on a WebSocket, and a
    token in the URL would end up in logs.
    """
    await ws.accept()
    try:
        hello = await asyncio.wait_for(ws.receive_json(), timeout=10)
        caller = await asyncio.to_thread(authenticate, str(hello.get("token", "")))
        limiter.check(f"listen:{caller.user_id}", 20)
        if caller.kind == "guest" or not get_settings().deepgram_api_key:
            raise TwiggyError("VOICE_OFF", "Voice is not available.")
    except TwiggyError as error:
        await ws.send_json({"type": "error", "message": error.message})
        return await ws.close(4401)
    except (TimeoutError, ValueError, AttributeError, WebSocketDisconnect):
        with contextlib.suppress(RuntimeError):
            await ws.close(4400)
        return

    try:
        async with connect(LISTEN_URL, additional_headers={"Authorization": f"Token {get_settings().deepgram_api_key}"}) as dg:
            await ws.send_json({"type": "ready"})

            async def upload() -> None:
                while True:
                    message = await ws.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    if chunk := message.get("bytes"):
                        await dg.send(chunk[:64_000])

            async def download() -> None:
                async for raw in dg:
                    event = json.loads(raw)
                    if event.get("type") == "Results":
                        text = event["channel"]["alternatives"][0]["transcript"]
                        if text:
                            await ws.send_json({"type": "final" if event["is_final"] else "partial", "text": text})
                        if event.get("speech_final"):
                            await ws.send_json({"type": "end"})
                    elif event.get("type") == "UtteranceEnd":
                        await ws.send_json({"type": "end"})

            tasks = [asyncio.create_task(upload()), asyncio.create_task(download())]
            _, pending = await asyncio.wait(tasks, timeout=MAX_SESSION_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as error:
        log.warning("speech recognition failed: %s", type(error).__name__)
        with contextlib.suppress(Exception):
            await ws.send_json({"type": "error", "message": "Speech recognition is unavailable."})
    with contextlib.suppress(Exception):
        await ws.close()


class Speak(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    language: str = "en"


@router.post("/speak")
async def speak(body: Speak, caller: User) -> StreamingResponse:
    global _http
    key = get_settings().deepgram_api_key
    if not key:
        raise TwiggyError("VOICE_OFF", "Voice is not configured.", 503)
    limiter.check(f"speak:{caller.user_id}", 60)
    hindi = body.language in ("hi", "hinglish")
    text = re.sub(r"₹\s*(\d+)", r"\1 rupaye" if body.language == "hinglish" else r"\1 रुपये" if hindi else r"\1 rupees", body.text)
    text = re.sub(r"(\d) × ", r"\1 ", text)
    _http = _http or httpx.AsyncClient(timeout=15, limits=httpx.Limits(keepalive_expiry=120))  # a warm connection answers sooner
    version, model = ("v2", "flux-anjali-hi") if hindi else ("v1", "aura-2-thalia-en")  # the quickest voice for each language
    # Raw samples, not MP3: browsers hold back a streamed MP3 for seconds before they play it.
    request = _http.build_request("POST", f"https://api.deepgram.com/{version}/speak",
                                  params={"model": model, "encoding": "linear16", "sample_rate": 24000, "container": "none"},
                                  headers={"Authorization": f"Token {key}"}, json={"text": text})
    try:
        response = await _http.send(request, stream=True)
    except httpx.HTTPError:
        raise TwiggyError("VOICE_FAILED", "Speech is unavailable.", 502) from None
    if response.status_code != 200:
        await response.aclose()
        raise TwiggyError("VOICE_FAILED", "Speech is unavailable.", 502)

    async def audio():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()

    return StreamingResponse(audio(), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})
