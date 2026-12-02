from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.orders.pricing import active_offers, offer_percent

from .models import Category, Product


def product_data(p, offers):
    pct = offer_percent(p, offers)
    return {"id": p.id, "slug": p.slug, "name": p.name, "category": p.category.name, "category_slug": p.category.slug,
            "room": p.room, "description": p.description, "price": p.price, "sale_price": p.price - p.price * pct // 100,
            "offer_percent": pct, "stock": p.stock, "colors": p.colors, "shape": p.shape, "model_url": p.model_url,
            "featured": p.featured,
            "images": [{"url": i.url, "alt": i.alt or p.name, "source": i.source} for i in p.images.all()]}


@api_view(["GET"])
def categories(request):
    return Response([{"id": c.id, "name": c.name, "slug": c.slug, "description": c.description, "image_url": c.image_url,
                      "count": c.products.filter(active=True).count()} for c in Category.objects.filter(active=True)])


@api_view(["GET"])
def products(request):
    qs = Product.objects.filter(active=True, category__active=True).select_related("category").prefetch_related("images")
    if c := request.query_params.get("category"):
        qs = qs.filter(category__slug=c)
    if q := request.query_params.get("q"):
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q) | Q(category__name__icontains=q))
    offers = active_offers()
    return Response([product_data(p, offers) for p in qs])


@api_view(["GET"])
def product(request, slug):
    p = get_object_or_404(Product.objects.select_related("category"), slug=slug, active=True)
    return Response(product_data(p, active_offers()))


@api_view(["GET"])
def offers(request):
    return Response([{"id": o.id, "title": o.title, "description": o.description, "percent": o.percent,
                      "image_url": o.image_url, "ends": o.ends.isoformat() if o.ends else None,
                      "category_slug": o.category.slug if o.category else "",
                      "product_slug": o.product.slug if o.product else ""} for o in active_offers()])
