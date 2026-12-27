"""Rule-based Genie, used when no model is reachable or the daily limit is spent.

Much less flexible than the model, but the live link keeps taking orders, with the same tools and
the same guardrails.
"""
import re

from ..catalog import catalog, tokens
from ..commerce import CUISINE_WORDS, FILLER
from ..schemas import CartResult
from .intent import quantity_from_text
from .state import ChatState
from .toolbox import Toolbox, ToolFailed

_SPICY = re.compile(r"\b(spicy|hot|teekha|tikha|chatpata)\b|तीखा", re.I)
_MILD = re.compile(r"\b(less spicy|not spicy|mild|light|halka|kam teekha)\b|हल्का", re.I)
_BROWSE = re.compile(r"\b(show|what|which|options|list|browse|dikhao|recommend|suggest)\b", re.I)


def _menu_words(text: str) -> str:
    known = catalog.vocabulary | set(CUISINE_WORDS)
    return " ".join(w for t in tokens(text) if t not in FILLER and not t.isdigit()
                    and (w := catalog.fix_typo(t)) in known)


async def plan(text: str, state: ChatState, cart: CartResult, box: Toolbox) -> str:
    """Acts through the toolbox and returns a sentence (ignored if the cart changed)."""
    lower = text.lower()
    try:
        if re.search(r"\bcancel\b", lower):
            o = await box.call("cancel_order", {})
            return f"Order {o['order_id']} is cancelled."
        if re.search(r"\b(track|status|where('s| is)|kahan)\b", lower):
            o = await box.call("track_order", {})
            return f"Order {o['order_id']} from {o['restaurant_name']} is {o['status'].replace('_', ' ').lower()}."
        if "usual" in lower or "last time" in lower:
            usual = [u for u in (await box.call("get_order_history", {}))["usual"] if u["available"]]
            if not usual:
                return "I don't have a usual for you yet. What would you like today?"
            await box.call("add_to_cart", {"dish_id": usual[0]["dish_id"], "quantity": usual[0]["last_quantity"],
                                           "replace_cart": True})
            return ""
        if cart.items:
            named = [i for i in cart.items if set(tokens(i.name)) & set(tokens(text)) - {"regular", "large", "special", "combo"}]
            target = (named or cart.items[-1:])[0]
            if re.search(r"\b(remove|delete|hata)\b", lower):
                await box.call("update_cart_item", {"dish_id": target.dish_id, "quantity": 0})
                return ""
            if re.search(r"\b(swap|replace|instead|change)\b", lower):
                spice = {"max_spice": max(target.spice_level - 1, 0)} if _MILD.search(text) or "less" in lower else {}
                await box.call("search_restaurants", {"restaurant_id": cart.restaurant_id, **spice})
                choice = next((d for r in box.last_search["restaurants"] for d in r["dishes"] if d["id"] != target.dish_id), None)
                if not choice:
                    return f"{cart.restaurant_name} has nothing milder that suits you. Shall I look elsewhere?"
                await box.call("update_cart_item", {"dish_id": target.dish_id, "quantity": 0})
                await box.call("add_to_cart", {"dish_id": choice["id"], "quantity": target.quantity})
                return ""
            wanted = quantity_from_text(text)
            if re.search(r"\b(make|double|change)\b.*\b(it|that|them)\b|kar do", lower) and wanted:
                await box.call("update_cart_item", {"dish_id": target.dish_id, "quantity": wanted})
                return ""

        filters = {"query": _menu_words(text)}
        if _MILD.search(text):
            filters["max_spice"] = 2
        elif _SPICY.search(text):
            filters["min_spice"] = 3
        if re.search(r"\bjain\b", lower):
            filters["diet"] = "jain"
        elif re.search(r"\b(veg|vegetarian)\b", lower):
            filters["veg"] = True
        result = await box.call("search_restaurants", filters)
        if not result["restaurants"]:
            reasons = ", ".join(result["excluded_for_safety"])
            if reasons:
                await box.call("search_restaurants", {k: v for k, v in filters.items() if k != "query"})
                return f"I can't offer that safely ({reasons}). These are safe for you instead:"
            return " ".join(["I couldn't find that.", *result["notes"], "Want to try another dish or a higher budget?"])
        if _BROWSE.search(text):
            return "Here are the best matches that suit your profile. Which one shall I add?"
        await box.call("add_to_cart", {"dish_id": result["restaurants"][0]["dishes"][0]["id"],
                                       "quantity": quantity_from_text(text) or 1})
        return ""
    except ToolFailed as failure:
        return failure.error["message"]
