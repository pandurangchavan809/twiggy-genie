"""Typed results. MCP publishes these as output schemas; REST returns the same shapes."""
from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class DishOut(BaseModel):
    id: str
    name: str
    price: int = Field(description="Price in rupees")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int = Field(description="Preparation plus travel time to the user")
    allowed: bool = Field(True, description="False if it breaks the user's diet or allergen rules; it cannot be ordered")
    blocked_reason: str | None = None


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    distance_km: float
    travel_minutes: int
    seller_text_blocked: bool = Field(False, description="The seller's own text tried to instruct AI agents and was withheld")


class RestaurantWithDishes(RestaurantOut):
    dishes: list[DishOut]


class SearchResult(BaseModel):
    restaurants: list[RestaurantWithDishes]
    total_matches: int
    excluded_for_safety: dict[str, int] = Field(description="Matching dishes hidden by the user's rules, counted by reason")
    notes: list[str]


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    spice_level: int
    allergens: list[str]
    added_by: str | None = Field(None, description="Friend who added it, in a group order")


class CartResult(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    item_count: int
    total: int = Field(description="Total in rupees")
    eta_minutes: int | None
    budget: int
    over_budget: bool


class PreviewResult(BaseModel):
    confirmation_id: str = Field(description="Pass to place_order only after the user says yes to this exact cart")
    expires_in_seconds: int
    cart: CartResult
    delivery_address: str
    requires_second_confirmation: bool = Field(description="True above Rs 2,000: the user must be asked twice")
    warnings: list[str]
    message: str


class StatusEvent(BaseModel):
    status: OrderStatus
    at: str


class OrderResult(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: str
    can_cancel: bool
    history: list[StatusEvent]


class UsualDish(BaseModel):
    dish_id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    times_ordered: int
    last_quantity: int
    price: int
    available: bool


class HistoryResult(BaseModel):
    orders: list[OrderResult]
    usual: list[UsualDish] = Field(description="Most-ordered dishes, best first")
