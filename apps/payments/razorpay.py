import hashlib
import hmac

import httpx
from django.conf import settings
from rest_framework.exceptions import ValidationError

from .models import Payment

API = "https://api.razorpay.com/v1"


def payments_enabled():
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def sign(secret, message: bytes):
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def create_razorpay_order(order):
    try:
        res = httpx.post(f"{API}/orders", auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET), timeout=20,
                         json={"amount": order.total * 100, "currency": "INR", "receipt": order.number})
        res.raise_for_status()
        rp = res.json()
    except httpx.HTTPError:
        # raising here rolls back the whole order, including stock
        raise ValidationError("The payment gateway did not respond. Please try again or choose Cash on Delivery.")
    Payment.objects.create(order=order, razorpay_order_id=rp["id"], amount=order.total)
    return {"key": settings.RAZORPAY_KEY_ID, "razorpay_order_id": rp["id"], "amount": order.total * 100,
            "currency": "INR", "order_number": order.number,
            "prefill": {"name": order.name, "email": order.email, "contact": order.phone}}
