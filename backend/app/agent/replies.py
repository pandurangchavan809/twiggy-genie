"""Replies written by code in three languages.

Whenever money or an order is involved the sentence is built from real cart data, so it cannot be
hallucinated, and it saves a model call.
"""
from ..schemas import CartResult, OrderResult, PreviewResult

TEXT = {
    "greet": {
        "en": "Hi{name}! Tell me what you feel like eating: a dish, a cuisine, a budget, or how soon you need it.",
        "hinglish": "Namaste{name}! Kya khaane ka mann hai? Dish, cuisine, budget ya time bata dijiye.",
        "hi": "नमस्ते{name}! आज क्या खाने का मन है? डिश, बजट या समय बताइए।"},
    "vague": {
        "en": "Happy to. Are you after something spicy, something light, or a dessert?",
        "hinglish": "Zaroor! Kuch teekha chahiye, kuch halka, ya meetha?",
        "hi": "ज़रूर! कुछ तीखा चाहिए, कुछ हल्का, या मीठा?"},
    "dangling": {
        "en": "Your cart is empty, so I'm not sure what to change. Which dish would you like?",
        "hinglish": "Cart abhi khaali hai. Kaunsi dish chahiye aapko?",
        "hi": "कार्ट अभी खाली है। आपको कौन सी डिश चाहिए?"},
    "empty": {
        "en": "Your cart is empty now. What would you like instead?",
        "hinglish": "Cart khaali ho gaya. Ab kya mangwana hai?",
        "hi": "कार्ट खाली हो गया। अब क्या मंगवाना है?"},
    "declined": {
        "en": "No problem, nothing was ordered. Your cart is still here. Want to change anything?",
        "hinglish": "Theek hai, order nahi kiya. Cart waisa hi hai. Kuch badalna hai?",
        "hi": "ठीक है, ऑर्डर नहीं किया। कार्ट वैसा ही है। कुछ बदलना है?"},
    "changed": {
        "en": "Your cart changed since I last showed it, so I've checked it again. ",
        "hinglish": "Cart badal gaya tha, isliye maine dobara check kiya. ",
        "hi": "कार्ट बदल गया था, इसलिए मैंने दोबारा जांचा। "},
    "replace": {
        "en": "Your cart has food from another restaurant, and one order comes from one place. Shall I empty it and add this instead?",
        "hinglish": "Cart mein doosre restaurant ka khana hai. Use hata kar yeh daal doon?",
        "hi": "कार्ट में दूसरे रेस्टोरेंट का खाना है। उसे हटाकर यह डाल दूं?"},
    "trouble": {
        "en": "Something went wrong on my side. Nothing was ordered. Please try again.",
        "hinglish": "Meri taraf se kuch gadbad hui. Koi order nahi hua. Dobara try kijiye.",
        "hi": "मेरी तरफ़ से कुछ गड़बड़ हुई। कोई ऑर्डर नहीं हुआ। दोबारा कोशिश कीजिए।"},
}


def say(key: str, lang: str, **values) -> str:
    return TEXT[key][lang].format(**values)


def _dishes(cart_items) -> str:
    return ", ".join(f"{i.quantity} × {i.name}" for i in cart_items)


def preview(p: PreviewResult, lang: str) -> str:
    c = p.cart
    over = c.over_budget
    if lang == "hinglish":
        text = f"{c.restaurant_name} se {_dishes(c.items)}. Total ₹{c.total}, lagbhag {c.eta_minutes} minute mein."
        text += f" Yeh aapke ₹{c.budget} budget se zyada hai." if over else ""
        return text + " Order kar doon?"
    if lang == "hi":
        text = f"{c.restaurant_name} से {_dishes(c.items)}। कुल ₹{c.total}, लगभग {c.eta_minutes} मिनट में।"
        text += f" यह आपके ₹{c.budget} के बजट से ज़्यादा है।" if over else ""
        return text + " ऑर्डर कर दूं?"
    text = f"{_dishes(c.items)} from {c.restaurant_name}. Total ₹{c.total}, about {c.eta_minutes} minutes away."
    text += f" That is over your usual ₹{c.budget} budget." if over else ""
    return text + " Shall I place the order?"


def second_ask(total: int, limit: int, lang: str) -> str:
    return {"en": f"Just checking, because this is a big one: ₹{total} is above ₹{limit}. Are you sure you want to place it?",
            "hinglish": f"Ek baar aur confirm kar dijiye: total ₹{total} hai, ₹{limit} se zyada. Pakka order kar doon?",
            "hi": f"एक बार और पुष्टि कर दीजिए: कुल ₹{total} है, ₹{limit} से ज़्यादा। पक्का ऑर्डर कर दूं?"}[lang]


def placed(o: OrderResult, lang: str) -> str:
    return {"en": f"Done! Order {o.order_id} is placed with {o.restaurant_name}. It should arrive in about {o.eta_minutes} minutes, and I'll post updates here.",
            "hinglish": f"Ho gaya! {o.restaurant_name} ko order {o.order_id} de diya hai. Lagbhag {o.eta_minutes} minute mein aa jayega, updates yahin milenge.",
            "hi": f"हो गया! {o.restaurant_name} को ऑर्डर {o.order_id} दे दिया है। लगभग {o.eta_minutes} मिनट में आ जाएगा, अपडेट यहीं मिलेंगे।"}[lang]
