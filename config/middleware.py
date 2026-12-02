"""A basic Content-Security-Policy header.

It lets the pages load only from this site, Google sign-in, Razorpay checkout and your media bucket. It is added
only online (settings.CONTENT_SECURITY_POLICY_ENABLED). The React pages are served by Vercel, which sends the same
policy from frontend/vercel.json; keep the two in step when you add a new outside service.
"""
from django.conf import settings

GOOGLE = "https://accounts.google.com"
RAZORPAY = "https://checkout.razorpay.com https://api.razorpay.com https://lumberjack.razorpay.com"


def policy():
    media = settings.MEDIA_CDN_ORIGIN
    parts = {
        "default-src": "'self'",
        "script-src": f"'self' {GOOGLE}/gsi/client https://checkout.razorpay.com",
        "style-src": f"'self' 'unsafe-inline' {GOOGLE}/gsi/style",  # inline styles: the page animations set them
        "img-src": f"'self' data: blob: {media}".strip(),
        "media-src": f"'self' blob: {media}".strip(),
        "font-src": "'self' data:",
        "connect-src": f"'self' blob: {GOOGLE} {RAZORPAY} {media}".strip(),
        "frame-src": f"{GOOGLE} {RAZORPAY}",
        "worker-src": "'self' blob:",
        "object-src": "'none'",
        "base-uri": "'self'",
        "form-action": "'self'",
        "frame-ancestors": "'none'",
    }
    return "; ".join(f"{k} {v}" for k, v in parts.items())


class MediaUrlMiddleware:
    """With the bucket in use (USE_S3), turn saved addresses like "/media/site/hero.jpg" in JSON API answers into full
    links (https://<bucket domain>/site/hero.jpg). Without the bucket nothing changes. The /media/ redirect still works
    for addresses that are not in an API answer."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        origin = settings.MEDIA_CDN_ORIGIN
        if (origin and request.path.startswith("/api/") and not response.streaming
                and response.get("Content-Type", "").startswith("application/json")):
            media = settings.MEDIA_URL.encode()  # b"/media/"
            body = response.content
            if b'"' + media in body:
                response.content = body.replace(b'"' + media, b'"' + origin.encode() + b"/")
                # the body got longer: a stale Content-Length (set earlier by CommonMiddleware) would cut the JSON short
                response["Content-Length"] = str(len(response.content))
        return response


class ContentSecurityPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.header = policy() if settings.CONTENT_SECURITY_POLICY_ENABLED else ""

    def __call__(self, request):
        response = self.get_response(request)
        if self.header and "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = self.header
        return response
