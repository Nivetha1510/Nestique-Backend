import logging

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from rest_framework.exceptions import Throttled

log = logging.getLogger("nestique")


def rate_limit(key: str, limit: int, seconds: int):
    """Allow `limit` calls per `seconds` for a key, otherwise raise HTTP 429."""
    k = f"rl:{key}"
    if cache.add(k, 1, seconds):
        return
    try:
        count = cache.incr(k)
    except ValueError:
        cache.set(k, 1, seconds)
        return
    if count > limit:
        raise Throttled(detail="Too many attempts. Please wait a few minutes and try again.")


def ip(request) -> str:
    return request.META.get("REMOTE_ADDR", "")


def notify(to, subject: str, body: str) -> bool:
    """Send an email; return False instead of crashing if the mail server fails."""
    recipients = [to] if isinstance(to, str) else list(to)
    recipients = [r for r in recipients if r]
    if not recipients:
        return False
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, recipients)
        return True
    except Exception:
        log.exception("Email failed: %s", subject)
        return False


def media_exists(relative: str) -> bool:
    """Is there a media file at this path (like "site/hero.jpg")? Works for the local folder and for the S3/R2 bucket."""
    from django.core.files.storage import default_storage
    try:
        return default_storage.exists(relative)
    except Exception:  # the bucket could not be reached: treat the file as missing instead of crashing a command
        log.warning("Could not check the media file %s", relative)
        return False


def media_save(relative: str, data: bytes) -> str:
    """Write a media file at exactly this path, replacing an older one. Works for local storage and S3/R2."""
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage
    if default_storage.exists(relative):
        default_storage.delete(relative)
    return default_storage.save(relative, ContentFile(data))
