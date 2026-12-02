"""Replace the content of the database in DATABASE_URL with backend/export/content.json (made by export_content).

In ONE transaction it deletes the existing content in the content models (the sample seed content) and loads the file,
keeping the primary keys from the file, so there are no duplicates and no key clashes. If anything fails, nothing changes.
Users, orders, carts, payments, chats and messages are never touched.

It refuses to run unless the DATABASE_URL environment variable is set (and is not SQLite), and it asks you to type YES.

Be aware, on a live database: deleting products also removes them from live carts, and live orders keep their lines but
lose the link to the product (the name and price on the order stay). Coupon "used" counts come from the file.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import connection, transaction

from apps.cms.content_models import CONTENT_MODELS


def reset_sequences(models):
    """Make new rows get ids after the loaded ones. Django builds the statements; they are run one by one.
    no_style() matters: self.style of a command adds terminal colour codes, which PostgreSQL rejects as a syntax error."""
    statements = connection.ops.sequence_reset_sql(no_style(), models)
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


class Command(BaseCommand):
    help = "Delete the existing content models and load export/content.json in one transaction (asks for YES)"

    def add_arguments(self, parser):
        parser.add_argument("--file", default=str(Path(settings.BASE_DIR) / "export" / "content.json"))

    def handle(self, *args, **opts):
        url = os.environ.get("DATABASE_URL", "").strip()
        if not url:
            raise CommandError("DATABASE_URL is not set. Set it in this terminal first (never in a file).")
        if connection.vendor == "sqlite":
            raise CommandError("This is a SQLite database, not the live PostgreSQL one. Check DATABASE_URL.")
        path = Path(opts["file"])
        if not path.is_file():
            raise CommandError(f"File not found: {path}. Run export_content first.")
        records = json.loads(path.read_text(encoding="utf-8"))
        allowed = {m.lower() for m in CONTENT_MODELS}
        bad = sorted({r["model"] for r in records if r["model"].lower() not in allowed})
        if bad:
            raise CommandError("The file contains models that are not store content: " + ", ".join(bad))
        for r in records:  # a testimonial may point at an order of the local database: that order does not exist online
            if r["model"] == "cms.testimonial":
                r["fields"]["purchase"] = None

        host = urlparse(url).hostname or "?"
        self.stdout.write(f"Database host: {host}  (name: {connection.settings_dict.get('NAME')})")
        self.stdout.write("Rows now in the database -> rows in the file:")
        incoming = {}
        for r in records:
            incoming[r["model"]] = incoming.get(r["model"], 0) + 1
        for label in CONTENT_MODELS:
            model = apps.get_model(label)
            self.stdout.write(f"  {label}: {model.objects.count()} -> {incoming.get(label.lower(), 0)}")
        if input("Type YES to DELETE the rows on the left and load the file: ").strip() != "YES":
            self.stdout.write("Cancelled. Nothing was changed.")
            return

        models = [apps.get_model(label) for label in CONTENT_MODELS]
        with transaction.atomic():
            for model in models:  # children first, so nothing is blocked by PROTECT
                model.objects.all().delete()
            count = 0
            for obj in serializers.deserialize("json", json.dumps(records)):
                obj.save()
                count += 1
            reset_sequences(models)
            connection.check_constraints()
        self.stdout.write(self.style.SUCCESS(f"Done: loaded {count} records. Check them with: python manage.py content_counts"))
