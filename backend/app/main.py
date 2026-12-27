"""Twiggy API: one process serving REST, the MCP endpoint, Genie and the order simulator."""
import asyncio
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .catalog import catalog, create_and_seed
from .config import get_settings
from .errors import TwiggyError
from .events import hub
from .mcp_server import mcp
from .routes import auth, genie, groups, shop, voice
from .routes.deps import bearer
from .security import authenticate, limiter
from .simulator import simulator

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
for noisy in ("httpx", "httpx2", "mcp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

mcp_app = mcp.streamable_http_app()  # also creates the session manager started below


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    hub.bind(asyncio.get_running_loop())
    await asyncio.to_thread(create_and_seed)
    await asyncio.to_thread(catalog.load)
    await asyncio.to_thread(auth.seed_demo_user)
    ticker = asyncio.create_task(simulator.run())
    async with mcp.session_manager.run():
        yield
    ticker.cancel()


app = FastAPI(title="Twiggy Genie API", version="1.0.0", lifespan=lifespan,
              description="Commerce API, Genie agent and MCP server (POST /mcp) for Twiggy.")


class McpEndpoint:
    """Bearer auth in front of /mcp. No request reaches a tool without a known user."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].rstrip("/") != "/mcp":
            return await self.inner(scope, receive, send)
        if scope["method"] == "OPTIONS":  # CORS preflight carries no token
            return await self.inner(scope, receive, send)
        headers = dict(scope["headers"])
        try:
            caller = await asyncio.to_thread(authenticate, bearer(headers.get(b"authorization", b"").decode("latin-1")))
            if caller.kind == "guest":
                raise TwiggyError("FORBIDDEN", "Guests cannot use MCP.", 403)
            limiter.check(f"mcp:{caller.user_id}", 240)
        except TwiggyError as error:
            extra = {"WWW-Authenticate": 'Bearer realm="twiggy"'} if error.status == 401 else {}
            return await JSONResponse(error.to_dict(), error.status, extra)(scope, receive, send)
        await mcp_app({**scope, "path": "/mcp", "raw_path": b"/mcp", "twiggy_caller": caller}, receive, send)


app.add_middleware(McpEndpoint)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["Mcp-Session-Id"], max_age=86400)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(TwiggyError)
async def business_error(_: Request, error: TwiggyError) -> JSONResponse:
    return JSONResponse(error.to_dict(), error.status)


for module in (auth, shop, genie, groups, voice):
    app.include_router(module.router)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health() -> dict:
    """Uptime pings land here. No database call, so pings do not keep Neon awake."""
    s = get_settings()
    return {"ok": True, "dishes": len(catalog.dishes), "llm": bool(s.nebius_api_key), "voice": bool(s.deepgram_api_key)}


@app.get("/")
async def root() -> dict:
    return {"name": "Twiggy Genie API", "docs": "/docs", "mcp": "/mcp", "health": "/health"}
