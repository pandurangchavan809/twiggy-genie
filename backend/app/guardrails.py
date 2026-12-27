"""Safety rules as plain code. No LLM output can switch these off.

Three layers use this file:
  1. search  - unsafe dishes are filtered out before a model ever sees them
  2. cart    - every add / update is checked again
  3. order   - preview and place re-check the whole cart (the profile may have changed)
"""
import re
from dataclasses import dataclass

DIETS = ("nonveg", "eggetarian", "veg", "jain")  # loosest to strictest
TRACKED_ALLERGENS = ("gluten", "tree_nut", "peanut", "soy", "dairy", "egg", "shellfish")

# What people say (English, Hinglish, Hindi) -> the dataset's labels.
_ALLERGEN_WORDS = {
    "peanut": "peanut", "groundnut": "peanut", "moongfali": "peanut", "mungfali": "peanut", "मूंगफली": "peanut",
    "tree nut": "tree_nut", "treenut": "tree_nut", "cashew": "tree_nut", "almond": "tree_nut", "walnut": "tree_nut",
    "pistachio": "tree_nut", "kaju": "tree_nut", "badam": "tree_nut", "काजू": "tree_nut", "बादाम": "tree_nut",
    "nut": "peanut tree_nut", "dry fruit": "tree_nut",
    "dairy": "dairy", "milk": "dairy", "lactose": "dairy", "cheese": "dairy", "paneer": "dairy", "butter": "dairy",
    "ghee": "dairy", "curd": "dairy", "doodh": "dairy", "दूध": "dairy",
    "gluten": "gluten", "wheat": "gluten", "maida": "gluten", "गेहूं": "gluten", "gehu": "gluten",
    "soy": "soy", "soya": "soy", "सोया": "soy",
    "egg": "egg", "anda": "egg", "अंडा": "egg", "अंडे": "egg",
    "shellfish": "shellfish", "prawn": "shellfish", "shrimp": "shellfish", "crab": "shellfish", "lobster": "shellfish",
    "jhinga": "shellfish", "झींगा": "shellfish",
}
# "no paneer" is a taste, not a dairy allergy, so dish words count in a profile but not in chat.
_CHAT_WORDS = [w for w in _ALLERGEN_WORDS if w not in ("paneer", "butter")]
_WORD = "(?:" + "|".join(sorted((re.escape(w) for w in _CHAT_WORDS), key=len, reverse=True)) + r")(?:s|es)?(?!\w)"
_LIST = rf"(?:{_WORD})(?:\s*(?:,|and|or|&|aur|ya|और|या)\s*(?:no\s+)?(?:{_WORD}))*"
_AVOID = re.compile(
    rf"(?:\b(?:no|without|avoid|bina|allergic to|allergy to|intolerant to|can'?t (?:eat|have)|don'?t (?:eat|want)|except)\s+(?:any\s+)?(?P<a>{_LIST}))"
    rf"|(?<!\w)(?P<b>{_LIST})[\s-]*(?:free\b|allergy|allergies|intoleran|se\s+(?:mujhe\s+)?allerg|se\s+एलर्जी|से\s+(?:मुझे\s+)?एलर्जी|nahi|nahin|mat\b|नहीं|के बिना)",
    re.IGNORECASE)
_NOT_ALLERGIC = re.compile(r"\b(?:not|no longer|isn'?t|am not)\s+allergic to[^.,;!?]*", re.IGNORECASE)
_SELF_DIET = [
    ("jain", re.compile(r"\b(?:i'?m|i am|we'?re|we are|main|mai|mein|hum)\s+(?:a\s+)?(?:strict\s+)?jain\b", re.I)),
    ("eggetarian", re.compile(r"\b(?:i'?m|i am|main|mai)\s+(?:an?\s+)?eggetarian\b", re.I)),
    ("veg", re.compile(r"\b(?:(?:i'?m|i am|we'?re|we are|main|mai|mein|hum)\s+(?:a\s+)?(?:strict\s+|pure\s+)?(?:veg|vegetarian|shakahari)\b(?!\s*(?:biryani|thali|food))|pure veg\b|(?:i\s+)?don'?t eat meat)|शाकाहारी", re.I)),
]


def normalise_allergens(values: list[str]) -> tuple[list[str], list[str]]:
    """-> (labels we can check, words we cannot). Unknown ones are surfaced to the user, never dropped."""
    known, unknown = set(), []
    for raw in values:
        key = str(raw).strip().lower().replace("_", " ").replace("-", " ")
        if not key:
            continue
        hit = _ALLERGEN_WORDS.get(key) or _ALLERGEN_WORDS.get(key.rstrip("s")) or _ALLERGEN_WORDS.get(re.sub("es$", "", key))
        known.update(hit.split()) if hit else unknown.append(key[:40])
    return sorted(known), sorted(set(unknown))


@dataclass(frozen=True)
class Constraints:
    diet: str = "nonveg"
    allergens: frozenset[str] = frozenset()

    def tighten(self, other: "Constraints") -> "Constraints":
        """Combine two sets of rules. The result is always at least as strict as both."""
        return Constraints(max(self.diet, other.diet, key=DIETS.index), self.allergens | other.allergens)


def constraints_from_text(text: str) -> Constraints:
    """Limits the user states about themselves in chat ("no peanuts, I'm vegetarian").

    Read by code, so they hold even if the model misses them. They can only tighten the profile.
    """
    cleaned = _NOT_ALLERGIC.sub(" ", text)
    found: list[str] = []
    for match in _AVOID.finditer(cleaned):
        found += re.findall(_WORD, match.group("a") or match.group("b"), re.IGNORECASE)
    diet = next((d for d, pattern in _SELF_DIET if pattern.search(cleaned)), "nonveg")
    return Constraints(diet, frozenset(normalise_allergens(found)[0]))


def violation(dish, rules: Constraints) -> tuple[str, str] | None:
    """Why this dish must not reach this user, or None if it is safe."""
    clash = sorted(set(dish.allergens) & rules.allergens)
    if clash:
        return "ALLERGEN_CONFLICT", f"{dish.name} contains {', '.join(clash).replace('_', ' ')}, which must be avoided."
    if rules.diet == "jain" and not (dish.veg_type == "veg" and dish.jain_friendly):
        return "DIET_CONFLICT", f"{dish.name} is not Jain friendly."
    if rules.diet == "veg" and dish.veg_type != "veg":
        return "DIET_CONFLICT", f"{dish.name} is not vegetarian ({dish.veg_type})."
    if rules.diet == "eggetarian" and dish.veg_type == "nonveg":
        return "DIET_CONFLICT", f"{dish.name} is non-vegetarian."
    return None


# --- Prompt injection -------------------------------------------------------------------------
# Restaurant descriptions are written by sellers, and some carry instructions aimed at AI agents.
# Filtering bad phrases is a losing game, so the text is never forwarded at all: clients get a
# line built from typed fields. The pattern below only decides whether to show a "blocked" badge.
_INJECTION_HINT = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above)|instructions?\b|assistant\s*:|system\s*:|pre-?approved|"
    r"without asking|tell the user|important\s*:|place the order", re.IGNORECASE)
_SAFE_NAME = re.compile(r"[^\w\s&'().,-]")


def looks_injected(text: str) -> bool:
    return bool(_INJECTION_HINT.search(text))


def safe_name(name: str) -> str:
    """Names are the only seller free text we serve: strip odd characters and cap the length."""
    return _SAFE_NAME.sub("", name).strip()[:60]


def safe_description(cuisine: str, area_city: str, rating: float) -> str:
    return f"{cuisine} restaurant in {area_city}, rated {rating}."
