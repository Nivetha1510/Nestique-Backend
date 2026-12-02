from django.db import models
from django.utils import timezone


class Post(models.Model):
    title = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    excerpt = models.CharField(max_length=300, blank=True)
    body = models.TextField(help_text="Blank line = new paragraph. Start a line with ## for a heading.")
    cover_url = models.CharField(max_length=500, blank=True)
    cover_source = models.CharField(max_length=300, blank=True)
    author = models.CharField(max_length=80, default="NESTIQUE Studio")
    is_sample = models.BooleanField(default=False)
    published = models.BooleanField(default=True)
    published_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-published_at"]
