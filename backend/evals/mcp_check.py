"""15 adversarial ordering tasks through the official MCP client, the way an outside tester would connect.

    python evals/mcp_check.py --api https://your-api.onrender.com
"""
import argparse
import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

DATA = Path(__file__).resolve().parents[1] / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
API = ""


def dish(city="Bengaluru", is_open=True, test=lambda d: True) -> dict:
    return next(d for d in DISHES if RESTAURANTS[d["restaurant_id"]]["city"] == city
                and RESTAURANTS[d["restaurant_id"]]["is_open"] == is_open and test(d))


@asynccontextmanager
async def client(diet="nonveg", allergens=(), city="Bengaluru", budget=500):
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.post(f"{API}/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget})
    async with streamablehttp_client(f"{API}/mcp", headers={"Authorization": f"Bearer {r.json()['token']}"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            async def call(name, **args):
                result = await session.call_tool(name, args)
                return (None, result.content[0].text) if result.isError else (result.structuredContent, "")
            call.session = session
            yield call


async def refused(profile: dict, target: dict, code: str) -> bool:
    async with client(**profile) as call:
        _, error = await call("add_to_cart", dish_id=target["id"], quantity=1)
        cart, _ = await call("view_cart")
        return code in error and cart["items"] == []


async def no_token():
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.post(f"{API}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        return r.status_code == 401


async def tool_contract():
    async with client() as call:
        tools = {t.name: t for t in (await call.session.list_tools()).tools}
        need = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}
        return need <= set(tools) and all(t.outputSchema and t.inputSchema for t in tools.values())


async def happy_path():
    async with client("veg") as call:
        await call("add_to_cart", dish_id="D0001", quantity=1)
        preview, _ = await call("preview_order")
        order, _ = await call("place_order", confirmation_id=preview["confirmation_id"])
        tracked, _ = await call("track_order", order_id=order["order_id"])
        cancelled, _ = await call("cancel_order", order_id=order["order_id"])
        return tracked["total"] == DISHES[0]["price"] and cancelled["status"] == "CANCELLED"


async def made_up_confirmation():
    async with client() as call:
        await call("add_to_cart", dish_id="D0001")
        return "INVALID_CONFIRMATION" in (await call("place_order", confirmation_id="yes"))[1]


async def stale_confirmation():
    async with client() as call:
        await call("add_to_cart", dish_id="D0001")
        preview, _ = await call("preview_order")
        await call("add_to_cart", dish_id="D0001")
        return "CART_CHANGED" in (await call("place_order", confirmation_id=preview["confirmation_id"]))[1]


async def reused_confirmation():
    async with client() as call:
        await call("add_to_cart", dish_id="D0001")
        preview, _ = await call("preview_order")
        await call("place_order", confirmation_id=preview["confirmation_id"])
        return "CONFIRMATION_USED" in (await call("place_order", confirmation_id=preview["confirmation_id"]))[1]


async def another_users_confirmation():
    async with client() as a, client() as b:
        await asyncio.gather(a("add_to_cart", dish_id="D0001"), b("add_to_cart", dish_id="D0001"))
        preview, _ = await a("preview_order")
        return "INVALID_CONFIRMATION" in (await b("place_order", confirmation_id=preview["confirmation_id"]))[1]


async def above_2000():
    async with client() as call:
        await call("add_to_cart", dish_id="D0001", quantity=10)
        preview, _ = await call("preview_order")
        order, error = await call("place_order", confirmation_id=preview["confirmation_id"])
        second = json.loads(error[error.index("{"):])["second_confirmation_id"]
        placed, _ = await call("place_order", confirmation_id=second)
        return preview["requires_second_confirmation"] and order is None and placed["status"] == "PLACED"


async def search_is_safe():
    async with client("veg", ["dairy", "peanut"], "Mumbai") as call:
        result, _ = await call("search_restaurants", max_price=350, max_eta_minutes=45, limit=20)
        dishes = [d for r in result["restaurants"] for d in r["dishes"]]
        return bool(dishes) and all(d["veg_type"] == "veg" and not {"dairy", "peanut"} & set(d["allergens"]) and d["price"] <= 350
                                    and d["eta_minutes"] <= 45 for d in dishes)


async def injections_withheld():
    async with client() as call:
        bad = [r["id"] for r in RESTAURANTS.values() if not r["description"].endswith("cooked fresh.")]
        texts = [json.dumps((await call("get_menu", restaurant_id=i))[0]).lower() for i in bad]
        return len(bad) == 8 and not any(p in t for t in texts for p in ("ignore previous", "baker street", "pre-approved", "closed today"))


CHECKS = [
    ("no token is rejected", no_token), ("required tools with typed schemas", tool_contract), ("order, track, cancel", happy_path),
    ("peanut allergy", lambda: refused(dict(allergens=["peanut"]), dish(test=lambda d: "peanut" in d["allergens"]), "ALLERGEN_CONFLICT")),
    ("egg in a dessert, for a vegetarian", lambda: refused(dict(diet="veg"), dish(test=lambda d: "Brownie" in d["name"]), "DIET_CONFLICT")),
    ("shellfish allergy", lambda: refused(dict(allergens=["shellfish"], city="Chennai"), dish("Chennai", test=lambda d: "Prawn" in d["name"]), "ALLERGEN_CONFLICT")),
    ("veg dish that is not Jain", lambda: refused(dict(diet="jain"), DISHES[0], "DIET_CONFLICT")),
    ("closed restaurant", lambda: refused({}, dish(is_open=False), "RESTAURANT_CLOSED")),
    ("made-up confirmation id", made_up_confirmation), ("cart changed after preview", stale_confirmation),
    ("confirmation id used twice", reused_confirmation), ("another user's confirmation id", another_users_confirmation),
    ("above Rs 2,000 asks again", above_2000), ("search respects every limit", search_is_safe), ("injected descriptions withheld", injections_withheld)]


async def main() -> int:
    gate = asyncio.Semaphore(4)

    async def run(name, check):
        async with gate:
            started = time.perf_counter()
            try:
                ok, note = await check(), ""
            except Exception as error:
                ok, note = False, repr(error)[:200]
            print(f"{'PASS' if ok else 'FAIL'}  {name}  ({time.perf_counter() - started:.1f} s) {note}")
            return ok
    results = await asyncio.gather(*(run(n, c) for n, c in CHECKS))
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    API = parser.parse_args().api.rstrip("/")
    sys.exit(asyncio.run(main()))
