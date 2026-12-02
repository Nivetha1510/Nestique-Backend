"""Print how many rows each content model has in the current database (read only)."""
from django.apps import apps
from django.core.management.base import BaseCommand

from apps.cms.content_models import CONTENT_MODELS


class Command(BaseCommand):
    help = "Row counts of the store content models"

    def handle(self, *args, **opts):
        for label in sorted(CONTENT_MODELS):
            self.stdout.write(f"{label}: {apps.get_model(label).objects.count()}")
