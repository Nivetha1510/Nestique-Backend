from django.conf import settings
from django.db import models

STATUSES = [
    ("placed", "Placed"), ("confirmed", "Confirmed"), ("packed", "Packed"), ("shipped", "Shipped"),
    ("out_for_delivery", "Out for delivery"), ("delivered", "Delivered"), ("cancelled", "Cancelled"),
]
STATUS_LABEL = dict(STATUSES)


class Order(models.Model):
    number = models.CharField(max_length=20, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    name = models.CharField(max_length=120)
    email = models.EmailField()
    phone = models.CharField(max_length=20)
    address = models.TextField()
    subtotal = models.PositiveIntegerField()
    offer_discount = models.PositiveIntegerField(default=0)
    coupon_code = models.CharField(max_length=30, blank=True)
    coupon_discount = models.PositiveIntegerField(default=0)
    tax = models.PositiveIntegerField(default=0)
    shipping = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField()
    payment_method = models.CharField(max_length=10, choices=[("cod", "Cash on delivery"), ("razorpay", "Online (Razorpay)")])
    payment_status = models.CharField(max_length=10, default="pending")
    status = models.CharField(max_length=20, choices=STATUSES, default="placed")
    courier = models.CharField(max_length=80, blank=True)
    tracking_number = models.CharField(max_length=80, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", null=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=30)
    qty = models.PositiveIntegerField()
    price = models.PositiveIntegerField(help_text="List price at purchase")
    unit_price = models.PositiveIntegerField(help_text="Price after offer at purchase")


class TrackingEvent(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    status = models.CharField(max_length=20, choices=STATUSES)
    note = models.CharField(max_length=255, blank=True)
    location = models.CharField(max_length=120, blank=True)
    by = models.CharField(max_length=120, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "id"]
