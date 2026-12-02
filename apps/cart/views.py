from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.catalog.models import Product
from apps.orders.pricing import quote

from .models import CartItem
from .services import MAX_QTY, add_item, cart_lines, get_cart


def cart_response(cart):
    lines = cart_lines(cart)
    data = quote(lines, cart.coupon_code if cart else "")
    for item, line in zip(data["items"], lines):
        item["item_id"] = line["item_id"]
    return Response(data)


def parse_qty(value):
    try:
        qty = int(value)
    except (TypeError, ValueError):
        raise ValidationError({"qty": ["Quantity must be a number."]})
    if not 0 <= qty <= MAX_QTY:
        raise ValidationError({"qty": [f"Quantity must be between 1 and {MAX_QTY}."]})
    return qty


@api_view(["GET"])
def cart(request):
    return cart_response(get_cart(request, create=False))


@api_view(["POST"])
def add(request):
    product = get_object_or_404(Product, pk=request.data.get("product_id"), active=True)
    color = str(request.data.get("color", ""))
    if color not in product.colors:
        raise ValidationError(f"{product.name} is not available in {color or 'that colour'}.")
    if product.stock < 1:
        raise ValidationError(f"{product.name} is out of stock.")
    c = get_cart(request)
    add_item(c, product, color, max(parse_qty(request.data.get("qty", 1)), 1))
    return cart_response(c)


@api_view(["PATCH", "DELETE"])
def item(request, pk):
    c = get_cart(request)
    it = get_object_or_404(CartItem, pk=pk, cart=c)
    qty = 0 if request.method == "DELETE" else parse_qty(request.data.get("qty"))
    if qty == 0:
        it.delete()
    else:
        it.qty = min(qty, max(it.product.stock, 1))
        it.save()
    return cart_response(c)


@api_view(["POST", "DELETE"])
def coupon(request):
    c = get_cart(request)
    if request.method == "DELETE":
        c.coupon_code = ""
        c.save()
        return cart_response(c)
    code = str(request.data.get("code", "")).strip().upper()
    data = quote(cart_lines(c), code)
    if not data["coupon_code"]:
        raise ValidationError(data["coupon_message"] or "This coupon is not valid.")
    c.coupon_code = code
    c.save()
    return cart_response(c)
