"""The menu, held in memory.

3,000 dishes never change while the server runs, and the database may be 100 ms away, so they are
loaded once at startup. Search then costs microseconds and needs no database trip.
"""
import json
import re
from dataclasses import dataclass, field
from difflib import get_close_matches

from sqlalchemy import insert, select

from . import models
from .config import BACKEND_DIR
from .db import SessionLocal, engine
from .geo import normalise_city
from .guardrails import looks_injected, safe_description, safe_name


@dataclass(frozen=True)
class DishInfo:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    price: int
    prep_minutes: int
    rating: float
    words: frozenset[str]


@dataclass(frozen=True)
class RestaurantInfo:
    id: str
    name: str
    city: str
    cuisine: str
    description: str        # built from typed fields, never the seller's text
    seller_text_blocked: bool
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    dishes: tuple[DishInfo, ...] = field(repr=False)


def tokens(text: str) -> list[str]:
    return [t[:-1] if len(t) > 3 and t.endswith("s") else t for t in re.findall(r"[a-z0-9]+", text.lower())]


class Catalog:
    def __init__(self) -> None:
        self.restaurants: dict[str, RestaurantInfo] = {}
        self.dishes: dict[str, DishInfo] = {}
        self.by_city: dict[str, list[RestaurantInfo]] = {}
        self.vocabulary: set[str] = set()
        self.cuisines: list[str] = []

    def load(self) -> None:
        with SessionLocal() as db:
            rows = db.scalars(select(models.Restaurant).order_by(models.Restaurant.id)).all()
            dishes: dict[str, list[DishInfo]] = {}
            for d in db.scalars(select(models.Dish).order_by(models.Dish.id)):
                info = DishInfo(d.id, d.restaurant_id, safe_name(d.name), d.veg_type, d.jain_friendly, d.spice_level,
                                tuple(d.allergens), d.price, d.prep_minutes, d.rating, frozenset(tokens(d.name)))
                dishes.setdefault(d.restaurant_id, []).append(info)
        self.__init__()
        for r in rows:
            info = RestaurantInfo(r.id, safe_name(r.name), r.city, r.cuisine, safe_description(r.cuisine, r.city, r.rating),
                                  looks_injected(r.description), r.lat, r.lng, r.rating, r.open_hours, r.is_open,
                                  r.price_band, tuple(dishes.get(r.id, ())))
            self.restaurants[r.id] = info
            self.by_city.setdefault(r.city, []).append(info)
            for d in info.dishes:
                self.dishes[d.id] = d
                self.vocabulary |= d.words
            self.vocabulary |= set(tokens(info.name)) | set(tokens(info.cuisine))
        self.cuisines = sorted({r.cuisine for r in rows})

    def fix_typo(self, word: str) -> str:
        """'panneer' -> 'paneer'. Voice transcripts and fast typing need this."""
        if word in self.vocabulary or len(word) < 4:
            return word
        close = get_close_matches(word, self.vocabulary, n=1, cutoff=0.8)
        return close[0] if close else word

    def find_restaurants(self, name: str, city: str) -> list[RestaurantInfo]:
        wanted = [self.fix_typo(t) for t in tokens(name)]
        return [r for r in self.by_city.get(city, []) if wanted and set(wanted) <= set(tokens(r.name))]


catalog = Catalog()


def create_and_seed() -> None:
    models.Base.metadata.create_all(engine)
    data = BACKEND_DIR / "data"
    with SessionLocal() as db:
        if db.scalar(select(models.Dish.id).limit(1)):
            return
        restaurants = json.loads((data / "restaurants.json").read_text(encoding="utf-8"))
        assert all(normalise_city(r["city"]) for r in restaurants), "dataset has a city missing from geo.py"
        db.execute(insert(models.Restaurant), restaurants)
        db.execute(insert(models.Dish), json.loads((data / "dishes.json").read_text(encoding="utf-8")))
        db.commit()
