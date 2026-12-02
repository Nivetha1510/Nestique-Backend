from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.middleware.csrf import CsrfViewMiddleware
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.cms.models import SiteSettings
from apps.common import ip, notify, rate_limit

from .models import ContactMessage, NewsletterSubscriber


@api_view(["POST"])
def contact(request):
    rate_limit(f"contact:{ip(request)}", 5, 3600)
    d = {k: str(request.data.get(k, "")).strip() for k in ["name", "email", "subject", "message"]}
    if len(d["name"]) < 2 or len(d["message"]) < 5:
        raise ValidationError("Please enter your name and a message.")
    try:
        validate_email(d["email"])
    except DjangoValidationError:
        raise ValidationError({"email": ["Please enter a valid email address."]})
    msg = ContactMessage.objects.create(**{k: v[:2000] for k, v in d.items()})
    notify(settings.STORE_EMAIL or SiteSettings.load().email, f"New enquiry: {msg.subject or msg.name}",
           f"From: {msg.name} <{msg.email}>\n\n{msg.message}")
    notify(msg.email, "We received your message",
           f"Hi {msg.name},\n\nThanks for contacting NESTIQUE. We will reply soon.\n\nYour message:\n{msg.message}")
    return Response({"ok": True}, status=201)


def require_csrf(request):
    """DRF only checks the CSRF token for logged-in users; the footer form is used by anyone, so check it here."""
    check = CsrfViewMiddleware(lambda r: None)
    check.process_request(request._request)
    if check.process_view(request._request, None, (), {}):
        raise PermissionDenied("Please reload the page and try again.")


@api_view(["POST"])
def newsletter(request):
    require_csrf(request)
    rate_limit(f"newsletter:{ip(request)}", 8, 3600)
    email = str(request.data.get("email", "")).strip().lower()
    try:
        if len(email) > 254:
            raise DjangoValidationError("too long")
        validate_email(email)
    except DjangoValidationError:
        raise ValidationError({"email": ["Please enter a valid email address."]})
    sub, created = NewsletterSubscriber.objects.get_or_create(email=email)
    if created:
        return Response({"ok": True, "message": "Thank you for subscribing! We will keep you inspired."}, status=201)
    if not sub.active:  # they ask to be subscribed again
        sub.active = True
        sub.save(update_fields=["active"])
        return Response({"ok": True, "message": "Welcome back! You are subscribed again."})
    return Response({"ok": True, "duplicate": True, "message": "You are already subscribed. Thank you!"})
