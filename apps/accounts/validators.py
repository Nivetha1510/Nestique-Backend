import re

from django.core.exceptions import ValidationError


class StrongPasswordValidator:
    def validate(self, password, user=None):
        missing = []
        if not re.search(r"[A-Z]", password):
            missing.append("an uppercase letter")
        if not re.search(r"[a-z]", password):
            missing.append("a lowercase letter")
        if not re.search(r"\d", password):
            missing.append("a number")
        if not re.search(r"[^A-Za-z0-9]", password):
            missing.append("a symbol")
        if missing:
            raise ValidationError("Password needs " + ", ".join(missing) + ".", code="weak_password")

    def get_help_text(self):
        return "Use at least 8 characters with uppercase, lowercase, a number and a symbol."
