from django.db import models

SHAPES = ["sofa", "armchair", "coffee_table", "chair", "desk", "lamp", "bookshelf", "bed", "plant", "dining_table"]


class Category(models.Model):
    name = models.CharField(max_length=80)
    slug = models.SlugField(unique=True)
    description = models.CharField(max_length=255, blank=True)
    image_url = models.CharField(max_length=500, blank=True)
    order = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class Product(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    room = models.CharField(max_length=60, blank=True)
    description = models.TextField(blank=True)
    price = models.PositiveIntegerField(help_text="Price in rupees")
    stock = models.PositiveIntegerField(default=0)
    colors = models.JSONField(default=list)
    shape = models.CharField(max_length=30, choices=[(s, s) for s in SHAPES], default="chair")
    model_url = models.CharField(max_length=500, blank=True, help_text="Optional .glb 3D model")
    featured = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    url = models.CharField(max_length=500)
    alt = models.CharField(max_length=200, blank=True)
    source = models.CharField(max_length=300, blank=True, help_text="Where the image came from")
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
