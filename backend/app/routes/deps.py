import json
from typing import Annotated

from fastapi import Depends, Header, Request

from ..errors import TwiggyError
from ..security import Caller, authenticate


def bearer(value: str | None) -> str | None:
    scheme, _, token = (value or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


def any_caller(authorization: Annotated[str | None, Header()] = None) -> Caller:
    return authenticate(bearer(authorization))


def current_caller(caller: Annotated[Caller, Depends(any_caller)]) -> Caller:
    if caller.kind == "guest":  # a friend's token works on its group order and nowhere else
        raise TwiggyError("FORBIDDEN", "Guests can only use their group order.", 403)
    return caller


User = Annotated[Caller, Depends(current_caller)]
AnyUser = Annotated[Caller, Depends(any_caller)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
