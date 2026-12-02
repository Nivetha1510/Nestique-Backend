from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Post


def post_data(p, body=False):
    d = {"title": p.title, "slug": p.slug, "excerpt": p.excerpt, "cover_url": p.cover_url, "cover_source": p.cover_source,
         "author": p.author, "is_sample": p.is_sample, "published_at": p.published_at.isoformat()}
    if body:
        d["body"] = p.body
    return d


def live():
    return Post.objects.filter(published=True, published_at__lte=timezone.now())


@api_view(["GET"])
def posts(request):
    return Response([post_data(p) for p in live()])


@api_view(["GET"])
def post(request, slug):
    return Response(post_data(get_object_or_404(live(), slug=slug), body=True))
