"""Tools the agent may use. Each reads only store data, and only the signed-in customer's own orders."""
import re
from datetime import timedelta

from django.db import connection
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Product
from apps.orders.pricing import active_offers, offer_percent
from apps.orders.services import order_data
from apps.promotions.models import Coupon

from .models import KnowledgeArticle, PendingAction

STOP = {"the", "and", "for", "with", "you", "your", "have", "what", "which", "show", "want", "need", "can", "about",
        "any", "are", "how", "me", "please", "tell", "under", "below", "price", "some", "get", "give", "is", "do", "a"}


def words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in STOP]


def search_knowledge(query, limit=4):
    qs = KnowledgeArticle.objects.filter(active=True)
    if connection.vendor == "postgresql":
        from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
        vector = SearchVector("title", weight="A") + SearchVector("tags", weight="A") + SearchVector("content", weight="B")
        terms = " OR ".join(words(query)) or query
        hits = (qs.annotate(rank=SearchRank(vector, SearchQuery(terms, search_type="websearch", config="english")))
                .filter(rank__gt=0.01).order_by("-rank")[:limit])
    else:
        cond = Q()
        for w in words(query):
            cond |= Q(title__icontains=w) | Q(content__icontains=w) | Q(tags__icontains=w)
        hits = qs.filter(cond)[:limit] if cond else []
    return [{"title": a.title, "content": a.content[:1500]} for a in hits]


def remember(session, items):
    """Keep what Nest just suggested (from any mode) so that \"add the 2nd one\" can be understood later."""
    if session is not None and items:
        session.suggested = items[:6]
        session.save(update_fields=["suggested"])


def pick_color(product, wanted=""):
    return wanted.lower() if wanted and wanted.lower() in product.colors else product.colors[0]


def search_products(query="", category="", room="", color="", max_price=None, limit=6):
    offers = active_offers()
    qs = Product.objects.filter(active=True).select_related("category")
    terms = words(" ".join([query or "", category or "", room or ""]))
    out = []
    for p in qs:
        text = f"{p.name} {p.category.name} {p.room} {p.description} {' '.join(p.colors)}".lower()
        score = sum(1 for t in terms if t in text or t.rstrip("s") in text)
        if terms and not score:
            continue
        if color and color.lower() not in p.colors:
            continue
        price = p.price - p.price * offer_percent(p, offers) // 100
        if max_price and price > int(max_price):
            continue
        out.append((score, price, p))
    out.sort(key=lambda r: (-r[0], r[1]))
    return [{"id": p.id, "name": p.name, "slug": p.slug, "category": p.category.name, "room": p.room,
             "price": p.price, "sale_price": price, "colors": p.colors, "in_stock": p.stock,
             "description": p.description[:200]} for _, price, p in out[:limit]]


def list_offers():
    now = timezone.now()
    coupons = Coupon.objects.filter(active=True).filter(Q(valid_until__isnull=True) | Q(valid_until__gte=now))
    return {"offers": [{"title": o.title, "percent": o.percent, "description": o.description,
                        "applies_to": o.product.name if o.product else (o.category.name if o.category else "selected items"),
                        "ends": o.ends.date().isoformat() if o.ends else None} for o in active_offers()],
            "coupons": [{"code": c.code, "description": c.description,
                         "discount": f"{c.value}%" if c.kind == "percent" else f"₹{c.value}",
                         "min_order": c.min_order} for c in coupons if not c.max_uses or c.used < c.max_uses]}


def check_items(items):
    """Validate items the model wants to add; return clean items or raise ValueError with a reason."""
    clean = []
    for it in items or []:
        try:
            p = Product.objects.get(pk=int(it.get("product_id")), active=True)
            qty = int(it.get("qty") or 1)
        except (Product.DoesNotExist, TypeError, ValueError):
            raise ValueError("Unknown product. Search the catalog first and use its id.")
        color = str(it.get("color") or p.colors[0]).lower()
        if color not in p.colors:
            raise ValueError(f"{p.name} comes in: {', '.join(p.colors)}.")
        if not 1 <= qty <= 20:
            raise ValueError("Quantity must be 1 to 20.")
        if p.stock < qty:
            raise ValueError(f"Only {p.stock} of {p.name} in stock.")
        clean.append({"product_id": p.id, "name": p.name, "color": color, "qty": qty,
                      "unit_price": p.price - p.price * offer_percent(p, active_offers()) // 100})
    if not clean:
        raise ValueError("No items given.")
    return clean


def run_tool(request, chat, name, args, actions):
    user = request.user if request.user.is_authenticated else None
    try:
        if name == "search_products":
            found = search_products(**{k: args.get(k) for k in ["query", "category", "room", "color", "max_price"]})
            remember(chat, [{"product_id": f["id"], "color": f["colors"][0] if not args.get("color") or str(args["color"]).lower() not in f["colors"] else str(args["color"]).lower()} for f in found[:4]])
            return {"products": found}
        if name == "list_offers":
            return list_offers()
        if name == "search_knowledge":
            hits = search_knowledge(str(args.get("query", "")))
            return {"articles": hits} if hits else {"articles": [], "note": "Nothing in the knowledge base."}
        if name in ("my_orders", "my_addresses", "propose_order") and not user:
            return {"error": "The customer is not signed in. Ask them to log in first."}
        if name == "my_orders":
            return {"orders": [order_data(o, full=False) for o in user.orders.prefetch_related("items", "events")[:5]]}
        if name == "my_addresses":
            return {"addresses": [{"id": a.id, "text": str(a)} for a in user.addresses.order_by("-id")]}
        if name == "propose_add_to_cart":
            items = check_items(args.get("items"))
            act = PendingAction.objects.create(session=chat, kind="add_to_cart", payload={"items": items})
            actions.append(act)
            return {"status": "Waiting for the customer to press Confirm. Nothing is added yet.", "items": items}
        if name == "propose_order":
            items = check_items(args.get("items"))
            address = user.addresses.filter(pk=args.get("address_id")).first()
            if not address:
                return {"error": "Address not found. Call my_addresses, or ask the customer to add one in My Account."}
            method = "razorpay" if args.get("payment_method") == "online" else "cod"
            act = PendingAction.objects.create(session=chat, kind="place_order", payload={
                "items": items, "address_id": address.id, "address": str(address), "payment_method": method})
            actions.append(act)
            return {"status": "Waiting for the customer to press Confirm. The order is not placed yet.",
                    "items": items, "address": str(address), "payment_method": method,
                    "note": "Final total including tax and shipping is shown on confirmation."}
        return {"error": f"Unknown tool {name}"}
    except ValueError as e:
        return {"error": str(e)}


def fresh(actions_qs):
    return actions_qs.filter(status="pending", created__gte=timezone.now() - timedelta(minutes=30))


TOOLS = [
    {"type": "function", "function": {
        "name": "search_products",
        "description": "Search the NESTIQUE catalog. Use for any question about products, prices, colours, stock or recommendations.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Keywords, e.g. 'sofa', 'study', 'lamp'"},
            "category": {"type": "string"}, "room": {"type": "string"},
            "color": {"type": "string"}, "max_price": {"type": "integer", "description": "Budget in rupees"}}}}},
    {"type": "function", "function": {
        "name": "list_offers", "description": "Current offers and coupon codes.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "search_knowledge",
        "description": "Search store policies and help articles: delivery, shipping, returns, warranty, payment, care, assembly, contact.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "my_orders", "description": "The signed-in customer's own recent orders with tracking.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "my_addresses", "description": "The signed-in customer's saved delivery addresses.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "propose_add_to_cart",
        "description": "Show the customer a Confirm button to add items to their cart. Nothing is added until they confirm.",
        "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {
            "type": "object", "properties": {"product_id": {"type": "integer"}, "color": {"type": "string"},
                                             "qty": {"type": "integer"}}, "required": ["product_id", "qty"]}}},
            "required": ["items"]}}},
    {"type": "function", "function": {
        "name": "propose_order",
        "description": "Show the signed-in customer an order summary with a Confirm button. Needs an address id from my_addresses. Nothing is ordered until they confirm.",
        "parameters": {"type": "object", "properties": {
            "items": {"type": "array", "items": {"type": "object", "properties": {
                "product_id": {"type": "integer"}, "color": {"type": "string"}, "qty": {"type": "integer"}},
                "required": ["product_id", "qty"]}},
            "address_id": {"type": "integer"},
            "payment_method": {"type": "string", "enum": ["cod", "online"]}},
            "required": ["items", "address_id", "payment_method"]}}},
]
