"""Create or update the admin account from ADMIN_EMAIL and ADMIN_PASSWORD.

Does nothing unless both are set. Refuses a weak password. Run it from the build or by hand:
    python manage.py create_admin_from_env
The password is read from the environment only and is never printed or logged.
"""
import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from apps.accounts.models import User

OBVIOUS = ("changeme", "change-me", "password", "admin", "nestique", "welcome", "qwerty", "letmein", "12345")
MIN_LENGTH_ONLINE = 12


def weakness(password, email=""):
    """Why this password is not acceptable for the admin, or an empty string."""
    low = password.lower()
    if any(word in low for word in OBVIOUS):
        return "it contains an obvious word such as 'password', 'changeme', 'admin' or the store name"
    if email and email.split("@")[0].lower() in low:
        return "it contains the email name"
    if settings.PRODUCTION and len(password) < MIN_LENGTH_ONLINE:
        return f"it must have at least {MIN_LENGTH_ONLINE} characters"
    try:
        validate_password(password)
    except ValidationError as e:
        return " ".join(e.messages)
    return ""


class Command(BaseCommand):
    help = "Create or update the admin user from ADMIN_EMAIL and ADMIN_PASSWORD (only if both are set)"

    def handle(self, *args, **opts):
        email = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
        password = os.getenv("ADMIN_PASSWORD") or ""
        if not email or not password:
            self.stdout.write("ADMIN_EMAIL and ADMIN_PASSWORD are not both set: no admin account changed.")
            return
        try:
            validate_email(email)
        except ValidationError:
            raise CommandError("ADMIN_EMAIL is not a valid email address.")
        problem = weakness(password, email)
        if problem:
            raise CommandError(f"ADMIN_PASSWORD was refused: {problem}. Use a long, unique password.")
        user = User.objects.filter(email__iexact=email).first()
        created = user is None
        if created:
            User.objects.create_superuser(email=email, password=password, name="Store Admin")
        else:
            user.set_password(password)
            user.is_staff = user.is_superuser = user.is_active = user.email_verified = True
            user.save()
        self.stdout.write(self.style.SUCCESS(f"Admin account {'created' if created else 'updated'}: {email}"))
