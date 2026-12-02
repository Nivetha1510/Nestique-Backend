from django.db import models


class Offer(models.Model):
    title = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)
    percent = models.PositiveSmallIntegerField()
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.CASCADE)
    category = models.ForeignKey("catalog.Category", null=True, blank=True, on_delete=models.CASCADE)
    image_url = models.CharField(max_length=500, blank=True)
    starts = models.DateTimeField(null=True, blank=True)
    ends = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.title


class Coupon(models.Model):
    code = models.CharField(max_length=30, unique=True)
    description = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=10, choices=[("percent", "Percent"), ("flat", "Flat amount")], default="percent")
    value = models.PositiveIntegerField()
    min_order = models.PositiveIntegerField(default=0)
    max_uses = models.PositiveIntegerField(default=0, help_text="0 means unlimited")
    used = models.PositiveIntegerField(default=0)
    valid_until = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.code
