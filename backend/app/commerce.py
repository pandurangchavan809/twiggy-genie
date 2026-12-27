"""Every business operation: search, menu, cart, preview, place, track, cancel.

REST routes, MCP tools and Genie all call these functions, so there is one place where a rule can
be right or wrong. Functions are synchronous and run in worker threads.
"""
import hashlib
import json
import secrets
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update

from . import models
from .catalog import DishInfo, RestaurantInfo, catalog, tokens
from .config import get_settings
from .db import SessionLocal, utcnow
from .errors import TwiggyError
from .events import hub
from .geo import AREAS, distance_km, normalise_city, travel_minutes
from .guardrails import DIETS, Constraints, normalise_allergens, violation
from .schemas import (CartLine, CartResult, DishOut, HistoryResult, MenuResult, OrderResult, PreviewResult,
                      RestaurantOut, RestaurantWithDishes, SearchResult, StatusEvent, UsualDish)
from .security import Caller
from .simulator import advance, first_transition, simulator

MAX_QUANTITY = 50


# --- Search and menu --------------------------------------------------------------------------

# Words that carry no search meaning; anything else must match a dish, cuisine or restaurant.
FILLER = set("""a an the some something anything food foods dish dishes meal order get me i want need please with and or for
of in to my from near nearby good nice best tasty lunch dinner breakfast snack eat hungry spicy mild hot cheap light veg
vegetarian nonveg jain under below less than rs rupees restaurant restaurants place free curry item options special
regular large combo""".split())
CUISINE_WORDS = {
    "dessert": "Desserts", "sweet": "Desserts", "mithai": "Desserts", "meetha": "Desserts", "healthy": "Healthy",
    "salad": "Healthy", "diet": "Healthy", "chinese": "Chinese", "indochinese": "Chinese", "chaat": "Street Food",
    "street": "Street Food", "seafood": "Seafood", "coastal": "Seafood", "biryani": "Biryani", "tandoori": "North Indian",
}


def _travel(caller: Caller, r: RestaurantInfo) -> tuple[float, int]:
    km = distance_km(caller.lat, caller.lng, r.lat, r.lng)
    return round(km, 1), travel_minutes(km)


def _dish_out(d: DishInfo, travel: int, rules: Constraints) -> DishOut:
    problem = violation(d, rules)
    return DishOut(id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
                   spice_level=d.spice_level, allergens=list(d.allergens), rating=d.rating, prep_minutes=d.prep_minutes,
                   eta_minutes=d.prep_minutes + travel, allowed=problem is None,
                   blocked_reason=problem[1] if problem else None)


def _restaurant_fields(r: RestaurantInfo, km: float, travel: int) -> dict:
    return dict(id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, description=r.description, rating=r.rating,
                price_band=r.price_band, open_hours=r.open_hours, is_open=r.is_open, distance_km=km,
                travel_minutes=travel, seller_text_blocked=r.seller_text_blocked)


def _match_cuisine(value: str) -> str | None:
    wanted = value.strip().lower()
    for c in catalog.cuisines:
        if wanted and (wanted in c.lower() or c.lower() in wanted):
            return c
    return next((CUISINE_WORDS[t] for t in tokens(value) if t in CUISINE_WORDS), None)


def search(caller: Caller, query: str = "", cuisine: str = "", city: str = "", veg: bool | None = None,
           diet: str | None = None, exclude_allergens: list[str] | None = None, max_price: int | None = None,
           min_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
           max_spice: int | None = None, restaurant_id: str | None = None, include_closed: bool = False,
           limit: int = 5) -> SearchResult:
    dishes_wanted = [part for part in query.split(",") if part.strip()]
    if len(dishes_wanted) > 1:
        shared = dict(cuisine=cuisine, city=city, veg=veg, diet=diet, exclude_allergens=exclude_allergens, max_price=max_price,
                      min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
                      restaurant_id=restaurant_id, include_closed=include_closed)
        return _search_together([search(caller, query=part, **shared, limit=20) for part in dishes_wanted[:5]], limit)
    target_city = normalise_city(city) if city else caller.city
    if not target_city:
        raise TwiggyError("UNKNOWN_CITY", f"Twiggy delivers in {', '.join(AREAS)}.")
    notes: list[str] = []
    extra, unknown = normalise_allergens(exclude_allergens or [])
    unknown = sorted(set(unknown) | set(caller.unverifiable_allergens))
    if unknown:
        notes.append(f"Twiggy has no data on: {', '.join(unknown)}. Safety for these cannot be verified.")
    if diet and diet not in DIETS:
        raise TwiggyError("INVALID_DIET", f"diet must be one of {', '.join(DIETS)}.")
    rules = caller.rules.tighten(Constraints(diet or "nonveg", frozenset(extra)))
    if target_city != caller.city:
        notes.append(f"The delivery address is in {caller.city}; these restaurants cannot deliver there.")

    wanted_cuisine = _match_cuisine(cuisine) if cuisine else None
    if cuisine and not wanted_cuisine:
        query = f"{query} {cuisine}"
    terms = [catalog.fix_typo(t) for t in tokens(query) if t not in FILLER]
    terms = [t for t in terms if t not in FILLER]
    unknown_terms = [t for t in terms if t not in catalog.vocabulary and t not in CUISINE_WORDS]
    if unknown_terms:
        notes.append(f"Nothing on Twiggy matches: {', '.join(unknown_terms[:4])}.")
        terms = [t for t in terms if t not in unknown_terms]
        if not terms and not wanted_cuisine:
            return SearchResult(restaurants=[], total_matches=0, excluded_for_safety={}, notes=notes)

    found: list[tuple[float, RestaurantInfo, float, int, list[tuple[float, DishInfo]]]] = []
    excluded: Counter[str] = Counter()
    closed: list[str] = []

    # "paneer biryani" names a dish, so a place called Biryani Hub is no match for it. Words that are
    # not a dish together ("spice house", "chinese") may also match the restaurant or its cuisine.
    names_a_dish = bool(terms) and any(set(terms) <= d.words for d in catalog.dishes.values())

    def scan(match_all: bool) -> None:
        for r in catalog.by_city.get(target_city, []):
            if restaurant_id and r.id != restaurant_id.strip().upper():
                continue
            if wanted_cuisine and r.cuisine != wanted_cuisine:
                continue
            place_words = set(tokens(r.name)) | set(tokens(r.cuisine))
            place_words |= {w for w, c in CUISINE_WORDS.items() if c == r.cuisine}
            km, travel = _travel(caller, r)
            hits: list[tuple[float, DishInfo]] = []
            for d in r.dishes:
                matched = sum(t in d.words or (not names_a_dish and t in place_words) for t in terms)
                if terms and (matched < len(terms) if match_all else matched == 0):
                    continue
                eta = d.prep_minutes + travel
                if ((veg and d.veg_type != "veg") or (max_price is not None and d.price > max_price)
                        or (min_rating is not None and d.rating < min_rating)
                        or (max_eta_minutes is not None and eta > max_eta_minutes)
                        or (min_spice is not None and d.spice_level < min_spice)
                        or (max_spice is not None and d.spice_level > max_spice)):
                    continue
                problem = violation(d, rules)
                if problem:
                    clash = sorted(set(d.allergens) & rules.allergens)
                    excluded[f"contains {clash[0]}" if clash else f"not {rules.diet}"] += 1
                    continue
                # Better food first, then faster and cheaper. Anything over the usual budget sinks.
                score = 3 * matched + 1.2 * d.rating + 0.6 * r.rating - eta / 25 - d.price / 400
                hits.append((score - (4 if d.price > caller.budget else 0), d))
            if not hits:
                continue
            if not r.is_open and not include_closed:
                closed.append(r.name)
                continue
            hits.sort(key=lambda h: -h[0])
            found.append((hits[0][0], r, km, travel, hits))

    scan(match_all=True)
    if not found and not closed and not excluded:
        if names_a_dish:
            notes.append(f"No {' '.join(terms)} in {target_city} within these limits.")
        if len(terms) > 1:
            scan(match_all=False)
            if found:
                notes.append("These are only the closest dishes, not what was asked for. Tell the user and let them choose.")
    if closed:
        notes.append(f"Closed right now: {', '.join(sorted(closed)[:4])}.")

    found.sort(key=lambda f: (not f[1].is_open, -f[0]))
    limit = max(1, min(limit, 20))
    restaurants = [
        RestaurantWithDishes(**_restaurant_fields(r, km, travel),
                             dishes=[_dish_out(d, travel, rules) for _, d in _distinct(hits)[:4]])
        for _, r, km, travel, hits in found[:limit]]
    return SearchResult(restaurants=restaurants, total_matches=sum(len(f[4]) for f in found),
                        excluded_for_safety=dict(excluded), notes=notes)


def _search_together(results: list[SearchResult], limit: int) -> SearchResult:
    """One order comes from one restaurant, so for several dishes find the places that have them all."""
    menus = [{r.id: r for r in result.restaurants} for result in results]
    notes = list(dict.fromkeys(n for result in results for n in result.notes))
    together = [r.model_copy(update={"dishes": [d for m in menus for d in m[r.id].dishes[:2]]})
                for r in results[0].restaurants if all(r.id in m for m in menus)]
    if not together:
        notes.append("No single restaurant has all of these. Tell the user, and ask which dish matters most.")
        together = [r for result in results for r in result.restaurants[:2]]
    excluded = sum((Counter(result.excluded_for_safety) for result in results), Counter())
    return SearchResult(restaurants=together[:limit], total_matches=sum(len(r.dishes) for r in together),
                        excluded_for_safety=dict(excluded), notes=notes)


def _distinct(hits: list[tuple[float, DishInfo]]) -> list[tuple[float, DishInfo]]:
    """The dataset repeats dish names inside a restaurant; show the best of each."""
    seen: set[str] = set()
    return [h for h in hits if not (h[1].name in seen or seen.add(h[1].name))]


def _restaurant(restaurant_id: str) -> RestaurantInfo:
    r = catalog.restaurants.get(restaurant_id.strip().upper())
    if not r:
        raise TwiggyError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id[:20]}.", 404)
    return r


def menu(caller: Caller, restaurant_id: str) -> MenuResult:
    r = _restaurant(restaurant_id)
    km, travel = _travel(caller, r)
    return MenuResult(restaurant=RestaurantOut(**_restaurant_fields(r, km, travel)),
                      dishes=[_dish_out(d, travel, caller.rules) for d in r.dishes])


# --- Cart -------------------------------------------------------------------------------------

def _lock_user(db, user_id: str) -> None:
    """Row lock: two simultaneous requests for one user run one after the other."""
    db.execute(select(models.User.id).where(models.User.id == user_id).with_for_update())


def _lines(db, user_id: str) -> list[models.CartItem]:
    return list(db.scalars(select(models.CartItem).where(models.CartItem.user_id == user_id).order_by(models.CartItem.id)))


def _friends(db, caller: Caller, lines) -> dict[str, models.User]:
    ids = {l.added_by for l in lines} - {caller.user_id}
    return {u.id: u for u in db.scalars(select(models.User).where(models.User.id.in_(ids)))} if ids else {}


def _build_cart(caller: Caller, lines, friends: dict[str, models.User]) -> CartResult:
    items = []
    for l in lines:
        d = catalog.dishes[l.dish_id]
        friend = friends.get(l.added_by)
        items.append(CartLine(dish_id=d.id, name=d.name, quantity=l.quantity, unit_price=d.price,
                              line_total=d.price * l.quantity, veg_type=d.veg_type, spice_level=d.spice_level,
                              allergens=list(d.allergens), added_by=friend.name if friend else None))
    r = catalog.restaurants[catalog.dishes[lines[0].dish_id].restaurant_id] if lines else None
    total = sum(i.line_total for i in items)
    eta = max(catalog.dishes[i.dish_id].prep_minutes for i in items) + _travel(caller, r)[1] if r else None
    return CartResult(restaurant_id=r.id if r else None, restaurant_name=r.name if r else None, items=items,
                      item_count=sum(i.quantity for i in items), total=total, eta_minutes=eta,
                      budget=caller.budget, over_budget=total > caller.budget)


def view_cart(caller: Caller) -> CartResult:
    with SessionLocal() as db:
        lines = _lines(db, caller.user_id)
        return _build_cart(caller, lines, _friends(db, caller, lines))


def _check_can_order(caller: Caller, d: DishInfo) -> RestaurantInfo:
    r = catalog.restaurants[d.restaurant_id]
    if not r.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.", 409)
    if r.city != caller.city:
        raise TwiggyError("OUT_OF_AREA", f"{r.name} is in {r.city} but the delivery address is in {caller.city}.")
    problem = violation(d, caller.rules)
    if problem:
        raise TwiggyError(*problem, 422, dish_id=d.id)
    return r


def _dish(dish_id: str) -> DishInfo:
    d = catalog.dishes.get(dish_id.strip().upper())
    if not d:
        raise TwiggyError("DISH_NOT_FOUND", f"No dish with id {dish_id[:20]}.", 404)
    return d


def add_to_cart(caller: Caller, dish_id: str, quantity: int = 1, replace_cart: bool = False,
                max_total: int | None = None, replaces_dish_id: str | None = None, owner: Caller | None = None) -> CartResult:
    """replaces_dish_id makes a swap one step, so it can never leave both dishes in the cart.
    owner is the host when a friend adds to a group order; otherwise people fill their own cart."""
    owner = owner or caller
    d = _dish(dish_id)
    if not 1 <= quantity <= MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"Quantity must be between 1 and {MAX_QUANTITY}.")
    r = _check_can_order(caller, d)
    with SessionLocal() as db:
        _lock_user(db, owner.user_id)
        lines = _lines(db, owner.user_id)
        current = catalog.dishes[lines[0].dish_id].restaurant_id if lines else None
        if current and current != r.id:
            if not replace_cart:
                raise TwiggyError("DIFFERENT_RESTAURANT",
                                  f"The cart already has food from {catalog.restaurants[current].name}. One order comes from one "
                                  "restaurant. Ask the user, then retry with replace_cart=true to start over.", 409)
            for l in lines:
                db.delete(l)
            db.flush()
            lines = []
        old_id = (replaces_dish_id or "").strip().upper()
        if old_id and old_id != d.id:
            for l in [l for l in lines if l.dish_id == old_id and l.added_by == caller.user_id]:
                db.delete(l)
                lines.remove(l)
        line = next((l for l in lines if l.dish_id == d.id and l.added_by == caller.user_id), None)
        new_quantity = quantity + (line.quantity if line else 0)
        if new_quantity > MAX_QUANTITY:
            raise TwiggyError("INVALID_QUANTITY", f"At most {MAX_QUANTITY} of one dish.")
        total = sum(catalog.dishes[l.dish_id].price * l.quantity for l in lines) + d.price * quantity
        if max_total is not None and total > max_total:
            raise TwiggyError("OVER_STATED_BUDGET", f"That makes the cart Rs {total}, above the Rs {max_total} limit "
                              "the user gave. Pick something cheaper or ask.", 422, total=total)
        if line:
            line.quantity = new_quantity
        else:
            line = models.CartItem(user_id=owner.user_id, dish_id=d.id, quantity=quantity, added_by=caller.user_id)
            db.add(line)
            lines.append(line)
        db.commit()
        cart = _build_cart(owner, lines, _friends(db, owner, lines))
    _announce_cart(owner.user_id, cart)
    return cart


def update_cart_item(caller: Caller, dish_id: str, quantity: int, owner: Caller | None = None) -> CartResult:
    """Set an exact quantity; 0 removes the dish. A friend can only touch their own lines."""
    owner = owner or caller
    d = _dish(dish_id)
    if not 0 <= quantity <= MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"Quantity must be between 0 and {MAX_QUANTITY}.")
    with SessionLocal() as db:
        _lock_user(db, owner.user_id)
        lines = _lines(db, owner.user_id)
        mine = [l for l in lines if l.dish_id == d.id and (owner is caller or l.added_by == caller.user_id)]
        if not mine:
            raise TwiggyError("NOT_IN_CART", f"{d.name} is not in the cart.", 404)
        if quantity:
            _check_can_order(caller, d)
            target = next((l for l in mine if l.added_by == caller.user_id), mine[0])
            target.quantity = quantity
        else:
            for l in mine:
                db.delete(l)
            lines = [l for l in lines if l not in mine]
        db.commit()
        cart = _build_cart(owner, lines, _friends(db, owner, lines))
    _announce_cart(owner.user_id, cart)
    return cart


def clear_cart(caller: Caller) -> CartResult:
    with SessionLocal() as db:
        db.execute(delete(models.CartItem).where(models.CartItem.user_id == caller.user_id))
        db.commit()
    cart = _build_cart(caller, [], {})
    _announce_cart(caller.user_id, cart)
    return cart


def _announce_cart(user_id: str, cart: CartResult) -> None:
    hub.publish(f"user:{user_id}", "cart", cart.model_dump())
    hub.publish(f"cart:{user_id}", "cart", cart.model_dump())  # friends in a group order see only this


# --- Preview and place ------------------------------------------------------------------------

def _cart_hash(caller: Caller, lines) -> str:
    """Fingerprint of exactly what the user was shown: dishes, quantities, prices and address."""
    content = sorted([l.dish_id, l.quantity, l.added_by, catalog.dishes[l.dish_id].price] for l in lines)
    return hashlib.sha256(json.dumps([content, caller.delivery_address, caller.lat, caller.lng]).encode()).hexdigest()


def _recheck_cart(caller: Caller, lines, friends: dict[str, models.User]) -> None:
    """Diet is per eater. Allergens are pooled: in a group, food gets shared."""
    if not lines:
        raise TwiggyError("CART_EMPTY", "The cart is empty.")
    rules = {uid: Constraints(u.diet, frozenset(normalise_allergens(u.allergens)[0])) for uid, u in friends.items()}
    everyone = frozenset().union(caller.rules.allergens, *(r.allergens for r in rules.values()))
    for l in lines:
        eater = rules.get(l.added_by, caller.rules)
        d = catalog.dishes[l.dish_id]
        if not catalog.restaurants[d.restaurant_id].is_open:
            raise TwiggyError("RESTAURANT_CLOSED", f"{catalog.restaurants[d.restaurant_id].name} is closed.", 409)
        if catalog.restaurants[d.restaurant_id].city != caller.city:
            raise TwiggyError("OUT_OF_AREA", f"The cart is from another city than {caller.city}. Empty it first.")
        problem = violation(d, Constraints(eater.diet, everyone))
        if problem:
            raise TwiggyError(problem[0], problem[1] + " Remove it to continue.", 422, dish_id=d.id)


def _new_confirmation(db, caller: Caller, cart_hash: str, total: int, step: int) -> str:
    cid = "cnf_" + secrets.token_urlsafe(20)
    db.add(models.Confirmation(id=cid, user_id=caller.user_id, cart_hash=cart_hash, total=total, step=step,
                               expires_at=utcnow() + timedelta(seconds=get_settings().confirmation_ttl_seconds)))
    return cid


def preview_order(caller: Caller) -> PreviewResult:
    settings = get_settings()
    with SessionLocal() as db:
        lines = _lines(db, caller.user_id)
        friends = _friends(db, caller, lines)
        _recheck_cart(caller, lines, friends)
        cart = _build_cart(caller, lines, friends)
        # Only the newest preview can be used.
        db.execute(delete(models.Confirmation).where(models.Confirmation.user_id == caller.user_id))
        cid = _new_confirmation(db, caller, _cart_hash(caller, lines), cart.total, step=1)
        db.commit()
    big = cart.total > settings.high_value_limit
    warnings = []
    if big:
        warnings.append(f"Total is above Rs {settings.high_value_limit}: the user must confirm twice.")
    if cart.over_budget:
        warnings.append(f"Total Rs {cart.total} is over the user's budget of Rs {cart.budget}. Tell them.")
    if caller.unverifiable_allergens:
        warnings.append(f"Cannot verify: {', '.join(caller.unverifiable_allergens)}.")
    return PreviewResult(confirmation_id=cid, expires_in_seconds=settings.confirmation_ttl_seconds, cart=cart,
                         delivery_address=caller.delivery_address, requires_second_confirmation=big, warnings=warnings,
                         message="Show this cart to the user and wait for an explicit yes. Do not call place_order before that.")


def place_order(caller: Caller, confirmation_id: str) -> OrderResult:
    """The only way an order is ever created."""
    limit = get_settings().high_value_limit
    now = utcnow()
    with SessionLocal() as db:
        _lock_user(db, caller.user_id)
        c = db.get(models.Confirmation, confirmation_id or "")
        if not c or c.user_id != caller.user_id:
            raise TwiggyError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order first.", 409)
        if c.used_at:
            raise TwiggyError("CONFIRMATION_USED", "This confirmation id was already used. Preview again.", 409)
        if c.expires_at <= now:
            raise TwiggyError("CONFIRMATION_EXPIRED", "This confirmation id has expired. Preview again.", 409)
        lines = _lines(db, caller.user_id)
        friends = _friends(db, caller, lines)
        if _cart_hash(caller, lines) != c.cart_hash:
            raise TwiggyError("CART_CHANGED", "The cart or address changed after the preview. Preview again.", 409)
        _recheck_cart(caller, lines, friends)

        # Consume the id in one atomic statement, so a double click cannot place two orders.
        claimed = db.execute(update(models.Confirmation).values(used_at=now)
                             .where(models.Confirmation.id == c.id, models.Confirmation.used_at.is_(None)))
        if claimed.rowcount != 1:
            raise TwiggyError("CONFIRMATION_USED", "This confirmation id was already used. Preview again.", 409)

        cart = _build_cart(caller, lines, friends)
        if cart.total > limit and c.step == 1:
            second = _new_confirmation(db, caller, c.cart_hash, cart.total, step=2)
            db.commit()
            raise TwiggyError("SECOND_CONFIRMATION_REQUIRED",
                              f"NOT placed. Rs {cart.total} is above Rs {limit}, so ask the user again. Only after a second "
                              "yes, call place_order with second_confirmation_id.", 409,
                              second_confirmation_id=second, total=cart.total)

        order = models.Order(id="ORD" + secrets.token_hex(4).upper(), user_id=caller.user_id,
                             restaurant_id=cart.restaurant_id, items=[i.model_dump() for i in cart.items],
                             total=cart.total, address=caller.delivery_address, eta_minutes=cart.eta_minutes,
                             status="PLACED", history=[{"status": "PLACED", "at": _iso(now)}], created_at=now,
                             next_transition_at=first_transition(now))
        db.add(order)
        db.execute(delete(models.CartItem).where(models.CartItem.user_id == caller.user_id))
        db.execute(update(models.GroupOrder).values(is_open=False).where(models.GroupOrder.host_id == caller.user_id))
        db.commit()
        result = order_out(order)
    simulator.watch(order.id, order.next_transition_at)
    _announce_cart(caller.user_id, _build_cart(caller, [], {}))
    hub.publish(f"user:{caller.user_id}", "order", result.model_dump())
    return result


# --- Orders -----------------------------------------------------------------------------------

def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds") + "Z"


def order_out(o: models.Order) -> OrderResult:
    return OrderResult(order_id=o.id, status=o.status, restaurant_id=o.restaurant_id,
                       restaurant_name=catalog.restaurants[o.restaurant_id].name, items=[CartLine(**i) for i in o.items],
                       total=o.total, delivery_address=o.address, eta_minutes=o.eta_minutes, placed_at=_iso(o.created_at),
                       can_cancel=o.status in ("PLACED", "ACCEPTED"), history=[StatusEvent(**h) for h in o.history])


def _own_order(db, caller: Caller, order_id: str | None) -> models.Order:
    mine = select(models.Order).where(models.Order.user_id == caller.user_id)
    o = db.scalar(mine.where(models.Order.id == order_id.strip().upper()) if order_id
                  else mine.order_by(models.Order.created_at.desc()).limit(1))
    if not o:
        raise TwiggyError("ORDER_NOT_FOUND", "No such order for this user.", 404)
    if advance(o, utcnow()):  # never report a stale status, even if the ticker is behind
        db.commit()
    return o


def track_order(caller: Caller, order_id: str | None = None) -> OrderResult:
    with SessionLocal() as db:
        return order_out(_own_order(db, caller, order_id))


def cancel_order(caller: Caller, order_id: str | None = None) -> OrderResult:
    with SessionLocal() as db:
        o = _own_order(db, caller, order_id)
        # Conditional update: loses cleanly if the simulator moves the order at the same moment.
        now = utcnow()
        history = [*o.history, {"status": "CANCELLED", "at": _iso(now)}]
        done = db.execute(update(models.Order).values(status="CANCELLED", history=history, next_transition_at=None)
                          .where(models.Order.id == o.id, models.Order.status.in_(("PLACED", "ACCEPTED"))))
        if done.rowcount != 1:
            raise TwiggyError("CANNOT_CANCEL", f"Order {o.id} is {o.status.replace('_', ' ').lower()} and can no longer "
                              "be cancelled.", 409, order_status=o.status)
        db.commit()
        db.refresh(o)
        result = order_out(o)
    hub.publish(f"user:{caller.user_id}", "order", result.model_dump())
    return result


def order_history(caller: Caller, restaurant: str = "", limit: int = 5) -> HistoryResult:
    """Past orders and the dishes this user keeps going back to ("the usual")."""
    with SessionLocal() as db:
        orders = list(db.scalars(select(models.Order).where(models.Order.user_id == caller.user_id)
                                 .order_by(models.Order.created_at.desc()).limit(50)))
    if restaurant:
        wanted = set(tokens(restaurant))
        orders = [o for o in orders if wanted <= set(tokens(catalog.restaurants[o.restaurant_id].name))]
    counts: Counter[str] = Counter()
    last_quantity: dict[str, int] = {}
    for o in orders:
        if o.status == "CANCELLED":
            continue
        for item in o.items:
            if not item.get("added_by"):
                counts[item["dish_id"]] += 1
                last_quantity.setdefault(item["dish_id"], item["quantity"])
    usual = []
    for dish_id, times in counts.most_common(5):
        d = catalog.dishes[dish_id]
        r = catalog.restaurants[d.restaurant_id]
        usual.append(UsualDish(dish_id=d.id, name=d.name, restaurant_id=r.id, restaurant_name=r.name, times_ordered=times,
                               last_quantity=last_quantity[dish_id], price=d.price,
                               available=r.is_open and r.city == caller.city and violation(d, caller.rules) is None))
    return HistoryResult(orders=[order_out(o) for o in orders[:max(1, min(limit, 20))]], usual=usual)
