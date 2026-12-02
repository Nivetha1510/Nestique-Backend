"""The assistant's answer when no AI is available: plain searches of the live catalogue, the customer's own
latest order, offers and the knowledge base. Nothing here is invented; every line comes from store data."""
import re

from apps.catalog.models import Product
from apps.orders.pricing import active_offers, offer_percent

from .models import PendingAction
from .tools import check_items, list_offers, pick_color, remember, search_knowledge

NOTE_NO_KEY = "Offline mode (no AI key set)"
NOTE_FAILED = "Offline mode: AI unavailable, showing store search results"
HELP = "I can help with products, offers, orders and delivery. Try one of these:"
CHIPS = ["What offers do you have?", "Suggest a sofa under ₹35,000", "How long is delivery?", "Where is my order?"]

# words customers use -> category slug
CATEGORY_WORDS = {
    "sofa": "sofas", "couch": "sofas", "settee": "sofas",
    "chair": "chairs", "armchair": "chairs", "stool": "chairs",
    "table": "tables", "desk": "tables",
    "lamp": "lighting", "light": "lighting", "lighting": "lighting", "chandelier": "lighting",
    "bed": "beds", "bunk": "beds",
    "storage": "storage", "shelf": "storage", "shelve": "storage", "bookshelf": "storage", "cabinet": "storage",
    "decor": "decor", "decoration": "decor", "vase": "decor", "planter": "decor", "mirror": "decor",
}
# the knowledge base answers only about these
POLICY_RE = re.compile(r"\b(deliver\w*|shipping|ship|shipped|return\w*|refund\w*|exchange|warranty|guarantee|payment\w*|pay|"
                       r"cod|cash on delivery|care|clean\w*|contact|phone|helpline)\b")
ORDER_RE = re.compile(r"\bmy orders?\b|\btrack\w*\b|\border status\b|\bwhere is my\b|\bwhere'?s my\b")
ADD_RE = re.compile(r"\badd\b|\b(?:to|in|into) (?:my |the )?(?:cart|basket|bag)\b|\bbuy (?:it|this|these|that)\b")
ALL_RE = re.compile(r"\b(?:all|both|these|those|above|everything|them)\b")
THIS_RE = re.compile(r"\b(?:it|this|that)\b")
OFFER_WORDS = ("offer", "coupon", "discount", "sale", "deal")
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5,
            "last": -1}
NUM = r"(\d+(?:\.\d+)?)\s*(k|lakhs?|lacs?)?"
MONEY = rf"(?:₹|rs\.?|inr)?\s*{NUM}"
UNDER_RE = re.compile(rf"(?:under|below|less than|upto|up to|within|max(?:imum)?|budget(?: of)?|not more than|<)\s*{MONEY}")
BETWEEN_RE = re.compile(rf"between\s*{MONEY}\s*(?:and|to|-)\s*{MONEY}")
FILLER = {"suggest", "show", "find", "looking", "something", "need", "want", "please", "good", "best", "have", "any",
          "for", "with", "and", "the", "that", "than", "under", "below", "between", "budget", "price", "less", "from",
          "cart", "basket", "suggested", "product", "products", "item", "items", "above", "these", "those", "this", "one"}


def inr(n):
    return f"₹{int(n):,}"


def amount(number, unit):
    n = float(number)
    unit = (unit or "")[:1]
    return int(n * (1000 if unit == "k" else 100000 if unit == "l" else 1))


def budget(text):
    """(lowest, highest) rupees mentioned, either may be None."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    m = BETWEEN_RE.search(text)
    if m:
        a, b = amount(m[1], m[2]), amount(m[3], m[4])
        return min(a, b), max(a, b)
    m = UNDER_RE.search(text)
    if m and amount(m[1], m[2]) >= 100:
        return None, amount(m[1], m[2])
    return None, None


def category_of(tokens):
    found = []
    for t in tokens:
        for form in (t, t[:-1], t[:-2]):
            if form in CATEGORY_WORDS and CATEGORY_WORDS[form] not in found:
                found.append(CATEGORY_WORDS[form])
                break
    return found


def intent(text):
    """What the customer is asking for, found from the words of the message."""
    tokens = re.findall(r"[a-z]+", text.lower())
    known = {c for colors in Product.objects.filter(active=True).values_list("colors", flat=True) for c in colors}
    low_price, high_price = budget(text)
    return {"tokens": tokens, "categories": category_of(tokens), "colors": [t for t in tokens if t in known],
            "min": low_price, "max": high_price}


def extra_words(want):
    return [t for t in want["tokens"] if len(t) > 3 and t not in FILLER and t not in CATEGORY_WORDS
            and t not in want["colors"] and not t.isdigit()]


def find_products(want, limit=3):
    """Active, in-stock products matching category, colour and the price after offers, best match first."""
    offers = active_offers()
    extra = extra_words(want)
    rows = []
    for p in Product.objects.filter(active=True, stock__gt=0).select_related("category"):
        if want["categories"] and p.category.slug not in want["categories"]:
            continue
        if want["colors"] and not all(c in p.colors for c in want["colors"]):
            continue
        price = p.price - p.price * offer_percent(p, offers) // 100
        name = p.name.lower()
        score = sum(1 for t in extra if t in name or t.rstrip("s") in name)
        rows.append((score, price, p))
    rows.sort(key=lambda r: (-r[0], r[1], r[2].name))
    return rows


def describe(rows):
    lines = []
    for n, (_, price, p) in enumerate(rows, 1):
        cost = f"{inr(price)} (offer price, was {inr(p.price)})" if price < p.price else inr(price)
        lines.append(f"{n}. {p.name} – {cost}\n   Colours: {', '.join(p.colors)}\n   /product/{p.slug}")
    return "\n".join(lines)


def product_reply(want, session=None):
    rows = find_products(want)
    low, high = want["min"], want["max"]
    inside = [r for r in rows if (high is None or r[1] <= high) and (low is None or r[1] >= low)]
    label = " ".join(want["colors"] + [c for c in want["categories"]]) or "products"
    if high and low:
        label += f" between {inr(low)} and {inr(high)}"
    elif high:
        label += f" under {inr(high)}"
    color = want["colors"][0] if want["colors"] else ""
    if inside:
        shown = inside[:3]
        remember(session, [{"product_id": r[2].id, "color": pick_color(r[2], color)} for r in shown])
        return f"Here are {label} in stock:\n{describe(shown)}"
    if high and rows:
        above = sorted((r for r in rows if r[1] > high), key=lambda r: r[1])[:3]
        if above:
            remember(session, [{"product_id": r[2].id, "color": pick_color(r[2], color)} for r in above])
            return f"I couldn't find {label} in stock. The closest options above your budget:\n{describe(above)}"
    return f"I couldn't find {label} in stock right now. You can browse the full range on the Shop page."


def name_search(want, session=None):
    """Products whose name contains a word of the message (for example "velvet"); None if there is none."""
    extra = extra_words(want)
    rows = [r for r in find_products({**want, "categories": [], "colors": []}) if r[0] > 0] if extra else []
    if not rows:
        return None
    remember(session, [{"product_id": r[2].id, "color": r[2].colors[0]} for r in rows[:3]])
    return "Here is what I found:\n" + describe(rows[:3])


def order_reply(user):
    if not user:
        return "Please log in to see your orders, then ask me again."
    order = user.orders.prefetch_related("events").order_by("-id").first()
    if not order:
        return "You have no orders yet."
    from apps.orders.services import order_data
    data = order_data(order, full=False)
    lines = [f"Your latest order {data['number']}: {data['status_label']}, total {inr(data['total'])}."]
    if data["courier"] or data["tracking_number"]:
        lines.append(f"Courier: {data['courier'] or '–'}, tracking number: {data['tracking_number'] or '–'}.")
    if data["events"]:
        last = data["events"][-1]
        lines.append(f"Latest update: {last['label']}" + (f" ({last['location']})" if last["location"] else "") + ".")
    lines.append(f"/account/orders/{data['number']}")
    return "\n".join(lines)


def which_suggested(text, products):
    """The suggested products (with colour) the message points at, or None if it is not clear which."""
    low = text.lower()
    tokens = re.findall(r"[a-z0-9]+", low)
    if ALL_RE.search(low):
        return products
    positions = [ORDINALS[t] for t in tokens if t in ORDINALS]
    positions += [int(m) for m in re.findall(r"\b(?:no\.?|number|#|option|item)\s*(\d)\b", low)]
    if positions:
        chosen = [products[n - 1 if n > 0 else n] for n in positions if -len(products) <= n <= len(products) and n != 0]
        return chosen or None
    wanted = category_of(tokens)
    if wanted:
        chosen = [x for x in products if x[0].category.slug in wanted]
        if chosen:
            return chosen
    words = [t for t in tokens if len(t) > 3 and t not in FILLER and t not in CATEGORY_WORDS and t != "add"]
    chosen = [x for x in products if any(w in x[0].name.lower() for w in words)]
    if chosen:
        return chosen
    if len(products) == 1 or (THIS_RE.search(low) and len(products) == 1):
        return products
    return None


def add_reply(message, session, actions):
    """"add it", "add the 2nd one", "add the sofa", "add all": prepares the Confirm / Cancel box, never adds by itself."""
    saved = (session.suggested if session else None) or []
    products = []
    for s in saved:
        p = Product.objects.filter(pk=s.get("product_id"), active=True).select_related("category").first()
        if p:
            products.append((p, s.get("color") or p.colors[0]))
    if not products:
        return "Which product would you like to add? Ask me to suggest one first, for example “Suggest a sofa under ₹35,000”."
    chosen = which_suggested(message, products)
    if not chosen:
        names = "\n".join(f"{n}. {p.name}" for n, (p, _) in enumerate(products, 1))
        return f"Which one should I add? You can say “the 2nd one”, “the sofa” or “all”.\n{names}"
    try:
        items = check_items([{"product_id": p.id, "color": color, "qty": 1} for p, color in chosen])
    except ValueError as e:
        return str(e)
    actions.append(PendingAction.objects.create(session=session, kind="add_to_cart", payload={"items": items}))
    names = ", ".join(f"{i['name']} ({i['color']})" for i in items)
    return f"Ready to add to your cart: {names}. Press Confirm to add it, or Cancel."


def offline_reply(message, user=None, key_set=False, session=None, actions=None):
    """Return (text, note, chips). The note tells the customer why this plain answer was used; chips are quick
    questions, given only when the message was not understood."""
    note = NOTE_FAILED if key_set else NOTE_NO_KEY
    low = message.lower()
    actions = [] if actions is None else actions
    if ORDER_RE.search(low):
        return order_reply(user), note, []
    if ADD_RE.search(low):
        return add_reply(message, session, actions), note, []
    if any(w in low for w in OFFER_WORDS):
        o = list_offers()
        parts = [f"{x['title']}: {x['percent']}% off {x['applies_to']}" for x in o["offers"]]
        parts += [f"Code {c['code']}: {c['discount']} off (min order ₹{c['min_order']:,})" for c in o["coupons"]]
        return ("Current offers:\n" + "\n".join(parts) if parts else "There are no offers right now."), note, []
    want = intent(message)
    shopping = bool(want["categories"] or want["colors"] or want["min"] or want["max"])
    policy = bool(POLICY_RE.search(low))
    if shopping and not (policy and not (want["min"] or want["max"])):
        return product_reply(want, session), note, []
    if policy:
        kb = search_knowledge(message, limit=1)
        if kb:
            return f"{kb[0]['title']}: {kb[0]['content'][:600]}", note, []
    found = name_search(want, session)
    if found:
        return found, note, []
    return HELP, note, CHIPS
