from urllib.parse import quote

from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import FileResponse, HttpResponse, HttpResponseNotFound, HttpResponseRedirect, JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve


def spa(request, path=""):
    """Local development only: serve the built React app so one server runs the whole project.
    Online, Vercel serves the React app and this server answers only the API, webhooks and the health check."""
    dist = settings.FRONTEND_DIST
    if not dist.exists():
        return HttpResponse("Frontend not built yet. Run 'npm run build' in the frontend folder, "
                            "or use 'npm run dev' and open http://127.0.0.1:5173.", status=503)
    file = (dist / path).resolve()
    if path and file.is_file() and file.is_relative_to(dist):
        return FileResponse(open(file, "rb"))
    return FileResponse(open(dist / "index.html", "rb"), content_type="text/html")


def healthz(request):
    """For the host's health check: answers 200 only when the database answers too."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "error"}, status=503)  # no details in the answer
    return JsonResponse({"status": "ok"})


def media_to_bucket(request, path):
    """Saved addresses look like /media/site/hero.jpg. With the bucket in use they are sent on to the bucket's domain."""
    if ".." in path.split("/") or not settings.MEDIA_CDN_ORIGIN:
        return HttpResponseNotFound()
    response = HttpResponseRedirect(f"{settings.MEDIA_CDN_ORIGIN}/{quote(path)}")
    response["Cache-Control"] = "public, max-age=86400"
    return response


def not_found(request, exception=None):
    return JsonResponse({"detail": "Not found."}, status=404)


def server_error(request):
    return JsonResponse({"detail": "Something went wrong on our side. Please try again."}, status=500)  # never a stack trace


handler404 = "config.urls.not_found"
handler500 = "config.urls.server_error"

urlpatterns = [
    path("healthz", healthz),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/cart/", include("apps.cart.urls")),
    path("api/orders/", include("apps.orders.urls")),
    path("api/payments/", include("apps.payments.urls")),
    path("api/agent/", include("apps.agent.urls")),
    path("api/admin/", include("config.admin_urls")),
    path("api/", include("apps.catalog.urls")),
    path("api/", include("apps.cms.urls")),
    path("api/", include("apps.blog.urls")),
    path("api/", include("apps.contact.urls")),
]
if settings.DEBUG:  # Django's own admin site is for local use; the store has its own admin panel at /admin
    urlpatterns.append(path("django-admin/", admin.site.urls))
if settings.USE_S3:
    urlpatterns.append(re_path(r"^media/(?P<path>.*)$", media_to_bucket))
else:
    urlpatterns.append(re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}))
if settings.DEBUG:
    urlpatterns.append(re_path(r"^(?!api/|django-admin/|media/|healthz)(?P<path>.*)$", spa))
