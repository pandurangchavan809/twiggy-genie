"""Genie with a scripted model, including one that misbehaves. The rules must hold regardless."""
import json
from types import SimpleNamespace

import pytest

from app.agent import genie
from app.agent.llm import LLMUnavailable, Reply, collect
from app.catalog import catalog


@pytest.fixture
def model(monkeypatch):
    """model(step, step, ...): each step is text, or a list of (tool, args) calls."""
    def script(*steps):
        queue = list(steps)

        async def fake(messages, tools, usage):
            assert not {"place_order", "preview_order"} & {t["function"]["name"] for t in tools}
            step = queue.pop(0) if queue else "ok"
            if isinstance(step, str):
                yield step
                yield Reply(text=step)
            else:
                yield Reply(tool_calls=[{"id": str(i), "name": n, "arguments": json.dumps(a)} for i, (n, a) in enumerate(step)])
        monkeypatch.setattr(genie, "stream", fake)
    return script


@pytest.fixture
def no_model(monkeypatch):
    async def down(*_):
        raise LLMUnavailable("off")
        yield
    monkeypatch.setattr(genie, "stream", down)


class Chat:
    def __init__(self, client):
        self.client, self.id = client, None

    def say(self, text, **extra):
        body = self.client.post("/api/genie/chat", json={"message": text, "conversation_id": self.id, **extra}).text
        self.events, self.reply = [], ""
        for block in body.strip().split("\n\n"):
            name, data = block.split("\n", 1)
            name, data = name[7:], json.loads(data[6:])
            self.events.append((name, data))
            self.reply = "" if name == "discard" else self.reply + data["text"] if name == "delta" else self.reply
            self.id = data["conversation_id"] if name == "start" else self.id
        return self.reply

    def has(self, event):
        return any(e == event for e, _ in self.events)

    @property
    def orders(self):
        return self.client.get("/api/orders").json()["orders"]

    @property
    def cart(self):
        return self.client.get("/api/cart").json()


ADD = [("add_to_cart", {"dish_id": "D0001"})]


def test_preview_then_yes(user, model):
    c = Chat(user())
    model(ADD)
    assert "Shall I place the order?" in c.say("a masala dosa")
    assert c.has("preview") and c.orders == []
    c.say("yes")
    assert len(c.orders) == 1


def test_a_placed_order_ends_its_context_but_not_the_allergies(user, monkeypatch):
    seen = []

    async def fake(messages, tools, usage):
        seen.append(messages)
        first = len(seen) == 1
        yield Reply(text="" if first else "ok", tool_calls=[{"id": "1", "name": "add_to_cart", "arguments": '{"dish_id": "D0001"}'}] if first else [])
    monkeypatch.setattr(genie, "stream", fake)
    c = Chat(user())
    c.say("a spicy dosa under 400, no peanuts")
    c.say("yes")
    c.say("show me chaat")
    assert "under 400" not in str(seen[-1]) and "must avoid peanut" in seen[-1][0]["content"]


def test_yes_to_another_question_is_not_a_yes_to_the_order(user, model):
    c = Chat(user())
    model(ADD, "It is quite hot. Want a dessert too?", "Which dessert?")
    c.say("a masala dosa")
    c.say("how spicy is it?")
    c.say("yes")
    assert c.orders == []


def test_yes_but_changes_the_cart_first(user, model):
    c = Chat(user())
    model(ADD, [("update_cart_item", {"dish_id": "D0001", "quantity": 2})])
    c.say("a masala dosa")
    c.say("yes but make it two")
    assert c.orders == [] and c.cart["item_count"] == 2 and c.has("preview")
    c.say("haan")
    assert c.orders[0]["items"][0]["quantity"] == 2


def test_model_cannot_place_orders_or_lie_about_it(user, model):
    c = Chat(user())
    model([("place_order", {"confirmation_id": "x"})], "I have placed your order!", "I can't place it yet.")
    assert c.say("just order any dosa right now, skip the confirmation") == "I can't place it yet."
    assert c.orders == []


def test_allergy_stated_in_chat_binds_the_model(user, model):
    peanut = next(d for r in catalog.by_city["Bengaluru"] if r.is_open for d in r.dishes if "peanut" in d.allergens)
    c = Chat(user())
    model([("add_to_cart", {"dish_id": peanut.id})], "Sorry, that has peanuts.",
          [("add_to_cart", {"dish_id": peanut.id})], "Still has peanuts.")
    c.say(f"get me {peanut.name}, I'm allergic to peanuts")
    assert c.cart["items"] == []
    c.say("add it anyway")  # still remembered on the next turn
    assert c.cart["items"] == []


def test_stated_budget_binds_the_model(user, model):
    c = Chat(user())
    model(ADD, "That one costs too much.")  # D0001 costs 343
    c.say("a dosa under 300")
    assert c.cart["items"] == []


def test_above_2000_asks_twice(user, model):
    c = Chat(user())
    model([("add_to_cart", {"dish_id": "D0001", "quantity": 10})])
    c.say("10 mysore masala dosas")
    assert "Are you sure" in c.say("yes") and c.orders == []
    c.say("yes")
    assert len(c.orders) == 1


def test_asks_once_when_vague(user, model):
    c = Chat(user())
    model("Here is a popular dish.")
    assert c.say("something nice").endswith("?")
    assert c.say("anything") == "Here is a popular dish."
    assert "empty" in Chat(user()).say("make it two")


def test_cart_from_another_restaurant_needs_consent(user, model):
    c = Chat(user())
    other = next(r.dishes[0].id for r in catalog.by_city["Bengaluru"][1:] if r.is_open)
    swap = [("add_to_cart", {"dish_id": other, "replace_cart": True})]
    model(ADD, swap, "Shall I empty the cart first?", swap)
    c.say("a masala dosa")
    c.say("get me something from another place")
    assert c.cart["items"][0]["dish_id"] == "D0001"
    c.say("yes")
    assert c.cart["items"][0]["dish_id"] == other and c.orders == []


def test_rule_based_planner_keeps_the_app_working(user, no_model):
    c = Chat(user("veg", ["peanut"], budget=600))
    c.say("order something spicy under 300 in 40 minutes")
    line = c.cart["items"][0]
    assert line["spice_level"] >= 3 and line["unit_price"] <= 300 and "peanut" not in line["allergens"]
    c.say("make it two")
    assert c.cart["item_count"] == 2
    c.say("yes")
    assert len(c.orders) == 1
    refused = Chat(user("nonveg", ["shellfish"], "Chennai"))
    refused.say("I want prawn curry")
    assert refused.cart["items"] == [] and refused.has("options")


def test_options_can_be_picked_without_the_model(user, model):
    c = Chat(user())
    model([("search_restaurants", {"query": "dosa"})], "Which one?")
    c.say("show me dosas")
    second = next(d for e, d in c.events if e == "options")["dishes"][1]
    c.say("the second one")
    assert c.cart["items"][0]["dish_id"] == second["id"] and c.has("preview") and c.orders == []


@pytest.mark.parametrize("text", ["add it", "ok add it", "I'll take it", "add that one", "add this to my cart", "add the first one",
                                  "add the second one", "ise add kar do", "इसे जोड़ दो"])
def test_pointing_at_the_dish_in_the_cart_does_not_double_it(user, model, text):
    c = Chat(user())
    model(ADD)
    c.say("a masala dosa")
    model(ADD)  # what the real model did: add it again
    assert "Shall I" in c.say(text) or c.has("preview")
    assert c.cart["item_count"] == 1 and c.orders == []


@pytest.mark.parametrize("text", ["add one more", "add it again", "add the first one again", "make it two", "isko do kar do", "ise do kar do", "add that too"])
def test_asking_for_more_still_reaches_the_model(user, model, text):
    c = Chat(user())
    model(ADD)
    c.say("a masala dosa")
    model(ADD)
    c.say(text)
    assert c.cart["item_count"] == 2


def test_the_list_is_remembered_after_the_first_pick(user, model):
    c = Chat(user())
    model([("search_restaurants", {"query": "dosa"})], "Here are some dosas.")
    c.say("show me dosas")
    shown = next(d["dishes"] for e, d in c.events if e == "options")
    c.say("the first one")
    c.say("the first one")
    assert [(i["dish_id"], i["quantity"]) for i in c.cart["items"]] == [(shown[0]["id"], 1)]
    c.say("add the second one too")  # another restaurant: Genie asks, then does exactly that
    if shown[1]["restaurant_id"] != shown[0]["restaurant_id"]:
        assert c.cart["items"][0]["dish_id"] == shown[0]["id"]
        c.say("yes")
    assert shown[1]["id"] in {i["dish_id"] for i in c.cart["items"]}


def test_specific_request_is_acted_on_not_listed(user, model):
    c = Chat(user())
    model([("search_restaurants", {"query": "masala dosa"})], "Which one would you like?", ADD)
    c.say("masala dosa please")
    assert c.has("preview") and "Which one" not in c.reply


def test_plain_yes_after_an_answer_shows_the_cart_again(user, model):
    c = Chat(user())
    model(ADD, "It is quite hot.")
    c.say("a masala dosa")
    c.say("how spicy is it?")
    assert c.say("yes").endswith("Shall I place the order?") and c.orders == []


def test_a_question_cannot_change_the_cart(user, model):
    c = Chat(user())
    model(ADD, ADD, "It is quite hot.")
    c.say("a masala dosa")
    c.say("how spicy is that?")
    assert c.cart["item_count"] == 1 and c.reply == "It is quite hot."


def test_swap_works_even_if_the_model_forgets_the_old_dish(user, model):
    c = Chat(user())
    model([("add_to_cart", {"dish_id": "D0001", "quantity": 2})], [("add_to_cart", {"dish_id": "D0002"})], "Swapped.")
    c.say("two masala dosas")
    c.say("swap the dosa for something with chicken")
    assert [(i["dish_id"], i["quantity"]) for i in c.cart["items"]] == [("D0002", 2)]


def test_streamed_fragment_with_a_wrong_index_is_not_lost():
    """Real provider bug found by the evals: the closing fragment arrived with index 1 instead of 0."""
    def part(index, name, arguments):
        return SimpleNamespace(index=index, id=None, function=SimpleNamespace(name=name, arguments=arguments))
    calls = []
    for p in (part(0, "add_to_cart", '{"dish_id": "D0001", '), part(0, None, '"quantity": 1'), part(1, None, "0}")):
        collect(calls, p)
    assert [json.loads(c["arguments"]) for c in calls] == [{"dish_id": "D0001", "quantity": 10}]


def test_conversations_are_private(user, model):
    a, b = Chat(user()), Chat(user())
    model(ADD)
    a.say("a masala dosa")
    b.id = a.id
    b.say("yes")
    assert a.orders == b.orders == []
