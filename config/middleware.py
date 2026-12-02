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


class ContentSecurityPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.header = policy() if settings.CONTENT_SECURITY_POLICY_ENABLED else ""

    def __call__(self, request):
        response = self.get_response(request)
        if self.header and "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = self.header
        return response
