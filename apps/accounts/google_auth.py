"""Server-side check of a Google sign-in token.

google-auth needs something to download Google's public keys with. We pass it a small adapter over
httpx, which the project already uses, so the "requests" package is not needed.
"""
import httpx
from django.conf import settings
from google.auth import exceptions, transport
from google.oauth2 import id_token

ISSUERS = ("accounts.google.com", "https://accounts.google.com")


class _Response(transport.Response):
    def __init__(self, response):
        self._response = response

    @property
    def status(self):
        return self._response.status_code

    @property
    def headers(self):
        return self._response.headers

    @property
    def data(self):
        return self._response.content


class _HttpxRequest(transport.Request):
    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
        try:
            return _Response(httpx.request(method, url, content=body, headers=headers, timeout=timeout or 10))
        except httpx.HTTPError as e:
            raise exceptions.TransportError(e) from e


class GoogleUnreachable(Exception):
    pass


def verify(token):
    """Return the claims of a genuine token made for this site, otherwise raise ValueError."""
    try:
        # checks the signature, the expiry time, the audience and the issuer
        claims = id_token.verify_oauth2_token(token, _HttpxRequest(), settings.GOOGLE_CLIENT_ID, clock_skew_in_seconds=10)
    except exceptions.TransportError as e:
        raise GoogleUnreachable from e
    except exceptions.GoogleAuthError as e:
        raise ValueError(str(e)) from e
    if claims.get("iss") not in ISSUERS or claims.get("aud") != settings.GOOGLE_CLIENT_ID:
        raise ValueError("Token was not made by Google for this site.")
    if claims.get("email_verified") not in (True, "true") or not claims.get("email") or not claims.get("sub"):
        raise ValueError("Google has not verified this email address.")
    return claims


def owns_mailbox(claims):
    """Google is the authority only for Gmail and Google Workspace addresses."""
    return claims["email"].lower().endswith("@gmail.com") or bool(claims.get("hd"))
