"""Connect the 3D models in media/models/ to products.

Usage:  python manage.py link_models           links the files listed in MODELS below
        python manage.py link_models --force   also replaces a model uploaded in the admin panel

1. Copy .glb files into backend/media/models/.
2. Run the command: it lists the files, any author/licence text stored inside them, and suggested lines.
3. Check the suggestions, add the correct lines to MODELS and run the command again.
Safe to run again.
"""
import json
import re
import struct
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Product

# "file name in backend/media/models/": "product slug"
MODELS = {
    # "my-sofa.glb": "aria-3-seater-sofa",
}


def glb_info(path):
    """The "asset" block stored inside a GLB file, or None if it is not a GLB file."""
    try:
        with open(path, "rb") as fh:
            magic, _, _, length, kind = struct.unpack("<4sIII4s", fh.read(20))
            if magic != b"glTF" or kind != b"JSON":
                return None
            return json.loads(fh.read(length)).get("asset", {})
    except (OSError, struct.error, ValueError):
        return None


def words(text):
    return set(re.findall(r"[a-z]+", text.lower())) - {"glb", "model", "and", "with", "on"}


def suggest(filename, products):
    """Product whose slug or shape shares the most words with the file name."""
    name = words(Path(filename).stem)

    def score(p):
        have = words(p.slug) | words(p.shape.replace("_", " "))
        return len(name & have), len(name & have) / len(name | have)

    best = max(products, key=score, default=None)
    return best if best and score(best)[0] else None


class Command(BaseCommand):
    help = "Link the 3D models in media/models/ to products"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="replace models uploaded in the admin panel")

    @transaction.atomic
    def handle(self, *args, **opts):
        folder = Path(settings.MEDIA_ROOT) / "models"
        files = sorted(f for f in folder.glob("*") if f.is_file()) if folder.is_dir() else []
        if not files:
            self.stdout.write(self.style.WARNING(f"No files found. Copy .glb files into {folder}"))
        for f in files:
            info = glb_info(f)
            if info is None:
                self.stdout.write(self.style.WARNING(f"{f.name}: not a .glb file, ignored"))
                continue
            self.stdout.write(f"{f.name}  ({f.stat().st_size / 1024 / 1024:.1f} MB)")
            extras = info.get("extras") if isinstance(info.get("extras"), dict) else {}
            for key, value in [("generator", info.get("generator")), ("copyright", info.get("copyright")), *extras.items()]:
                if value:
                    self.stdout.write(f"    {key}: {value}")

        ours = f"{settings.MEDIA_URL}models/"
        products = list(Product.objects.all())
        linked = 0
        for filename, slug in MODELS.items():
            product = Product.objects.filter(slug=slug).first()
            path = folder / filename
            if not product:
                self.stdout.write(self.style.WARNING(f"{filename}: there is no product '{slug}', skipped"))
            elif not path.is_file() or glb_info(path) is None:
                self.stdout.write(self.style.WARNING(f"{filename}: file is missing or not a .glb, skipped"))
            else:
                url = ours + quote(filename)
                if product.model_url == url:
                    self.stdout.write(f"{slug}: already linked to {filename}")
                elif product.model_url and not product.model_url.startswith(ours) and not opts["force"]:
                    self.stdout.write(f"{slug}: has a model set in the admin panel, left alone (--force replaces it)")
                else:
                    product.model_url = url
                    product.save(update_fields=["model_url"])
                    self.stdout.write(f"{slug}: linked {filename}")
                    linked += 1
                for other in Product.objects.filter(model_url=url).exclude(pk=product.pk):
                    self.stdout.write(self.style.WARNING(
                        f"{other.slug}: also uses {filename}; clear its model in the admin panel if that is wrong"))

        unmapped = [f.name for f in files if f.name not in MODELS and glb_info(f) is not None]
        if unmapped:
            self.stdout.write("\nNot in MODELS yet. Check these guesses before copying them into link_models.py:")
            for name in unmapped:
                match = suggest(name, products)
                self.stdout.write(f'    "{name}": "{match.slug}",' if match else f"    # {name}: no similar product found")
        self.stdout.write(self.style.SUCCESS(f"Linked {linked} models."))
