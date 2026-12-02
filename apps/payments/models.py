from django.db import models


class Payment(models.Model):
    order = models.OneToOneField("orders.Order", on_delete=models.CASCADE, related_name="payment")
    razorpay_order_id = models.CharField(max_length=60, unique=True)
    razorpay_payment_id = models.CharField(max_length=60, blank=True)
    signature = models.CharField(max_length=200, blank=True)
    amount = models.PositiveIntegerField()
    status = models.CharField(max_length=12, default="created")
    created = models.DateTimeField(auto_now_add=True)
