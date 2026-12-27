"""Group orders: friends open a link, pick a name and diet, and add dishes to the host's cart.

Each friend is a guest user with their own rules. Only the host can preview, pay for or place.
"""
import asyncio
import secrets
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import commerce
from ..catalog import catalog
from ..db import SessionLocal, utcnow
from ..errors import TwiggyError
from ..guardrails import Constraints, normalise_allergens
from ..models import GroupMember, GroupOrder
from ..models import User as UserRow
from ..schemas import CartResult
from ..security import Caller, caller_from_user, issue_token, limiter
from .auth import Allergen
from .deps import AnyUser, User, client_ip
from .genie import event_stream

router = APIRouter(prefix="/api/groups", tags=["group orders"])
MAX_FRIENDS = 15


class Create(BaseModel):
    restaurant_id: str | None = Field(None, max_length=20, description="Defaults to the restaurant in the cart")


class Join(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[Allergen] = Field(default=[], max_length=20)


class Item(BaseModel):
    dish_id: str = Field(max_length=20)
    quantity: int = Field(ge=0, le=20)


def _group(db, code: str) -> GroupOrder:
    g = db.get(GroupOrder, code)
    if not g or g.expires_at <= utcnow():
        raise TwiggyError("GROUP_NOT_FOUND", "This group order link is not valid any more.", 404)
    return g


def _access(db, code: str, caller: Caller) -> tuple[GroupOrder, Caller]:
    """-> the group and its host, if this caller belongs to it."""
    g = _group(db, code)
    if g.host_id != caller.user_id and db.scalar(select(GroupMember.code).where(GroupMember.user_id == caller.user_id)) != code:
        raise TwiggyError("FORBIDDEN", "Join this group order first.", 403)
    return g, caller_from_user(db.get(UserRow, g.host_id))


@router.post("")
def create(body: Create, caller: User) -> dict:
    restaurant_id = (body.restaurant_id or commerce.view_cart(caller).restaurant_id or "").upper()
    r = catalog.restaurants.get(restaurant_id)
    if not r:
        raise TwiggyError("PICK_RESTAURANT", "Add a dish first, so friends know which restaurant to order from.")
    if not r.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{r.name} is closed.", 409)
    with SessionLocal() as db:
        g = db.scalar(select(GroupOrder).where(GroupOrder.host_id == caller.user_id, GroupOrder.is_open,
                                               GroupOrder.restaurant_id == r.id, GroupOrder.expires_at > utcnow()))
        if not g:
            g = GroupOrder(code=secrets.token_urlsafe(8), host_id=caller.user_id, restaurant_id=r.id,
                           expires_at=utcnow() + timedelta(hours=6))
            db.add(g)
            db.commit()
        return {"code": g.code, "restaurant_name": r.name}


@router.get("/{code}")
def info(code: str) -> dict:
    """Public: what a friend sees before joining."""
    with SessionLocal() as db:
        g = _group(db, code)
        host = db.get(UserRow, g.host_id)
        return {"host_name": host.name or "A friend", "restaurant_name": catalog.restaurants[g.restaurant_id].name,
                "is_open": g.is_open}


@router.post("/{code}/join")
def join(code: str, body: Join, request: Request) -> dict:
    limiter.check(f"join:{client_ip(request)}", 20)
    with SessionLocal() as db:
        g = _group(db, code)
        if not g.is_open:
            raise TwiggyError("GROUP_CLOSED", "This group order has already been placed.", 409)
        if db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.code == code)) >= MAX_FRIENDS:
            raise TwiggyError("GROUP_FULL", f"A group can have {MAX_FRIENDS} friends.", 409)
        host = db.get(UserRow, g.host_id)
        guest = UserRow(id=str(uuid.uuid4()), kind="guest", name=body.name.strip(), diet=body.diet, allergens=body.allergens,
                        budget=host.budget, city=host.city, area=host.area, lat=host.lat, lng=host.lng)
        db.add(guest)
        db.flush()
        db.add(GroupMember(user_id=guest.id, code=code))
        token = issue_token(db, guest.id, "guest")
        db.commit()
    return {"token": token}


def _shared_rules(db, g: GroupOrder, host: Caller, caller: Caller) -> Caller:
    """Food gets shared, so nobody may add something that another member is allergic to."""
    pooled = set(host.rules.allergens)
    members = select(UserRow.allergens).join(GroupMember, GroupMember.user_id == UserRow.id).where(GroupMember.code == g.code)
    for allergens in db.scalars(members):
        pooled |= set(normalise_allergens(allergens)[0])
    return caller.with_rules(Constraints("nonveg", frozenset(pooled)))


@router.get("/{code}/menu")
def group_menu(code: str, caller: AnyUser) -> dict:
    with SessionLocal() as db:
        g, host = _access(db, code, caller)
        eater = _shared_rules(db, g, host, caller)
    return {"menu": commerce.menu(eater, g.restaurant_id).model_dump(), "cart": commerce.view_cart(host).model_dump(),
            "is_open": g.is_open, "me": caller.name}


@router.put("/{code}/items")
def set_item(code: str, body: Item, caller: AnyUser) -> CartResult:
    with SessionLocal() as db:
        g, host = _access(db, code, caller)
        if not g.is_open:
            raise TwiggyError("GROUP_CLOSED", "This group order has already been placed.", 409)
        eater = _shared_rules(db, g, host, caller)
    dish = catalog.dishes.get(body.dish_id.upper())
    if not dish or dish.restaurant_id != g.restaurant_id:
        raise TwiggyError("DISH_NOT_FOUND", "That dish is not on this restaurant's menu.", 404)
    try:
        return commerce.update_cart_item(eater, dish.id, body.quantity, owner=host)
    except TwiggyError as error:
        if error.code != "NOT_IN_CART" or body.quantity == 0:
            raise
        return commerce.add_to_cart(eater, dish.id, body.quantity, owner=host)


@router.get("/{code}/events")
async def group_events(code: str, caller: AnyUser) -> StreamingResponse:
    def host_id() -> str:
        with SessionLocal() as db:
            return _access(db, code, caller)[1].user_id
    return event_stream(f"cart:{await asyncio.to_thread(host_id)}")
