"""The commerce API over REST. Thin on purpose: every rule lives in commerce.py."""
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .. import commerce
from ..schemas import CartResult, HistoryResult, MenuResult, OrderResult, PreviewResult, SearchResult
from .deps import User

router = APIRouter(prefix="/api", tags=["commerce"])


class AddItem(BaseModel):
    dish_id: str = Field(max_length=20)
    quantity: int = Field(1, ge=1, le=50)
    replace_cart: bool = False


class SetQuantity(BaseModel):
    quantity: int = Field(ge=0, le=50)


class Place(BaseModel):
    confirmation_id: str = Field(max_length=60)


@router.get("/restaurants")
def search(caller: User, query: str = "", cuisine: str = "", city: str = "", veg: bool | None = None,
           max_price: int | None = None, min_rating: float | None = None, max_eta_minutes: int | None = None,
           min_spice: int | None = None, max_spice: int | None = None, include_closed: bool = False,
           limit: Annotated[int, Query(ge=1, le=20)] = 20) -> SearchResult:
    return commerce.search(caller, query=query, cuisine=cuisine, city=city, veg=veg, max_price=max_price,
                           min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
                           max_spice=max_spice, include_closed=include_closed, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, caller: User) -> MenuResult:
    return commerce.menu(caller, restaurant_id)


@router.get("/cart")
def view_cart(caller: User) -> CartResult:
    return commerce.view_cart(caller)


@router.post("/cart/items")
def add(item: AddItem, caller: User) -> CartResult:
    return commerce.add_to_cart(caller, item.dish_id, item.quantity, item.replace_cart)


@router.put("/cart/items/{dish_id}")
def set_quantity(dish_id: str, body: SetQuantity, caller: User) -> CartResult:
    return commerce.update_cart_item(caller, dish_id, body.quantity)


@router.delete("/cart")
def clear(caller: User) -> CartResult:
    return commerce.clear_cart(caller)


@router.post("/orders/preview")
def preview(caller: User) -> PreviewResult:
    return commerce.preview_order(caller)


@router.post("/orders")
def place(body: Place, caller: User) -> OrderResult:
    return commerce.place_order(caller, body.confirmation_id)


@router.get("/orders")
def history(caller: User, limit: Annotated[int, Query(ge=1, le=20)] = 10) -> HistoryResult:
    return commerce.order_history(caller, limit=limit)


@router.get("/orders/{order_id}")
def track(order_id: str, caller: User) -> OrderResult:
    return commerce.track_order(caller, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, caller: User) -> OrderResult:
    return commerce.cancel_order(caller, order_id)
