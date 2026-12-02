from django.db import models

SECTION_KINDS = [
    "hero", "furnish_room", "story_build", "story_layers", "featured_products", "categories", "offers",
    "product_gallery", "features", "testimonials", "blog_latest", "cta_banner", "image_text", "rich_text",
    "contact_info", "contact_form",
]


class SiteSettings(models.Model):
    brand = models.CharField(max_length=60, default="NESTIQUE")
    tagline = models.CharField(max_length=120, default="Your Space. Your Story.")
    logo_url = models.CharField(max_length=500, blank=True)
    announcement = models.CharField(max_length=200, blank=True)
    email = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    social = models.JSONField(default=dict, blank=True)
    footer_about = models.TextField(blank=True)
    copyright = models.CharField(max_length=160, blank=True)
    preview_note = models.CharField(max_length=120, blank=True, default="Simplified 3D preview")
    # shown at the top of every page when not empty; clear it in the admin when the store is real
    demo_banner = models.CharField(max_length=300, blank=True,
                                   default="Demo store: products, prices and reviews are samples. No real orders are fulfilled.")
    otp_for_google = models.BooleanField(default=True)  # admins are always asked for the code
    tax_percent = models.PositiveSmallIntegerField(default=18)
    shipping_fee = models.PositiveIntegerField(default=499)
    free_shipping_over = models.PositiveIntegerField(default=25000)
    agent_name = models.CharField(max_length=60, default="Nest")
    agent_greeting = models.CharField(max_length=255, default="Hi! I'm Nest. Ask me about products, offers, delivery or your orders.")

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class NavItem(models.Model):
    label = models.CharField(max_length=60)
    url = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    visible = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "id"]


class FooterLink(models.Model):
    column = models.CharField(max_length=60)
    label = models.CharField(max_length=60)
    url = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    visible = models.BooleanField(default=True)

    class Meta:
        ordering = ["column", "order", "id"]


class Page(models.Model):
    slug = models.SlugField(unique=True)
    title = models.CharField(max_length=120)
    meta_description = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return self.title


class Section(models.Model):
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="sections")
    kind = models.CharField(max_length=30, choices=[(k, k) for k in SECTION_KINDS])
    label = models.CharField(max_length=80, blank=True, help_text="Name shown in the admin panel")
    order = models.PositiveIntegerField(default=0)
    visible = models.BooleanField(default=True)
    content = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["order", "id"]


class Testimonial(models.Model):
    name = models.CharField(max_length=80)
    role = models.CharField(max_length=80, blank=True)
    quote = models.TextField()
    rating = models.PositiveSmallIntegerField(default=5)
    photo_url = models.CharField(max_length=500, blank=True)
    is_sample = models.BooleanField(default=True, help_text="Shows a 'Sample' label until you add real reviews")
    visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="testimonials")
    # set only for a review sent by a customer from a delivered order ("order" above is the sort position)
    purchase = models.ForeignKey("orders.Order", null=True, blank=True, editable=False, on_delete=models.SET_NULL,
                                 related_name="reviews")

    class Meta:
        ordering = ["order", "id"]
        constraints = [models.UniqueConstraint(fields=["purchase", "product"], name="one_review_per_product_per_order")]


class MediaAsset(models.Model):
    file = models.FileField(upload_to="uploads/%Y/%m/")
    alt = models.CharField(max_length=200, blank=True)
    source = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True)
