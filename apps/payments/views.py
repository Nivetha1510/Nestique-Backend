import hmac
import json

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.orders.models import Order, TrackingEvent
from apps.orders.services import order_data, send_confirmation

from .models import Payment
from .razorpay import sign


@transaction.atomic
def mark_paid(payment, payment_id, signature=""):
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == "paid":
        return payment.order
    payment.status = "paid"
    payment.razorpay_payment_id = payment_id
    payment.signature = signature
    payment.save()
    order = payment.order
    order.payment_status = "paid"
    if order.status == "placed":
        order.status = "confirmed"
    order.save()
    TrackingEvent.objects.create(order=order, status=order.status, note="Payment received", by="Razorpay")
    transaction.on_commit(lambda: send_confirmation(order))
    return order


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def verify(request):
    order = get_object_or_404(Order, number=request.data.get("order_number"), user=request.user)
    payment = getattr(order, "payment", None)
    rp_order = str(request.data.get("razorpay_order_id", ""))
    payment_id = str(request.data.get("razorpay_payment_id", ""))
    signature = str(request.data.get("razorpay_signature", ""))
    expected = sign(settings.RAZORPAY_KEY_SECRET, f"{rp_order}|{payment_id}".encode()) if payment else ""
    if not payment or rp_order != payment.razorpay_order_id or not hmac.compare_digest(expected, signature):
        raise ValidationError("We could not verify this payment. If money was deducted, contact us with your order number.")
    return Response(order_data(mark_paid(payment, payment_id, signature)))


@csrf_exempt
@require_POST
def webhook(request):
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    given = request.headers.get("X-Razorpay-Signature", "")
    if not secret or not hmac.compare_digest(sign(secret, request.body), given):
        return HttpResponseBadRequest("bad signature")
    try:
        event = json.loads(request.body)
        entity = event["payload"]["payment"]["entity"]
    except (ValueError, KeyError):
        return HttpResponse("ignored")
    payment = Payment.objects.filter(razorpay_order_id=entity.get("order_id")).first()
    if payment and event.get("event") in ("payment.captured", "order.paid"):
        mark_paid(payment, entity.get("id", ""))
    elif payment and event.get("event") == "payment.failed" and payment.status != "paid":
        payment.status = "failed"
        payment.save()
        Order.objects.filter(pk=payment.order_id).update(payment_status="failed")
    return HttpResponse("ok")
