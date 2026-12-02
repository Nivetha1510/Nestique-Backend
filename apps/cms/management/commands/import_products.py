"""Create products from a folder of images.

Usage:  python manage.py import_products "..\\Product Images"

Folder layout: one sub-folder per category slug (sofas, chairs, tables, lighting, storage, beds, decor);
the file name becomes the product name. Prices and stock are SAMPLE values: edit them in /admin.
Existing products are never changed. Safe to run again.
"""
import io
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify
from PIL import Image

from apps.catalog.models import Category, Product, ProductImage
from apps.common import media_save

SOURCE = "AI-generated sample image"
ROOMS = {"sofas": "Living Room", "chairs": "Living Room", "tables": "Dining", "lighting": "Living Room",
         "storage": "Study", "beds": "Bedroom", "decor": "Living Room"}
PRICE = {"sofas": (18999, 54999), "chairs": (4499, 19999), "tables": (5999, 32999), "lighting": (1799, 12999),
         "storage": (4999, 29999), "beds": (15999, 52999), "decor": (899, 6999)}
COLOR_WORDS = [("green", "green"), ("emerald", "green"), ("olive", "green"), ("sage", "green"), ("beige", "beige"),
               ("cream", "beige"), ("ivory", "beige"), ("boucl", "beige"), ("grey", "grey"), ("charcoal", "grey"),
               ("mustard", "mustard"), ("walnut", "brown"), ("teak", "brown"), ("oak", "brown"), ("wood", "brown"),
               ("cognac", "brown"), ("black", "black"), ("white", "white"), ("gold", "gold"), ("brass", "gold"),
               ("blue", "blue"), ("navy", "blue"), ("midnight", "blue"), ("teal", "blue"), ("terracotta", "terracotta"),
               ("rattan", "beige"), ("wicker", "beige"), ("jute", "beige")]
ALL = ["green", "beige", "grey", "brown", "black", "white"]


def clean(stem):
    s = stem.replace("#U00e9", "é").replace("#U00E9", "é")
    s = re.sub(r"\s*\(\d+\)$", "", s)
    s = re.sub(r"-\d+$", "", s)
    return re.sub(r"^\d+[\s._-]+", "", s).strip()


def shape_for(cat, name):
    n = name.lower()
    if cat == "sofas": return "sofa"
    if cat == "lighting": return "lamp"
    if cat == "storage": return "bookshelf"
    if cat == "beds": return "bed"
    if cat == "decor": return "plant"
    if cat == "chairs":
        return "armchair" if re.search(r"\b(armchair|lounge|wingback|accent|swivel)\b", n) else "chair"
    if "desk" in n: return "desk"
    if "dining" in n: return "dining_table"
    return "coffee_table"


def colors_for(name):
    n = name.lower()
    found = []
    for word, col in COLOR_WORDS:
        if word in n and col not in found:
            found.append(col)
    for col in ALL:
        if len(found) >= 3:
            break
        if col not in found:
            found.append(col)
    return found[:3]


class Command(BaseCommand):
    help = "Create products from a folder of category sub-folders"

    def add_arguments(self, parser):
        parser.add_argument("folder")

    def handle(self, *args, **opts):
        root = Path(opts["folder"])
        if not root.is_dir():
            raise CommandError(f"Folder not found: {root}")
        made = skipped = 0
        for sub in sorted(p for p in root.iterdir() if p.is_dir()):
            cat = Category.objects.filter(slug=sub.name.lower()).first()
            if not cat:
                self.stdout.write(self.style.WARNING(f"Skipped folder '{sub.name}': no category with that slug"))
                continue
            lo, hi = PRICE.get(cat.slug, (1999, 14999))
            files = sorted(f for f in sub.iterdir() if f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})
            seen = set()
            for i, f in enumerate(files):
                name = clean(f.stem)
                slug = slugify(name)[:50]
                if not slug or slug in seen:
                    continue
                seen.add(slug)
                if Product.objects.filter(slug=slug).exists():
                    skipped += 1
                    continue
                im = Image.open(f).convert("RGB")
                im.thumbnail((1200, 1200))
                data = io.BytesIO()
                im.save(data, "JPEG", quality=85, optimize=True)
                media_save(f"products/{slug}.jpg", data.getvalue())  # local folder or the bucket
                price = round((lo + (hi - lo) * ((i * 37) % 100) / 100) / 100) * 100 - 1
                p = Product.objects.create(
                    name=name, slug=slug, category=cat, room=ROOMS.get(cat.slug, ""),
                    description=f"{name}. Sample product listing: edit the details in the admin panel.",
                    price=price, stock=5 + (i * 3) % 16, colors=colors_for(name),
                    shape=shape_for(cat.slug, name), featured=(i < 2), active=True)
                ProductImage.objects.create(product=p, url=f"{settings.MEDIA_URL}products/{slug}.jpg",
                                            alt=name, source=SOURCE, order=0)
                made += 1
            self.stdout.write(f"{cat.name}: done")
        self.stdout.write(self.style.SUCCESS(f"Created {made} products ({skipped} already existed)."))
