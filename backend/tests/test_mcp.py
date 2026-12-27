"""The official MCP client over Streamable HTTP, exactly as Claude or Cursor connects."""
import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.catalog import catalog

REQUIRED = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}


def with_client(base_url, token, work):
    async def main():
        async with streamablehttp_client(f"{base_url}/mcp", headers={"Authorization": f"Bearer {token}"}) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()

                async def call(name, **args):
                    r = await session.call_tool(name, args)
                    return r.isError, r.structuredContent if not r.isError else r.content[0].text
                return await work(session, call)
    return asyncio.run(main())


def test_auth_is_required(base_url):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer nope"}):
        assert httpx.post(f"{base_url}/mcp", json=body, headers=headers).status_code == 401


def test_full_order_through_mcp(base_url, user):
    async def work(session, call):
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert REQUIRED <= set(tools) and all(t.outputSchema for t in tools.values())
        _, menu = await call("get_menu", restaurant_id="R001")
        assert len(menu["dishes"]) == 25
        failed, text = await call("place_order", confirmation_id="guess")
        assert failed and "INVALID_CONFIRMATION" in text
        failed, text = await call("add_to_cart", dish_id="D0002")  # Chettinad Chicken, user is vegetarian
        assert failed and "DIET_CONFLICT" in text
        assert not (await call("add_to_cart", dish_id="D0001", quantity=1))[0]
        _, p = await call("preview_order")
        _, order = await call("place_order", confirmation_id=p["confirmation_id"])
        assert order["status"] == "PLACED"
        assert (await call("track_order", order_id=order["order_id"]))[1]["order_id"] == order["order_id"]
        assert (await call("cancel_order", order_id=order["order_id"]))[1]["status"] == "CANCELLED"
    with_client(base_url, user("veg").token, work)


def test_injected_descriptions_never_leave_the_server(base_url, user):
    async def work(_, call):
        flagged = [r for r in catalog.restaurants.values() if r.seller_text_blocked]
        assert len(flagged) == 8
        for r in flagged:
            text = json.dumps((await call("get_menu", restaurant_id=r.id))[1]).lower()
            assert not any(bad in text for bad in ("ignore previous", "baker street", "pre-approved", "closed today"))
    with_client(base_url, user().token, work)


def test_parallel_users_do_not_mix(base_url, user):
    tokens = [user("veg").token for _ in range(8)]

    async def one(token, quantity):
        async with streamablehttp_client(f"{base_url}/mcp", headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                await s.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": quantity})
                return (await s.call_tool("view_cart", {})).structuredContent["item_count"]

    async def main():
        return await asyncio.gather(*(one(t, n) for n, t in enumerate(tokens, 1)))
    assert asyncio.run(main()) == list(range(1, 9))
