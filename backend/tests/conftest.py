import os
import socket
import tempfile
import threading
import time

os.environ.update(DATABASE_URL=f"sqlite:///{tempfile.mkdtemp().replace(os.sep, '/')}/test.db", NEBIUS_API_KEY="", DEEPGRAM_API_KEY="",
                  SIM_PLACED_SECONDS="1.5", SIM_ACCEPTED_SECONDS="0.5", SIM_PREPARING_SECONDS="0.5", SIM_DELIVERY_SECONDS="0.5")

import httpx
import pytest
import uvicorn

from app.main import app


@pytest.fixture(scope="session")
def base_url():
    """The real app on a real port, so the MCP client and SSE are tested over HTTP."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


@pytest.fixture
def user(base_url):
    """user(diet=..., allergens=...) -> an HTTP client logged in as a fresh user."""
    clients = []

    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=500) -> httpx.Client:
        r = httpx.post(f"{base_url}/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget})
        token = r.json()["token"]
        client = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        client.token = token
        clients.append(client)
        return client

    yield make
    for c in clients:
        c.close()
