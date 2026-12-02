from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.models import Address
from apps.accounts.views import create_address
from apps.cart.services import cart_lines, get_cart
from apps.catalog.models import Product
from apps.cms.models import Testimonial
from apps.common import ip, rate_limit

from .models import Order
from .services import order_data, place_order


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def checkout(request):
    rate_limit(f"checkout:{request.user.id}", 10, 600)
    cart = get_cart(request)
    lines = cart_lines(cart)
    if not lines:
        raise ValidationError("Your cart is empty.")
    if request.data.get("address_id"):
        address = get_object_or_404(Address, pk=request.data["address_id"], user=request.user)
    else:
        address = create_address(request.user, request.data.get("address") or {})
    order, payment = place_order(
        request.user, [{"product_id": l["product"].id, "color": l["color"], "qty": l["qty"]} for l in lines],
        address, request.data.get("payment_method"), cart.coupon_code)
    cart.items.all().delete()
    cart.coupon_code = ""
    cart.save()
    return Response({"order": order_data(order), "payment": payment}, status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def mine(request):
    return Response([order_data(o, full=False) for o in request.user.orders.prefetch_related("items", "events")])


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def detail(request, number):
    order = get_object_or_404(Order, number=number, user=request.user)
    data = order_data(order)
    slugs = dict(Product.objects.filter(id__in=[i["product_id"] for i in data["items"]], active=True).values_list("id", "slug"))
    for item in data["items"]:
        item["slug"] = slugs.get(item["product_id"], "")
    data["reviews"] = {r.product_id: "published" if r.visible else "pending" for r in order.reviews.exclude(product=None)}
    return Response(data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def review(request, number):
    """A customer's review of one product in their delivered order. It stays hidden until an admin approves it."""
    rate_limit(f"review:{request.user.id}", 20, 600)
    order = get_object_or_404(Order, number=number, user=request.user)
    if order.status != "delivered":
        raise ValidationError("You can review items once the order has been delivered.")
    try:
        product_id, rating = int(request.data.get("product_id")), int(request.data.get("rating"))
    except (TypeError, ValueError):
        raise ValidationError("Choose a product and a rating.")
    if not 1 <= rating <= 5:
        raise ValidationError("Rating must be from 1 to 5.")
    text = " ".join(str(request.data.get("quote", "")).split())
    if not 10 <= len(text) <= 500:
        raise ValidationError("Write between 10 and 500 characters.")
    item = order.items.filter(product_id=product_id).select_related("product").first()
    if not item or not item.product:
        raise ValidationError("That product is not part of this order.")
    words = (request.user.name or order.name).split()
    name = f"{words[0]} {words[-1][0].upper()}." if len(words) > 1 else (words[0] if words else "Customer")
    city = next((a.city for a in Address.objects.filter(user=request.user) if str(a) == order.address), "")
    _, created = Testimonial.objects.get_or_create(
        purchase=order, product=item.product,
        defaults={"name": name[:80], "role": city[:80], "quote": text, "rating": rating, "is_sample": False, "visible": False})
    if not created:
        raise ValidationError("You have already reviewed this product for this order.")
    return Response({"status": "pending"}, status=201)


@api_view(["GET"])
def track(request):
    rate_limit(f"track:{ip(request)}", 30, 600)
    number = str(request.query_params.get("number", "")).strip().upper()
    email = str(request.query_params.get("email", "")).strip()
    order = Order.objects.filter(number=number, email__iexact=email).first() if number and email else None
    if not order:
        raise ValidationError("No order found with that number and email.")
    return Response(order_data(order, full=False))
