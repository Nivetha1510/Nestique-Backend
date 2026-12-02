"""Email backend that sends through Brevo's HTTPS API (POST /v3/smtp/email), for hosts that block SMTP ports.

Used only when BREVO_API_KEY is set (see settings.py). The key travels only in the "api-key" header and is never put
in a log line or an error message. The sender is the message's from_email (Django fills in DEFAULT_FROM_EMAIL).
The Brevo sender address must be a verified sender in your Brevo account.
"""
import json
import logging
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

log = logging.getLogger("nestique")
API_URL = "https://api.brevo.com/v3/smtp/email"


class BrevoError(Exception):
    pass


def _person(value):
    name, address = parseaddr(value)
    person = {"email": address}
    if name:
        person["name"] = name
    return person


class BrevoEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = (getattr(settings, "BREVO_API_KEY", "") or "").strip()

    def payload(self, message):
        data = {"sender": _person(message.from_email or settings.DEFAULT_FROM_EMAIL),
                "to": [_person(a) for a in message.to],
                "subject": message.subject}
        if message.cc:
            data["cc"] = [_person(a) for a in message.cc]
        if message.bcc:
            data["bcc"] = [_person(a) for a in message.bcc]
        if message.reply_to:
            data["replyTo"] = _person(message.reply_to[0])
        html = next((c for c, kind in getattr(message, "alternatives", []) if kind == "text/html"), None)
        if html is not None:
            data["htmlContent"] = html
            if message.body:
                data["textContent"] = message.body
        elif message.content_subtype == "html":
            data["htmlContent"] = message.body
        else:
            data["textContent"] = message.body
        return data

    def send_one(self, message):
        request = urllib.request.Request(
            API_URL, data=json.dumps(self.payload(message)).encode("utf-8"), method="POST",
            headers={"api-key": self.api_key, "accept": "application/json", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20):
                pass
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("message", "")
            except Exception:
                detail = ""
            raise BrevoError(f"Brevo refused the email (HTTP {e.code}): {detail[:200]}") from None
        except Exception as e:  # network trouble: name the kind of error only
            raise BrevoError(f"Could not reach Brevo ({e.__class__.__name__})") from None

    def send_messages(self, email_messages):
        if not self.api_key:
            if self.fail_silently:
                return 0
            raise BrevoError("BREVO_API_KEY is not set")
        sent = 0
        for message in email_messages:
            if not message.recipients():
                continue
            try:
                self.send_one(message)
                sent += 1
            except BrevoError as e:
                log.error("Email failed through Brevo: %s", e)
                if not self.fail_silently:
                    raise
        return sent
