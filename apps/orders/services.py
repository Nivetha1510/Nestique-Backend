import secrets
from collections import defaultdict

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.catalog.models import Product
from apps.common import notify
from apps.payments.razorpay import create_razorpay_order, payments_enabled
from apps.promotions.models import Coupon

from .models import STATUS_LABEL, Order, OrderItem, TrackingEvent
from .pricing import quote


def new_number():
    return f"NQ{timezone.localtime():%y%m%d}{secrets.randbelow(100_000):05d}"


@transaction.atomic
def place_order(user, raw_lines, address, method, coupon_code=""):
    """Check stock, lock it, price everything on the server and create the order."""
    if method not in ("cod", "razorpay"):
        raise ValidationError("Please choose a payment method.")
    if method == "razorpay" and not payments_enabled():
        raise ValidationError("Online payment is not set up yet. Please choose Cash on Delivery.")
    if not raw_lines:
        raise ValidationError("Your cart is empty.")
    ids = {int(line["product_id"]) for line in raw_lines}
    products = {p.id: p for p in Product.objects.select_for_update().filter(id__in=ids, active=True)}
    lines, need = [], defaultdict(int)
    for line in raw_lines:
        p = products.get(int(line["product_id"]))
        if not p:
            raise ValidationError("A product in your order is no longer available.")
        qty = int(line["qty"])
        if not 1 <= qty <= 20:
            raise ValidationError("Quantity must be between 1 and 20.")
        if line["color"] not in p.colors:
            raise ValidationError(f"{p.name} is not available in {line['color']}.")
        lines.append({"product": p, "color": line["color"], "qty": qty})
        need[p.id] += qty
    for pid, qty in need.items():
        if products[pid].stock < qty:
            left = products[pid].stock
            raise ValidationError(f"Only {left} left of {products[pid].name}." if left else f"{products[pid].name} is out of stock.")

    q = quote(lines, coupon_code)
    if coupon_code and not q["coupon_code"]:
        raise ValidationError(q["coupon_message"] or "This coupon is not valid.")
    if q["coupon_code"]:
        used = (Coupon.objects.filter(code=q["coupon_code"]).filter(Q(max_uses=0) | Q(used__lt=F("max_uses")))
                .update(used=F("used") + 1))
        if not used:
            raise ValidationError("This coupon has been fully used.")
    for pid, qty in need.items():
        Product.objects.filter(pk=pid).update(stock=F("stock") - qty)

    order = Order.objects.create(
        number=new_number(), user=user, name=address.full_name, email=user.email, phone=address.phone,
        address=str(address), subtotal=q["subtotal"], offer_discount=q["offer_discount"],
        coupon_code=q["coupon_code"], coupon_discount=q["coupon_discount"], tax=q["tax"],
        shipping=q["shipping"], total=q["total"], payment_method=method,
    )
    OrderItem.objects.bulk_create(OrderItem(order=order, product_id=i["product_id"], name=i["name"], color=i["color"],
                                            qty=i["qty"], price=i["price"], unit_price=i["unit_price"]) for i in q["items"])
    TrackingEvent.objects.create(order=order, status="placed", note="Order placed", by="Customer")
    payment = create_razorpay_order(order) if method == "razorpay" else None
    if method == "cod":
        transaction.on_commit(lambda: send_confirmation(order))
    return order, payment


def send_confirmation(order):
    lines = "\n".join(f"- {i.qty} x {i.name} ({i.color}): ₹{i.unit_price * i.qty:,}" for i in order.items.all())
    notify(order.email, f"Order {order.number} confirmed",
           f"Hi {order.name},\n\nThank you for shopping with NESTIQUE.\n\n{lines}\n\nTotal: ₹{order.total:,}\n"
           f"Payment: {order.get_payment_method_display()}\n\nTrack your order any time on our website.")


@transaction.atomic
def update_status(order, status, note="", location="", courier=None, tracking_number=None, by="Admin"):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if status not in STATUS_LABEL:
        raise ValidationError("Unknown status.")
    if order.status == "cancelled" and status != "cancelled":
        raise ValidationError("A cancelled order cannot be reopened.")
    changed = status != order.status
    if changed and status == "cancelled":
        for item in order.items.exclude(product=None):  # give stock back
            Product.objects.filter(pk=item.product_id).update(stock=F("stock") + item.qty)
    if courier is not None:
        order.courier = courier.strip()
    if tracking_number is not None:
        order.tracking_number = tracking_number.strip()
    order.status = status
    order.save()
    if changed or note or location:
        TrackingEvent.objects.create(order=order, status=status, note=note.strip(), location=location.strip(), by=by)
    if changed:
        extra = f"\nCourier: {order.courier}\nTracking number: {order.tracking_number}" if order.tracking_number else ""
        transaction.on_commit(lambda: notify(
            order.email, f"Order {order.number}: {STATUS_LABEL[status]}",
            f"Hi {order.name},\n\nYour order {order.number} is now: {STATUS_LABEL[status]}.{extra}\n{note}"))
    return order


def order_data(o, full=True):
    data = {"number": o.number, "status": o.status, "status_label": STATUS_LABEL[o.status], "total": o.total,
            "created": o.created.isoformat(), "payment_method": o.payment_method, "payment_status": o.payment_status,
            "courier": o.courier, "tracking_number": o.tracking_number,
            "items": [{"name": i.name, "color": i.color, "qty": i.qty, "unit_price": i.unit_price, "price": i.price,
                       "product_id": i.product_id} for i in o.items.all()]}
    if full:
        data.update(name=o.name, email=o.email, phone=o.phone, address=o.address, subtotal=o.subtotal,
                    offer_discount=o.offer_discount, coupon_code=o.coupon_code, coupon_discount=o.coupon_discount,
                    tax=o.tax, shipping=o.shipping)
    data["events"] = [{"status": e.status, "label": STATUS_LABEL[e.status], "note": e.note, "location": e.location,
                       "created": e.created.isoformat()} for e in o.events.all()]
    return data
