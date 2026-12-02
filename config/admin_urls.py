"""Admin panel API. Every route needs a staff account."""
import csv
import io

from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from rest_framework import routers, serializers, viewsets
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from django.urls import include, path

from apps.agent.models import KnowledgeArticle
from apps.blog.models import Post
from apps.cart.models import CartItem
from apps.catalog.models import SHAPES, Category, Product, ProductImage
from apps.cms.models import FooterLink, MediaAsset, NavItem, Page, Section, SiteSettings, Testimonial
from apps.cms.views import SETTINGS_FIELDS
from apps.contact.models import ContactMessage, NewsletterSubscriber
from apps.orders.models import Order, OrderItem
from apps.orders.services import order_data, update_status
from apps.promotions.models import Coupon, Offer

ADMIN = [IsAdminUser]


def simple(model_cls, order=("id",), slug_from=None):
    class S(serializers.ModelSerializer):
        class Meta:
            model = model_cls
            fields = "__all__"

        def validate(self, attrs):
            if slug_from and not attrs.get("slug") and attrs.get(slug_from):
                attrs["slug"] = slugify(attrs[slug_from])[:50]
            return attrs

    if slug_from:
        S._declared_fields["slug"] = serializers.SlugField(required=False, allow_blank=True)

    class V(viewsets.ModelViewSet):
        queryset = model_cls.objects.all().order_by(*order)
        serializer_class = S
        permission_classes = ADMIN

        def get_queryset(self):
            qs = super().get_queryset()
            if model_cls is Section and self.request.query_params.get("page"):
                qs = qs.filter(page_id=self.request.query_params["page"])
            return qs

    return V


class ImageS(serializers.ModelSerializer):
    class Meta:
        model = ProductImage
        fields = ["url", "alt", "source", "order"]


class ProductS(serializers.ModelSerializer):
    images = ImageS(many=True, required=False)
    slug = serializers.SlugField(required=False, allow_blank=True)
    in_carts = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = "__all__"

    def get_in_carts(self, p):
        return p.cart_items.values("cart").distinct().count()

    def validate_colors(self, value):
        if not isinstance(value, list) or not value or not all(isinstance(c, str) and c.strip() for c in value):
            raise ValidationError("Add at least one colour.")
        return [c.strip().lower() for c in value]

    def validate_shape(self, value):
        if value not in SHAPES:
            raise ValidationError("Unknown 3D shape.")
        return value

    def validate(self, attrs):
        if not attrs.get("slug") and attrs.get("name"):
            base = slugify(attrs["name"])[:45] or "product"
            slug, n = base, 2
            while Product.objects.filter(slug=slug).exclude(pk=getattr(self.instance, "pk", None)).exists():
                slug, n = f"{base}-{n}", n + 1
            attrs["slug"] = slug
        return attrs

    def save_images(self, product, images):
        if images is None:
            return
        product.images.all().delete()
        ProductImage.objects.bulk_create(ProductImage(product=product, **{**img, "order": i}) for i, img in enumerate(images))

    def create(self, data):
        images = data.pop("images", None)
        product = super().create(data)
        self.save_images(product, images)
        return product

    def update(self, instance, data):
        images = data.pop("images", None)
        product = super().update(instance, data)
        self.save_images(product, images)
        return product


class ProductV(viewsets.ModelViewSet):
    queryset = Product.objects.select_related("category").prefetch_related("images").order_by("id")
    serializer_class = ProductS
    permission_classes = ADMIN

    def destroy(self, request, *args, **kwargs):
        p = self.get_object()
        if OrderItem.objects.filter(product=p).exists():  # keep order history intact
            p.active = False
            p.save()
            return Response(status=204)
        return super().destroy(request, *args, **kwargs)


class TestimonialS(serializers.ModelSerializer):
    verified = serializers.SerializerMethodField()

    class Meta:
        model = Testimonial
        fields = ["id", "name", "role", "quote", "rating", "photo_url", "is_sample", "visible", "order", "product", "verified"]
        validators = []  # the one-per-order rule concerns customer reviews, which cannot be re-pointed here

    def get_verified(self, t):
        return t.purchase_id is not None

    def validate(self, attrs):
        # a customer's own words stay as written: the admin may only show, hide or reorder them
        if self.instance and self.instance.purchase_id:
            return {k: v for k, v in attrs.items() if k in ("visible", "order")}
        return attrs


class TestimonialV(viewsets.ModelViewSet):
    queryset = Testimonial.objects.all().order_by("visible", "order", "id")
    serializer_class = TestimonialS
    permission_classes = ADMIN


router = routers.DefaultRouter()
router.register("products", ProductV)
router.register("testimonials", TestimonialV, basename="testimonials")
for name, model_cls, order, slug_from in [
    ("categories", Category, ("order", "id"), "name"), ("offers", Offer, ("-id",), None),
    ("coupons", Coupon, ("-id",), None),
    ("nav", NavItem, ("order", "id"), None), ("footer", FooterLink, ("column", "order", "id"), None),
    ("pages", Page, ("id",), "title"), ("sections", Section, ("order", "id"), None),
    ("posts", Post, ("-published_at",), "title"), ("knowledge", KnowledgeArticle, ("title",), None),
    ("messages", ContactMessage, ("-created",), None), ("newsletter", NewsletterSubscriber, ("-created",), None),
]:
    router.register(name, simple(model_cls, order, slug_from), basename=name)


@api_view(["GET"])
@permission_classes(ADMIN)
def newsletter_export(request):
    """Newsletter subscribers as a CSV file."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "subscribed", "active"])
    for sub in NewsletterSubscriber.objects.order_by("created"):
        email = sub.email if sub.email[0] not in "=+-@" else "'" + sub.email  # a spreadsheet must not read it as a formula
        writer.writerow([email, sub.created.strftime("%Y-%m-%d %H:%M"), "yes" if sub.active else "no"])
    res = HttpResponse(out.getvalue(), content_type="text/csv; charset=utf-8")
    res["Content-Disposition"] = 'attachment; filename="newsletter-subscribers.csv"'
    return res


@api_view(["GET", "PUT"])
@permission_classes(ADMIN)
def site_settings(request):
    s = SiteSettings.load()
    if request.method == "PUT":
        for f in SETTINGS_FIELDS:
            if f in request.data:
                setattr(s, f, request.data[f])
        try:
            s.full_clean()
        except Exception as e:
            raise ValidationError(getattr(e, "message_dict", str(e)))
        s.save()
    return Response({f: getattr(s, f) for f in SETTINGS_FIELDS})


ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".glb", ".mp4"}
LARGE = {".glb": "3D models", ".mp4": "videos"}  # these may be 25 MB, images 8 MB


@api_view(["POST"])
@permission_classes(ADMIN)
@parser_classes([MultiPartParser])
def upload(request):
    f = request.FILES.get("file")
    if not f:
        raise ValidationError("Choose a file.")
    ext = "." + f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
    if ext not in ALLOWED:
        raise ValidationError("Allowed files: JPG, PNG, WEBP, GIF, AVIF images, MP4 videos and GLB 3D models.")
    limit = 25 if ext in LARGE else 8
    if f.size > limit * 1024 * 1024:
        raise ValidationError(f"File is too large ({f.size / 1024 / 1024:.1f} MB). "
                              f"The limit for {LARGE.get(ext, 'images')} is {limit} MB.")
    asset = MediaAsset.objects.create(file=f, alt=request.data.get("alt", ""), source=request.data.get("source", ""))
    return Response({"id": asset.id, "url": asset.file.url}, status=201)


@api_view(["GET"])
@permission_classes(ADMIN)
def orders(request):
    qs = Order.objects.prefetch_related("items", "events")
    if s := request.query_params.get("status"):
        qs = qs.filter(status=s)
    if q := request.query_params.get("q"):
        qs = qs.filter(Q(number__icontains=q) | Q(name__icontains=q) | Q(email__icontains=q))
    return Response([order_data(o) for o in qs[:200]])


@api_view(["GET", "PATCH"])
@permission_classes(ADMIN)
def order(request, number):
    o = get_object_or_404(Order, number=number)
    if request.method == "PATCH":
        d = request.data
        o = update_status(o, d.get("status", o.status), str(d.get("note", "")), str(d.get("location", "")),
                          d.get("courier"), d.get("tracking_number"), by=request.user.name or request.user.email)
    return Response(order_data(o))


@api_view(["GET"])
@permission_classes(ADMIN)
def stats(request):
    live = Order.objects.exclude(status="cancelled")
    sold = (OrderItem.objects.filter(order__in=live).values("name")
            .annotate(units=Sum("qty")).order_by("-units"))
    carts = (CartItem.objects.values("product__name").annotate(carts=Count("cart", distinct=True), units=Sum("qty"))
             .order_by("-carts"))
    return Response({
        "orders": live.count(),
        "revenue": live.aggregate(t=Sum("total"))["t"] or 0,
        "paid_revenue": live.filter(payment_status="paid").aggregate(t=Sum("total"))["t"] or 0,
        "by_status": {r["status"]: r["n"] for r in Order.objects.values("status").annotate(n=Count("id"))},
        "units_sold": [{"name": r["name"], "units": r["units"]} for r in sold],
        "in_carts": [{"name": r["product__name"], "carts": r["carts"], "units": r["units"]} for r in carts],
        "low_stock": list(Product.objects.filter(active=True, stock__lte=5).values("id", "name", "stock")),
        "recent": [order_data(o, full=False) for o in Order.objects.prefetch_related("items", "events")[:5]],
        "messages_open": ContactMessage.objects.filter(handled=False).count(),
    })


urlpatterns = [
    path("settings", site_settings),
    path("upload", upload),
    path("orders-list", orders),
    path("orders-list/<str:number>", order),
    path("stats", stats),
    path("newsletter-export", newsletter_export),
    path("", include(router.urls)),
]
