"""All money maths happens here, on the server. Amounts are whole rupees."""
from django.db.models import Q
from django.utils import timezone

from apps.cms.models import SiteSettings
from apps.promotions.models import Coupon, Offer


def active_offers():
    now = timezone.now()
    return list(Offer.objects.filter(active=True)
                .filter(Q(starts__isnull=True) | Q(starts__lte=now))
                .filter(Q(ends__isnull=True) | Q(ends__gte=now)))


def offer_percent(product, offers):
    hits = [o.percent for o in offers if o.product_id == product.id or (o.category_id and o.category_id == product.category_id)]
    return min(max(hits, default=0), 90)


def sale_price(product, offers):
    return product.price - product.price * offer_percent(product, offers) // 100


def check_coupon(code, amount):
    """Return (coupon, discount, message)."""
    code = (code or "").strip()
    if not code:
        return None, 0, ""
    c = Coupon.objects.filter(code__iexact=code, active=True).first()
    if not c or (c.valid_until and c.valid_until < timezone.now()):
        return None, 0, "This coupon is not valid."
    if c.max_uses and c.used >= c.max_uses:
        return None, 0, "This coupon has been fully used."
    if amount < c.min_order:
        return None, 0, f"Add items worth ₹{c.min_order - amount:,} more to use {c.code}."
    discount = amount * min(c.value, 90) // 100 if c.kind == "percent" else min(c.value, amount)
    return c, discount, f"{c.code} applied."


def quote(lines, coupon_code=""):
    """lines: [{"product": Product, "color": str, "qty": int}]"""
    s = SiteSettings.load()
    offers = active_offers()
    items, subtotal, offer_discount = [], 0, 0
    for line in lines:
        p, qty = line["product"], line["qty"]
        pct = offer_percent(p, offers)
        unit = p.price - p.price * pct // 100
        subtotal += p.price * qty
        offer_discount += (p.price - unit) * qty
        items.append({"product_id": p.id, "name": p.name, "slug": p.slug, "shape": p.shape, "color": line["color"],
                      "qty": qty, "price": p.price, "unit_price": unit, "offer_percent": pct, "line_total": unit * qty,
                      "stock": p.stock, "image": p.images.first().url if p.images.exists() else ""})
    after_offer = subtotal - offer_discount
    coupon, coupon_discount, coupon_message = check_coupon(coupon_code, after_offer)
    taxable = after_offer - coupon_discount
    tax = round(taxable * s.tax_percent / 100)
    shipping = 0 if not items or taxable >= s.free_shipping_over else s.shipping_fee
    return {
        "items": items, "subtotal": subtotal, "offer_discount": offer_discount,
        "coupon_code": coupon.code if coupon else "", "coupon_discount": coupon_discount,
        "coupon_message": coupon_message, "tax_percent": s.tax_percent, "tax": tax, "shipping": shipping,
        "free_shipping_over": s.free_shipping_over, "total": taxable + tax + shipping,
        "count": sum(i["qty"] for i in items),
    }
