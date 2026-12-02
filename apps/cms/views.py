from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.payments.razorpay import payments_enabled

from .models import FooterLink, NavItem, Page, SiteSettings, Testimonial

SETTINGS_FIELDS = ["brand", "tagline", "logo_url", "announcement", "email", "phone", "address", "social",
                   "footer_about", "copyright", "demo_banner", "preview_note", "tax_percent", "shipping_fee", "free_shipping_over",
                   "agent_name", "agent_greeting", "otp_for_google"]


def testimonial_data(t):
    verified = t.purchase_id is not None
    product = t.product if t.product and t.product.active else None
    return {"name": t.name, "role": t.role, "quote": t.quote, "rating": t.rating, "verified": verified, "photo_url": t.photo_url,
            "is_sample": t.is_sample and not verified,
            "product": {"slug": product.slug, "name": product.name} if product else None}


@api_view(["GET"])
def site(request):
    s = SiteSettings.load()
    footer = {}
    for link in FooterLink.objects.filter(visible=True):
        footer.setdefault(link.column, []).append({"label": link.label, "url": link.url})
    return Response({
        "settings": {f: getattr(s, f) for f in SETTINGS_FIELDS},
        "nav": [{"label": n.label, "url": n.url} for n in NavItem.objects.filter(visible=True)],
        "footer": [{"title": k, "links": v} for k, v in footer.items()],
        "testimonials": [testimonial_data(t) for t in Testimonial.objects.filter(visible=True).select_related("product")],
        "payments_enabled": payments_enabled(),
        "google_client_id": settings.GOOGLE_CLIENT_ID,  # public by design
    })


@api_view(["GET"])
def page(request, slug):
    p = get_object_or_404(Page, slug=slug)
    return Response({"slug": p.slug, "title": p.title, "meta_description": p.meta_description,
                     "sections": [{"id": s.id, "kind": s.kind, "content": s.content}
                                  for s in p.sections.filter(visible=True)]})
