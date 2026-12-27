"""Runs MCP tools for Genie, adds the limits the user stated, and records a readable trace."""
import json
import time
from collections.abc import Awaitable, Callable

from mcp.server.fastmcp.exceptions import ToolError

from ..geo import normalise_city
from ..mcp_server import local_caller, mcp
from ..security import Caller
from .intent import Limits

Emit = Callable[[str, dict], Awaitable[None]]
MUTATIONS = {"add_to_cart", "update_cart_item"}
# Kept away from the model: code runs preview_order after every cart change, and place_order only
# after a yes that code has verified.
CODE_ONLY = {"place_order", "preview_order"}


class ToolFailed(Exception):
    def __init__(self, error: dict):
        super().__init__(error.get("message", ""))
        self.error = error


async def model_tools(read_only: bool = False) -> list[dict]:
    """The MCP tool list in the format chat models expect. One source of truth for schemas."""
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.inputSchema}}
            for t in await mcp.list_tools() if t.name not in CODE_ONLY and (t.annotations.readOnlyHint or not read_only)]


class Toolbox:
    def __init__(self, caller: Caller, limits: Limits, may_replace_cart: bool, emit: Emit):
        self.caller, self.limits, self.may_replace_cart, self.emit = caller, limits, may_replace_cart, emit
        self.calls = 0
        self.cart_changed = False
        self.replace_with: dict | None = None
        self.last_search: dict | None = None
        self.last_query = ""
        self.failed_add = False
        self.swap: dict | None = None  # set when the user asks to swap the only dish in the cart

    def _apply_limits(self, name: str, args: dict) -> dict:
        """The model can only make a search or an add stricter than what the user said, never looser."""
        args = {k: v for k, v in args.items() if v not in (None, "", [])}
        cap, eta = self.limits.max_total, self.limits.max_eta
        if name == "search_restaurants":
            if not normalise_city(args.get("city", "")):
                args.pop("city", None)  # e.g. "City Centre, Mumbai": fall back to the user's own city
            if cap:
                args["max_price"] = min(cap, args.get("max_price", cap))
            if eta:
                args["max_eta_minutes"] = min(eta, args.get("max_eta_minutes", eta))
        elif name == "add_to_cart":
            if cap:
                args["max_total"] = cap
            if self.swap:
                args = {**args, **self.swap}
            if not self.may_replace_cart:
                args.pop("replace_cart", None)
        return args

    async def call(self, name: str, args: dict) -> dict:
        args = self._apply_limits(name, args)
        self.calls += 1
        call_id = self.calls
        await self.emit("tool_start", {"id": call_id, "name": name, "args": args})
        started = time.perf_counter()
        token = local_caller.set(self.caller)
        error = None
        try:
            _, result = await mcp.call_tool(name, args)
        except ToolError as failure:
            text = str(failure)
            try:
                error = json.loads(text[text.index("{"):])
            except ValueError:
                error = {"code": "INVALID_ARGUMENTS", "message": text[:300]}
        finally:
            local_caller.reset(token)
        ms = round((time.perf_counter() - started) * 1000)
        await self.emit("tool_end", {"id": call_id, "name": name, "ok": error is None, "ms": ms,
                                     "summary": error["message"] if error else summarise(name, result)})
        if error:
            self.failed_add |= name == "add_to_cart"
            if error["code"] == "DIFFERENT_RESTAURANT":
                self.replace_with = {"dish_id": args["dish_id"], "quantity": args.get("quantity", 1)}
            raise ToolFailed(error)
        if name in MUTATIONS:
            self.cart_changed = True
            await self.emit("cart", result)
        if name == "search_restaurants":
            self.last_search = result
            self.last_query = args.get("query") or self.last_query
        return result


def summarise(name: str, r: dict) -> str:
    if name == "search_restaurants":
        text = f"{r['total_matches']} safe dishes in {len(r['restaurants'])} restaurants"
        hidden = sum(r["excluded_for_safety"].values())
        return text + (f", {hidden} hidden for safety" if hidden else "")
    if name == "get_menu":
        blocked = sum(not d["allowed"] for d in r["dishes"])
        return f"{len(r['dishes'])} dishes" + (f", {blocked} not suitable" if blocked else "")
    if name in ("add_to_cart", "update_cart_item", "view_cart"):
        return f"{r['item_count']} items, ₹{r['total']}"
    if name == "preview_order":
        return f"₹{r['cart']['total']} ready to confirm"
    if name == "get_order_history":
        return f"{len(r['orders'])} past orders"
    return f"{r['order_id']} is {r['status'].replace('_', ' ').lower()}"


def _dish(d: dict) -> dict:
    slim = {k: d[k] for k in ("id", "name", "price", "veg_type", "spice_level", "eta_minutes", "rating")}
    return {**slim, "allergens": d["allergens"]} if d["allergens"] else slim


def for_model(name: str, r: dict) -> str:
    """Trim results before they enter the prompt: fewer tokens, and no text the model does not need."""
    if name == "search_restaurants":
        r = {"restaurants": [{"id": x["id"], "name": x["name"], "cuisine": x["cuisine"], "rating": x["rating"],
                              "is_open": x["is_open"], "dishes": [_dish(d) for d in x["dishes"]]} for x in r["restaurants"]],
             "excluded_for_safety": r["excluded_for_safety"], "notes": r["notes"]}
    elif name == "get_menu":
        r = {"restaurant": r["restaurant"]["name"], "is_open": r["restaurant"]["is_open"],
             "dishes": [_dish(d) for d in r["dishes"] if d["allowed"]]}
    elif name == "get_order_history":
        r = {"usual": r["usual"], "orders": [{"order_id": o["order_id"], "restaurant": o["restaurant_name"], "status": o["status"],
                                              "total": o["total"], "items": [f"{i['quantity']}x {i['name']} ({i['dish_id']})" for i in o["items"]]}
                                             for o in r["orders"]]}
    return json.dumps(r, ensure_ascii=False, separators=(",", ":"))


def option_cards(search: dict | None, limit: int = 4) -> list[dict]:
    """Best dish of each restaurant first, then second-best ones."""
    if not search:
        return []
    cards = []
    for rank in range(4):
        for r in search["restaurants"]:
            if rank < len(r["dishes"]) and r["is_open"]:
                cards.append({**r["dishes"][rank], "restaurant_id": r["id"], "restaurant_name": r["name"]})
    unique, seen = [], set()
    for card in cards:
        if card["name"] not in seen:
            seen.add(card["name"])
            unique.append(card)
    return unique[:limit]
