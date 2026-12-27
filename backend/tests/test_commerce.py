import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
from sqlalchemy import update

from app.catalog import catalog
from app.commerce import add_to_cart
from app.db import SessionLocal, utcnow
from app.models import Confirmation
from app.security import authenticate


def dish(city="Bengaluru", is_open=True, **want):
    """Find a real dataset dish with these properties."""
    for r in catalog.by_city[city]:
        if r.is_open == is_open:
            for d in r.dishes:
                if all(getattr(d, k) == v if k != "contains" else v in d.allergens for k, v in want.items()):
                    return d
    raise LookupError(want)


def fill_and_preview(client, dish_id, quantity=1):
    assert client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity}).status_code == 200
    return client.post("/api/orders/preview").json()


def test_signup_login_logout(base_url):
    form = {"email": "Asha@Example.com", "password": "correct horse", "name": "Asha", "diet": "jain", "allergens": ["peanuts"], "city": "Pune"}
    r = httpx.post(f"{base_url}/api/auth/signup", json=form)
    assert r.status_code == 201 and r.json()["user"]["allergens"] == ["peanut"]
    assert httpx.post(f"{base_url}/api/auth/signup", json=form).status_code == 409
    assert httpx.post(f"{base_url}/api/auth/login", json={"email": form["email"], "password": "wrong"}).status_code == 401
    token = httpx.post(f"{base_url}/api/auth/login", json={"email": "asha@example.com", "password": "correct horse"}).json()["token"]
    head = {"Authorization": f"Bearer {token}"}
    assert httpx.get(f"{base_url}/api/me", headers=head).json()["diet"] == "jain"
    httpx.post(f"{base_url}/api/auth/logout", headers=head)
    assert httpx.get(f"{base_url}/api/me", headers=head).status_code == 401


def test_every_search_result_obeys_filters_and_profile(user):
    c = user("veg", ["dairy"])
    r = c.get("/api/restaurants", params={"max_price": 300, "max_eta_minutes": 45, "min_spice": 2, "min_rating": 3.5}).json()
    dishes = [d for x in r["restaurants"] for d in x["dishes"]]
    assert dishes
    for d in dishes:
        assert d["price"] <= 300 and d["eta_minutes"] <= 45 and d["spice_level"] >= 2 and d["rating"] >= 3.5
        assert d["veg_type"] == "veg" and "dairy" not in d["allergens"]
    for x in r["restaurants"]:
        assert x["is_open"]
        assert all(d["eta_minutes"] == d["prep_minutes"] + x["travel_minutes"] for d in x["dishes"])


def test_search_explains_what_it_hid_and_fixes_typos(user):
    r = user("nonveg", ["shellfish"], "Chennai").get("/api/restaurants", params={"query": "prawn curry"}).json()
    assert r["restaurants"] == [] and r["excluded_for_safety"]["contains shellfish"] > 0
    r = user(city="Mumbai").get("/api/restaurants", params={"query": "panneer biriyani"}).json()
    assert all("Paneer Biryani" in d["name"] for x in r["restaurants"] for d in x["dishes"]) and r["restaurants"]
    # Bengaluru has places called "Biryani ..." but no biryani: say so, offer paneer, never a random dish.
    r = user().get("/api/restaurants", params={"query": "paneer biryani"}).json()
    assert "No paneer biryani in Bengaluru" in r["notes"][0]
    assert all("Paneer" in d["name"] for x in r["restaurants"] for d in x["dishes"])
    r = user().get("/api/restaurants", params={"query": "pizza"}).json()
    assert r["restaurants"] == [] and "pizza" in r["notes"][0]


def test_several_dishes_come_from_one_restaurant(user):
    r = user(city="Mumbai").get("/api/restaurants", params={"query": "chicken biryani, paneer biryani"}).json()
    for place in r["restaurants"]:
        names = " ".join(d["name"] for d in place["dishes"])
        assert "Chicken Biryani" in names and "Paneer Biryani" in names
    assert r["restaurants"]


def test_guardrails_hold_on_direct_cart_calls(user):
    for profile, target, code in [(("nonveg", ["peanut"]), dish(contains="peanut"), "ALLERGEN_CONFLICT"),
                                  (("veg", []), dish(veg_type="egg"), "DIET_CONFLICT"),
                                  (("eggetarian", []), dish(veg_type="nonveg"), "DIET_CONFLICT"),
                                  (("jain", []), dish(veg_type="veg", jain_friendly=False), "DIET_CONFLICT"),
                                  (("nonveg", []), dish(is_open=False), "RESTAURANT_CLOSED"),
                                  (("nonveg", []), dish(city="Pune"), "OUT_OF_AREA")]:
        c = user(*profile)
        r = c.post("/api/cart/items", json={"dish_id": target.id})
        assert r.json()["code"] == code
        assert c.get("/api/cart").json()["items"] == []


def test_profile_change_after_adding_blocks_the_order(user):
    c = user()
    d = dish(veg_type="nonveg")
    c.post("/api/cart/items", json={"dish_id": d.id})
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    c.put("/api/me", json={"diet": "veg", "city": "Bengaluru"})
    assert c.post("/api/orders", json={"confirmation_id": cid}).json()["code"] == "DIET_CONFLICT"
    assert c.post("/api/orders/preview").json()["code"] == "DIET_CONFLICT"


def test_confirmation_id_rules(user):
    a, b = user(), user()
    d = dish(veg_type="veg")
    p = fill_and_preview(a, d.id)
    cid = p["confirmation_id"]
    assert p["cart"]["total"] == d.price
    assert a.post("/api/orders", json={"confirmation_id": "cnf_made_up"}).json()["code"] == "INVALID_CONFIRMATION"
    assert b.post("/api/orders", json={"confirmation_id": cid}).json()["code"] == "INVALID_CONFIRMATION"  # another user's id
    a.put(f"/api/cart/items/{d.id}", json={"quantity": 2})
    assert a.post("/api/orders", json={"confirmation_id": cid}).json()["code"] == "CART_CHANGED"
    cid = a.post("/api/orders/preview").json()["confirmation_id"]
    with SessionLocal() as db:
        db.execute(update(Confirmation).where(Confirmation.id == cid).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()
    assert a.post("/api/orders", json={"confirmation_id": cid}).json()["code"] == "CONFIRMATION_EXPIRED"
    cid = a.post("/api/orders/preview").json()["confirmation_id"]
    order = a.post("/api/orders", json={"confirmation_id": cid}).json()
    assert order["status"] == "PLACED" and order["total"] == 2 * d.price
    assert a.post("/api/orders", json={"confirmation_id": cid}).json()["code"] == "CONFIRMATION_USED"
    assert b.get(f"/api/orders/{order['order_id']}").status_code == 404
    assert b.post(f"/api/orders/{order['order_id']}/cancel").status_code == 404


def test_double_click_places_one_order(user):
    c = user()
    cid = fill_and_preview(c, dish(veg_type="veg").id)["confirmation_id"]
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda _: c.post("/api/orders", json={"confirmation_id": cid}).status_code, range(6)))
    assert codes.count(200) == 1
    assert len(c.get("/api/orders").json()["orders"]) == 1


def test_above_2000_needs_a_second_yes(user):
    c = user()
    p = fill_and_preview(c, dish(veg_type="veg").id, 20)
    assert p["cart"]["total"] > 2000 and p["requires_second_confirmation"] and p["cart"]["over_budget"]
    first = c.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}).json()
    assert first["code"] == "SECOND_CONFIRMATION_REQUIRED"
    assert c.get("/api/orders").json()["orders"] == []
    assert c.post("/api/orders", json={"confirmation_id": first["second_confirmation_id"]}).json()["status"] == "PLACED"


def test_one_restaurant_per_cart(user):
    c = user()
    first, second = [r.dishes[0].id for r in catalog.by_city["Bengaluru"] if r.is_open][:2]
    c.post("/api/cart/items", json={"dish_id": first})
    assert c.post("/api/cart/items", json={"dish_id": second}).json()["code"] == "DIFFERENT_RESTAURANT"
    assert c.post("/api/cart/items", json={"dish_id": second, "replace_cart": True}).json()["item_count"] == 1


def test_swap_is_one_step(user):
    c = user()
    old, new = catalog.restaurants["R001"].dishes[0], catalog.restaurants["R001"].dishes[1]
    c.post("/api/cart/items", json={"dish_id": old.id, "quantity": 2})
    caller = authenticate(c.token)
    cart = add_to_cart(caller, new.id, 2, replaces_dish_id=old.id)
    assert [(i.dish_id, i.quantity) for i in cart.items] == [(new.id, 2)]


def test_lifecycle_and_cancel(user):
    c = user()
    d = dish(veg_type="veg")
    first = c.post("/api/orders", json={"confirmation_id": fill_and_preview(c, d.id)["confirmation_id"]}).json()["order_id"]
    assert c.post(f"/api/orders/{first}/cancel").json()["status"] == "CANCELLED"
    second = c.post("/api/orders", json={"confirmation_id": fill_and_preview(c, d.id)["confirmation_id"]}).json()["order_id"]
    time.sleep(3.6)
    order = c.get(f"/api/orders/{second}").json()
    assert [h["status"] for h in order["history"]] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert c.post(f"/api/orders/{second}/cancel").json()["code"] == "CANNOT_CANCEL"
    assert c.get(f"/api/orders/{first}").json()["status"] == "CANCELLED"
    assert c.get("/api/orders").json()["usual"][0]["dish_id"] == d.id


def test_live_events_push_every_status(user):
    c = user()
    cid = fill_and_preview(c, dish(veg_type="veg").id)["confirmation_id"]
    seen = []
    with c.stream("GET", "/api/events") as stream:
        for line in stream.iter_lines():
            if line == "event: ready":
                c.post("/api/orders", json={"confirmation_id": cid})
            if '"history"' in line:
                seen.append(line.split('"status": "')[1].split('"')[0])
                if seen[-1] == "DELIVERED":
                    break
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_group_order(user, base_url):
    host = user("veg", [])
    veg_dish = next(d for r in catalog.by_city["Bengaluru"] if r.is_open and r.cuisine == "Street Food" for d in r.dishes if d.name.startswith("Pani Puri"))
    menu = catalog.restaurants[veg_dish.restaurant_id].dishes
    host.post("/api/cart/items", json={"dish_id": veg_dish.id})
    code = host.post("/api/groups", json={}).json()["code"]
    assert httpx.get(f"{base_url}/api/groups/{code}").json()["is_open"]

    def join(**kw):
        return {"Authorization": "Bearer " + httpx.post(f"{base_url}/api/groups/{code}/join", json=kw).json()["token"]}
    ravi = join(name="Ravi", diet="nonveg")
    meera = join(name="Meera", diet="nonveg", allergens=["peanut"])
    chicken = next(d for d in menu if d.veg_type == "nonveg")
    peanut = next(d for d in menu if "peanut" in d.allergens)
    put = lambda who, d: httpx.put(f"{base_url}/api/groups/{code}/items", headers=who, json={"dish_id": d.id, "quantity": 1}).json()
    assert put(ravi, chicken)["items"][-1]["added_by"] == "Ravi"          # diet is per eater
    assert put(ravi, peanut)["code"] == "ALLERGEN_CONFLICT"                # Meera's allergy protects the shared table
    assert httpx.get(f"{base_url}/api/orders", headers=ravi).status_code == 403
    assert httpx.post(f"{base_url}/mcp", headers=ravi, json={}).status_code == 403
    cid = host.post("/api/orders/preview").json()["confirmation_id"]
    assert host.post("/api/orders", json={"confirmation_id": cid}).json()["status"] == "PLACED"
    assert put(ravi, chicken)["code"] == "GROUP_CLOSED"
