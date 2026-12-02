"""NESTIQUE settings. Everything comes from environment variables (backend/.env locally, the host's settings online).

Local development: DEBUG=true in backend/.env. Online: leave DEBUG unset (it defaults to false), which turns on the
HTTPS, cookie, header and logging protections below and refuses to start with an unsafe configuration.
"""
import sys
from os import getenv as env
from pathlib import Path
from urllib.parse import urlparse

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
if not env("SKIP_DOTENV"):  # tests of the settings themselves must not read your real .env
    load_dotenv(BASE_DIR / ".env")

IS_TEST = "test" in sys.argv


def flag(name, default=False):
    return env(name, "true" if default else "false").strip().lower() in ("1", "true", "yes", "on")


def csv(name, default=""):
    return [x.strip() for x in env(name, default).split(",") if x.strip()]


def warn(message):
    """A startup warning in the server log. Never put a secret in it."""
    if not IS_TEST:
        print(f"WARNING: {message}", file=sys.stderr)


def is_local(url):
    return (urlparse(url if "//" in url else f"//{url}").hostname or "") in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


DEBUG = flag("DEBUG", False)  # off unless you ask for it
PRODUCTION = not DEBUG and not IS_TEST  # the protections below apply here

# ---------------------------------------------------------------- secrets and hosts
SECRET_KEY = env("DJANGO_SECRET_KEY", "").strip()
if DEBUG and not SECRET_KEY:
    SECRET_KEY = "dev-only-insecure-key"
if IS_TEST and not SECRET_KEY:
    SECRET_KEY = "test-only-key"
if PRODUCTION and (not SECRET_KEY or len(SECRET_KEY) < 32 or "change-me" in SECRET_KEY.lower() or "insecure" in SECRET_KEY.lower()):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY is missing, too short (use 32+ characters) or still the example value. "
        'Create one with: python -c "import secrets; print(secrets.token_urlsafe(50))"')

RENDER_HOST = env("RENDER_EXTERNAL_HOSTNAME", "").strip()  # set by Render itself
ALLOWED_HOSTS = csv("ALLOWED_HOSTS", "" if PRODUCTION else "127.0.0.1,localhost")
if RENDER_HOST and RENDER_HOST not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_HOST)
if PRODUCTION and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("Set ALLOWED_HOSTS to your Vercel and Render domains, separated by commas.")

DEV_ORIGINS = "http://127.0.0.1:8000,http://localhost:8000,http://127.0.0.1:5173,http://localhost:5173"
CSRF_TRUSTED_ORIGINS = [o if "://" in o else f"https://{o}" for o in csv("CSRF_TRUSTED_ORIGINS", "" if PRODUCTION else DEV_ORIGINS)]
if RENDER_HOST and f"https://{RENDER_HOST}" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_HOST}")
if PRODUCTION and not CSRF_TRUSTED_ORIGINS:
    raise ImproperlyConfigured("Set CSRF_TRUSTED_ORIGINS to your Vercel and Render addresses (with https://).")

# the site is reached through Vercel, which forwards to Render: trust the forwarded host and protocol
USE_X_FORWARDED_HOST = PRODUCTION
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if PRODUCTION else None

FRONTEND_URL = env("FRONTEND_URL", "http://127.0.0.1:8000").rstrip("/")  # used in the links of emails
if PRODUCTION and is_local(FRONTEND_URL):
    warn("FRONTEND_URL points at localhost: password reset links in emails will not work. Set it to your Vercel address.")
FRONTEND_DIST = (BASE_DIR.parent / "frontend" / "dist").resolve()

# ---------------------------------------------------------------- HTTPS, cookies and headers (online only)
SESSION_COOKIE_AGE = 60 * 60 * 24 * 7
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = PRODUCTION
SECURE_SSL_REDIRECT = PRODUCTION
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]  # the host's health check may use plain http
# HSTS starts small so a mistake can be undone. See DEPLOY.md for how to raise it.
SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "3600")) if PRODUCTION else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = PRODUCTION and flag("HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = PRODUCTION and flag("HSTS_PRELOAD", False)
if PRODUCTION and SECURE_HSTS_SECONDS < 31536000:
    SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]  # subdomains and preload wait until HSTS is raised
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
# the Google sign-in popup must be able to talk back to this page, and Google must see which site is asking
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
CONTENT_SECURITY_POLICY_ENABLED = PRODUCTION  # see config/middleware.py

# ---------------------------------------------------------------- apps
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.accounts",
    "apps.catalog",
    "apps.promotions",
    "apps.cart",
    "apps.orders",
    "apps.payments",
    "apps.cms",
    "apps.blog",
    "apps.contact",
    "apps.agent",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # Django's own static files (admin pages)
    "config.middleware.ContentSecurityPolicyMiddleware",
    "config.middleware.MediaUrlMiddleware",  # API answers carry full bucket links when the bucket is in use
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------- database and cache
if not env("DATABASE_URL"):
    if PRODUCTION:
        raise ImproperlyConfigured("Set DATABASE_URL (the Render PostgreSQL connection string). SQLite would lose its data online.")
    warn("DATABASE_URL is not set in backend/.env, using SQLite instead of PostgreSQL.")
DATABASES = {"default": dj_database_url.config(default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=60, conn_health_checks=True)}

# Rate limits and other shared state must be the same for every worker, so online they live in the database
# (the build runs "createcachetable"). Locally a simple in-memory cache is enough.
if PRODUCTION or flag("DB_CACHE", False):
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "django_cache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.accounts.validators.StrongPasswordValidator"},
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
}

LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
DATA_UPLOAD_MAX_MEMORY_SIZE = FILE_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------- static files and media
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"  # the address saved in your content; online it redirects to the bucket
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
USE_S3 = flag("USE_S3", False)
MEDIA_CDN_ORIGIN = ""  # https://media.example.com when the bucket is used
if USE_S3:
    required = ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_STORAGE_BUCKET_NAME", "AWS_S3_ENDPOINT_URL", "AWS_S3_CUSTOM_DOMAIN"]
    missing = [name for name in required if not env(name, "").strip()]
    if missing and not IS_TEST:
        raise ImproperlyConfigured("USE_S3=true needs these settings too: " + ", ".join(missing))
    domain = env("AWS_S3_CUSTOM_DOMAIN", "").strip().removeprefix("https://").removeprefix("http://").strip("/")
    MEDIA_CDN_ORIGIN = f"https://{domain}" if domain else ""
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "access_key": env("AWS_ACCESS_KEY_ID", ""),
            "secret_key": env("AWS_SECRET_ACCESS_KEY", ""),
            "bucket_name": env("AWS_STORAGE_BUCKET_NAME", ""),
            "endpoint_url": env("AWS_S3_ENDPOINT_URL", ""),
            "custom_domain": domain,
            "url_protocol": "https:",
            "region_name": env("AWS_S3_REGION_NAME", "auto"),  # Cloudflare R2 uses "auto"
            "signature_version": "s3v4",
            "addressing_style": env("AWS_S3_ADDRESSING_STYLE", "path"),  # R2 endpoints use path style
            "default_acl": None,  # no ACLs: R2 and new S3 buckets reject them
            "querystring_auth": False,  # public files are read only through the custom domain
            "file_overwrite": False,
            "object_parameters": {"CacheControl": "public, max-age=86400"},
        },
    }

# ---------------------------------------------------------------- email
BREVO_API_KEY = env("BREVO_API_KEY", "").strip()  # online: sends over HTTPS because the host blocks SMTP ports
if BREVO_API_KEY:
    EMAIL_BACKEND = "config.brevo_email.BrevoEmailBackend"
elif env("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = env("EMAIL_HOST")
    EMAIL_PORT = int(env("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = True
    EMAIL_TIMEOUT = 20
elif PRODUCTION:
    # Printing emails would put login codes in the server log, so nothing is sent at all until EMAIL_HOST is set
    EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
    warn("EMAIL_HOST is empty: NO emails are sent, so nobody (including you) can receive a login code. Set EMAIL_HOST, "
         "EMAIL_HOST_USER and EMAIL_HOST_PASSWORD.")
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"  # local: emails and codes print in the terminal
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "NESTIQUE <no-reply@nestique.local>")
STORE_EMAIL = env("STORE_EMAIL", "")

GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", "").strip()

# ---------------------------------------------------------------- Razorpay (test keys unless you allow live ones)
RAZORPAY_KEY_ID = env("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = env("RAZORPAY_KEY_SECRET", "").strip()
RAZORPAY_WEBHOOK_SECRET = env("RAZORPAY_WEBHOOK_SECRET", "").strip()
RAZORPAY_ALLOW_LIVE = flag("RAZORPAY_ALLOW_LIVE", False)
if RAZORPAY_KEY_ID and not RAZORPAY_KEY_ID.startswith("rzp_test_") and not RAZORPAY_ALLOW_LIVE:
    warn("RAZORPAY_KEY_ID is not a test key (rzp_test_...) and RAZORPAY_ALLOW_LIVE is not true: online payments are switched off.")
    RAZORPAY_KEY_ID = RAZORPAY_KEY_SECRET = ""
RAZORPAY_MODE = "off" if not (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET) else "test" if RAZORPAY_KEY_ID.startswith("rzp_test_") else "LIVE"
warn(f"Razorpay mode: {RAZORPAY_MODE}")

# ---------------------------------------------------------------- AI providers
XAI_API_KEY = env("XAI_API_KEY", "")
XAI_BASE_URL = env("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/")
XAI_MODEL = env("XAI_MODEL", "grok-4")
LLM_FALLBACK_MODEL = env("LLM_FALLBACK_MODEL", "")  # optional: tried once if the main model keeps failing
LLM_FALLBACK_BASE_URL = env("LLM_FALLBACK_BASE_URL", "").rstrip("/")  # optional: another provider for the fallback
LLM_FALLBACK_API_KEY = env("LLM_FALLBACK_API_KEY", "")
# Room photo analysis only (the chat agent above is not affected). Any OpenAI-compatible vision endpoint, e.g. Ollama
# at http://localhost:11434/v1. The fallback is tried if the first fails or times out.
VISION_BASE_URL = env("VISION_BASE_URL", "")
VISION_MODEL = env("VISION_MODEL", "")
VISION_API_KEY = env("VISION_API_KEY", "")
VISION_FALLBACK_BASE_URL = env("VISION_FALLBACK_BASE_URL", "")
VISION_FALLBACK_MODEL = env("VISION_FALLBACK_MODEL", "")
VISION_FALLBACK_API_KEY = env("VISION_FALLBACK_API_KEY", "")

if PRODUCTION:  # a server online cannot reach a model on your own computer: switch it off and use the next option
    if is_local(XAI_BASE_URL):
        warn("XAI_BASE_URL points at localhost: the chat model is switched off, Nest gives the offline answers.")
        XAI_API_KEY = ""
    if LLM_FALLBACK_BASE_URL and is_local(LLM_FALLBACK_BASE_URL):
        warn("LLM_FALLBACK_BASE_URL points at localhost: the fallback chat model is switched off.")
        LLM_FALLBACK_MODEL = LLM_FALLBACK_BASE_URL = ""
    if VISION_BASE_URL and is_local(VISION_BASE_URL):
        warn("VISION_BASE_URL points at localhost: switched off, the VISION_FALLBACK_* provider is used if set.")
        VISION_BASE_URL = VISION_MODEL = ""
    if VISION_FALLBACK_BASE_URL and is_local(VISION_FALLBACK_BASE_URL):
        warn("VISION_FALLBACK_BASE_URL points at localhost: switched off.")
        VISION_FALLBACK_BASE_URL = VISION_FALLBACK_MODEL = ""

# ---------------------------------------------------------------- logging: stdout only, and never a secret
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "nestique": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
