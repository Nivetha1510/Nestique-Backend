"""Export the store content from the CURRENT database to backend/export/content.json (read only).

Usage (local, with your local backend/.env):  python manage.py export_content

Only content models are exported (see apps/cms/content_models.py): no users, sessions, admin log, permissions,
orders, carts or payments. Image and video addresses stay exactly as saved (/media/...). The models have no natural
keys, so --natural-foreign/--natural-primary would change nothing; primary keys are kept so the links between
products, images, categories and sections stay correct.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.cms.content_models import CONTENT_MODELS


class Command(BaseCommand):
    help = "Export store content (products, categories, CMS, blog, coupons...) to backend/export/content.json"

    def add_arguments(self, parser):
        parser.add_argument("--output", default=str(Path(settings.BASE_DIR) / "export" / "content.json"))

    def handle(self, *args, **opts):
        out = Path(opts["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            call_command("dumpdata", *CONTENT_MODELS, indent=2, use_natural_foreign_keys=True,
                         use_natural_primary_keys=True, stdout=fh)
        data = json.loads(out.read_text(encoding="utf-8"))
        counts = {}
        for row in data:
            counts[row["model"]] = counts.get(row["model"], 0) + 1
        for model, n in sorted(counts.items()):
            self.stdout.write(f"{model}: {n}")
        if not data:
            raise CommandError("Nothing was exported: is this the right database?")
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(data)} records to {out}"))
