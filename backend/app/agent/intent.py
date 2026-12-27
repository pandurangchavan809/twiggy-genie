"""Small, testable text rules. They decide the things that must not depend on a model's mood:
was that a yes, is the request too vague to act on, and which limits did the user state."""
import re
from dataclasses import dataclass

_WORDS = re.compile(r"[a-z0-9']+|[\u0900-\u097F]+")


def words(text: str) -> list[str]:
    return _WORDS.findall(text.lower().replace("’", "'"))


# --- yes / no ---------------------------------------------------------------------------------
_YES = set("yes yeah yep yup ya yess haan haa han ha ji ok okay sure confirm confirmed proceed place absolutely definitely "
           "bilkul kardo हां हाँ जी ठीक बिल्कुल कन्फर्म".split())
_YES_PHRASES = ("go ahead", "do it", "order it", "order kar do", "order karo", "kar do", "mangwa do", "mangao", "कर दो", "मंगवा दो")
_YES_EXTRAS = set("please it the order now that this sounds good great perfect thanks thank you go ahead do kar karo de dena "
                  "mangwa mangao my genie hai theek thik i'm im i am with है दो कर ऑर्डर करो मंगवा again".split())
_VERBS = {"kar", "de", "mangwa", "कर", "दे", "मंगवा"}
_NO = set("no nope nah nahi nahin mat cancel stop wait don't dont not नहीं मत रुको".split())
_NO_EXTRAS = set("yet now please thanks thank you it that the order place do hold on ji abhi kar karo करो अभी".split())


def is_yes(text: str) -> bool:
    """True only when the whole message is agreement. "yes but make it two" is not a yes."""
    found = words(text)
    if not found or "?" in text or not all(w in _YES or w in _YES_EXTRAS for w in found):
        return False
    # Hindi "do" is both "two" and the helper verb in "kar do" (please do). "do kar do" means "make it
    # two", so a "do" counts towards a yes only right after a verb, or in the English "do it".
    for i, w in enumerate(found):
        if w in ("do", "दो") and not (i and found[i - 1] in _VERBS) and found[i + 1:i + 2] != ["it"]:
            return False
    return any(w in _YES for w in found) or any(p in " ".join(found) for p in _YES_PHRASES)


def is_no(text: str) -> bool:
    found = words(text)
    return bool(found) and all(w in _NO or w in _NO_EXTRAS for w in found) and any(w in _NO for w in found)


# --- ask or act -------------------------------------------------------------------------------
_GREETING = set("hi hello hey hii namaste namaskar yo there genie good morning evening afternoon नमस्ते हैलो".split())
_VAGUE = set("""a an the some something anything whatever food meal order get me i i'm im we us want need please nice good great
tasty yummy delicious hungry starving eat eating for my to have am feeling like can could you would craving find show give bring
suggest recommend today tonight now now's dish some thing really so very kuch khana khane chahiye mujhe bhook bhookh lagi hai
acha accha achha ko do dena karo batao mangwa mangao order lunch dinner breakfast snack कुछ खाना चाहिए मुझे भूख लगी है अच्छा दो
खाने को""".split())
_EDIT = re.compile(r"\b(make (?:it|that|them)|double (?:it|that)|one more|another one|swap|remove (?:it|that)|add (?:one )?more|"
                   r"same (?:but|one|again)|change (?:it|that)|(?:do|teen|ek aur) kar do)\b|इसे|एक और", re.I)
_CHECKOUT = re.compile(r"^\W*(?:(?:please|ok|okay|yes|now|alright|fine|haan|just)[\s,]+)*(?:check\s?out|place (?:the |my |an )?order|order (?:it|this|now)|confirm (?:the |my )?order|"
                       r"proceed to pay|order (?:place )?kar ?do)\W*$", re.I)


_BROWSING = re.compile(r"\b(show|what|which|options?|list|browse|see|suggest|recommendations|compare|kya|dikhao|batao)\b|\?|दिखाओ|बताओ|क्या", re.I)


def is_browsing(text: str) -> bool:
    """Wants to look, not to order."""
    return bool(_BROWSING.search(text))


_QUESTION = re.compile(r"^\W*(?:how|what(?!\s+about)|which|who|when|where|why|is|are|does|do (?:you|they)|was|kitna|kitne|kitni|kya|kaunsa|kahan|कितना|क्या|कहाँ|कौन)\b", re.I)
_ACTION = re.compile(r"\b(add|order (?!going|now\?)|get me|give me|make|change|swap|replace|remove|cancel|book|chahiye|mangwa|mangao|daal|hata|kar do)\b|चाहिए|कर दो|मंगवा|हटा", re.I)


def is_swap(text: str) -> bool:
    return bool(re.search(r"\b(swap|replace|instead of|change (?:it|that|the)|exchange|badal|badle)\b|बदल", text, re.I))


def is_question(text: str) -> bool:
    """Only asks something ("how spicy is that?"), so the turn must not change the cart."""
    return bool(_QUESTION.search(text)) and not _ACTION.search(text)


def is_greeting(text: str) -> bool:
    found = words(text)
    return bool(found) and len(found) <= 4 and all(w in _GREETING for w in found)


def is_vague(text: str) -> bool:
    """No dish, cuisine, price, time, taste or diet to act on: "something nice"."""
    found = words(text)
    return bool(found) and all(w in _VAGUE for w in found)


def is_dangling_edit(text: str, cart_empty: bool, has_options: bool) -> bool:
    """"make it two" when there is no "it"."""
    return cart_empty and not has_options and len(words(text)) <= 6 and bool(_EDIT.search(text))


def is_checkout(text: str) -> bool:
    return bool(_CHECKOUT.match(text.strip()))


def is_compound(text: str) -> bool:
    """Might need more than one cart change, so let the model keep going."""
    return bool(re.search(r"\b(and|also|plus|with|then|swap|replace|instead|aur|saath|badle)\b|[,;+&]|और", text, re.I))


_ORDINALS = {"first": 0, "1st": 0, "pehla": 0, "pehli": 0, "पहला": 0, "second": 1, "2nd": 1, "doosra": 1, "dusra": 1, "दूसरा": 1,
             "third": 2, "3rd": 2, "teesra": 2, "तीसरा": 2, "fourth": 3, "4th": 3, "last": -1}
_PICK_EXTRAS = set("the one i'll i'd like take want get me add go with is fine good please ok okay yes yeah let's have wala wali "
                   "do de dena chahiye option keep same quantity number sounds great too also bhi वाला दो भी".split())


def picked_option(text: str) -> int | None:
    """"the second one please" -> 1. None if the message says anything more than that."""
    found = words(text)
    hits = [_ORDINALS[w] for w in found if w in _ORDINALS]
    return hits[0] if len(hits) == 1 and all(w in _ORDINALS or w in _PICK_EXTRAS for w in found) else None


_POINTING = set("it that this ise isko isse yeh ye इसे इसको यह".split())
_ADD_EXTRAS = set("add put take get want have i'll i'd i like me us the one to in into my our cart please ok okay yes yeah sure "
                  "let's kar do de daal dalo lo le wala wali haan जोड़ डाल कर दो दे लो वाला हाँ हां".split())


def is_add_it(text: str) -> bool:
    """"add it", "I'll take that one", "ise add kar do": points at a dish without naming one or a number."""
    found = words(text)
    counted = any(w in ("do", "दो") and not (i and found[i - 1] in _VERBS | {"daal", "डाल", "जोड़"}) for i, w in enumerate(found))
    return any(w in _POINTING for w in found) and not counted and all(w in _POINTING or w in _ADD_EXTRAS for w in found)


# --- limits stated in the message -------------------------------------------------------------
_MONEY = r"(?:₹|rs\.?|inr|rupees)?\s*(\d{2,5})(?!\s*(?:-\s*)?(?:min|minutes|mins|m\b|people|log|\d))"
_CAP = [re.compile(rf"(?:under|below|less than|within|max(?:imum)?|up ?to|not more than|budget(?: is| of)?|cheaper than)\s*{_MONEY}", re.I),
        re.compile(r"(?:₹|rs\.?\s*)?(\d{2,5})\s*(?:₹|rs|rupees|rupaye|रुपये)?\s*(?:se kam|ke andar|ke under|tak|max|or less|से कम|के अंदर|तक)", re.I)]
_ETA = re.compile(r"(\d{2,3})\s*-?\s*(?:min|minute|mins|minutes|मिनट)\b", re.I)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "double": 2, "couple": 2}


@dataclass(frozen=True)
class Limits:
    max_total: int | None = None
    max_eta: int | None = None


def limits_from_text(text: str) -> Limits:
    cap = next((int(m.group(1)) for p in _CAP if (m := p.search(text))), None)
    eta = _ETA.search(text)
    half_hour = re.search(r"half an hour|aadhe ghante", text, re.I)
    return Limits(cap, int(eta.group(1)) if eta else 30 if half_hour else None)


def quantity_from_text(text: str) -> int | None:
    without_limits = _ETA.sub(" ", re.sub(r"(?:₹|rs\.?|under|below|within)\s*\d+", " ", text, flags=re.I))
    for w in words(without_limits):
        if w.isdigit() and 1 <= int(w) <= 50:
            return int(w)
        if w in _NUMBER_WORDS and w != "do":
            return _NUMBER_WORDS[w]
    return None


# --- language ---------------------------------------------------------------------------------
_HINGLISH = set("mujhe kuch chahiye khana hai karo kar do nahi nahin haan kya mera meri mere aur bhi ke ka ki se kam wala wali acha "
                "accha teekha tikha bhook bhookh lagi mangwa mangao dena batao kitna kahan abhi jaldi bina sabse sasta yaar bhai".split())


def language_of(text: str, previous: str = "en") -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    found = words(text)
    score = sum(w in _HINGLISH for w in found)
    if score >= 2 or (found and score / len(found) >= 0.5):
        return "hinglish"
    return previous if len(found) <= 2 else "en"
