from django.conf import settings
from django.db import models


class KnowledgeArticle(models.Model):
    title = models.CharField(max_length=160)
    content = models.TextField()
    tags = models.CharField(max_length=200, blank=True)
    is_sample = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]


class ChatSession(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE)
    session_key = models.CharField(max_length=40, blank=True, db_index=True)
    created = models.DateTimeField(auto_now_add=True)
    # products Nest last suggested, as [{"product_id": 1, "color": "green"}], so "add it" knows what "it" is
    suggested = models.JSONField(default=list, blank=True)


class ChatMessage(models.Model):
    session = models.ForeignKey(ChatSession, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10)
    content = models.TextField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class PendingAction(models.Model):
    session = models.ForeignKey(ChatSession, on_delete=models.CASCADE, related_name="actions")
    kind = models.CharField(max_length=20)
    payload = models.JSONField()
    status = models.CharField(max_length=12, default="pending")
    created = models.DateTimeField(auto_now_add=True)
