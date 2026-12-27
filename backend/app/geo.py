"""Where users are, and how long food takes to reach them."""
import math

# city -> area -> (lat, lng). The first area doubles as the default when only a city is known.
AREAS: dict[str, dict[str, tuple[float, float]]] = {
    "Bengaluru": {"City Centre": (12.9716, 77.5946), "Koramangala": (12.9352, 77.6245), "Indiranagar": (12.9784, 77.6408),
                  "Whitefield": (12.9698, 77.7500), "HSR Layout": (12.9116, 77.6389), "Jayanagar": (12.9308, 77.5838)},
    "Mumbai": {"City Centre": (19.0760, 72.8777), "Bandra": (19.0596, 72.8295), "Andheri": (19.1136, 72.8697),
               "Powai": (19.1176, 72.9060), "Lower Parel": (18.9953, 72.8300), "Dadar": (19.0178, 72.8478)},
    "Delhi": {"City Centre": (28.6139, 77.2090), "Connaught Place": (28.6315, 77.2167), "Hauz Khas": (28.5494, 77.2001),
              "Saket": (28.5245, 77.2066), "Karol Bagh": (28.6514, 77.1907), "Dwarka": (28.5921, 77.0460)},
    "Hyderabad": {"City Centre": (17.3850, 78.4867), "Banjara Hills": (17.4156, 78.4347), "Gachibowli": (17.4401, 78.3489),
                  "Madhapur": (17.4483, 78.3915), "Secunderabad": (17.4399, 78.4983)},
    "Chennai": {"City Centre": (13.0827, 80.2707), "T. Nagar": (13.0418, 80.2341), "Adyar": (13.0012, 80.2565),
                "Velachery": (12.9755, 80.2207), "Anna Nagar": (13.0850, 80.2101)},
    "Pune": {"City Centre": (18.5204, 73.8567), "Koregaon Park": (18.5362, 73.8940), "Kothrud": (18.5074, 73.8077),
             "Viman Nagar": (18.5679, 73.9143), "Hinjewadi": (18.5913, 73.7389)},
}
_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai", "poona": "Pune"}

ROAD_FACTOR = 1.3   # roads are longer than the straight line
RIDER_KMPH = 30


def normalise_city(value: str | None) -> str | None:
    key = (value or "").strip().lower()
    return _ALIASES.get(key) or next((c for c in AREAS if c.lower() == key), None)


def locate(city: str, area: str | None = None) -> tuple[str, float, float]:
    areas = AREAS[city]
    name = next((a for a in areas if a.lower() == (area or "").strip().lower()), next(iter(areas)))
    return name, *areas[name]


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def travel_minutes(km: float) -> int:
    return math.ceil(km * ROAD_FACTOR / RIDER_KMPH * 60)
