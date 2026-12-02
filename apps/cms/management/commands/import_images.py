"""Import the supplied image folder into the store.

Usage:  python manage.py import_images "C:\\path\\to\\Home Images"

Copies optimised JPEGs into media/site/ and links them to hero slides, the closing
banner, About page, blog posts, categories and matching products. Safe to run again.
"""
import io
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from PIL import Image

from apps.blog.models import Post
from apps.catalog.models import Category, Product, ProductImage
from apps.common import media_save
from apps.cms.models import Page, Section

SOURCE = "AI-generated sample image"

# key words in the file name -> short clean name
KEYS = {
    "living room elegance": "living-emerald", "warm green and gold living": "living-warm",
    "reading nook": "reading-nook", "bedroom": "bedroom", "console display": "console",
    "artisan": "studio", "sofa on gold": "sofa-emerald", "boucle": "chair-boucle",
    "coffee table": "table-walnut", "floor lamp": "lamp-arc", "vase": "vase-ivory", "arcs": "art-arcs",
}


class Command(BaseCommand):
    help = "Import images from a folder and attach them to the site"

    def add_arguments(self, parser):
        parser.add_argument("folder")

    def handle(self, *args, **opts):
        folder = Path(opts["folder"])
        if not folder.is_dir():
            raise CommandError(f"Folder not found: {folder}")
        url = {}
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or "(1)" in f.stem:
                continue
            low = f.stem.lower()
            name = next((v for k, v in KEYS.items() if k in low), None)
            if not name or name in url:
                continue
            im = Image.open(f).convert("RGB")
            im.thumbnail((1600, 1600))
            data = io.BytesIO()
            im.save(data, "JPEG", quality=85, optimize=True)
            media_save(f"site/{name}.jpg", data.getvalue())  # local folder or the bucket
            url[name] = f"{settings.MEDIA_URL}site/{name}.jpg"
        self.stdout.write(f"Prepared {len(url)} images: {', '.join(sorted(url))}")

        def u(n):
            return url.get(n, "")

        # Home page: all three hero slides and the closing banner use photos.
        home = Page.objects.filter(slug="home").first()
        if home:
            for s in home.sections.all():
                c = dict(s.content)
                if s.kind == "hero" and len(c.get("slides", [])) >= 3:
                    for slide, n in zip(c["slides"], ["living-warm", "bedroom", "reading-nook"]):
                        if u(n):
                            slide["image"], slide["image_source"] = u(n), SOURCE
                elif s.kind == "cta_banner" and u("living-emerald"):
                    c["image"] = u("living-emerald")
                else:
                    continue
                s.content = c
                s.save()
        about = Page.objects.filter(slug="about").first()
        if about:
            for s in about.sections.all():
                c = dict(s.content)
                if s.kind == "image_text" and u("studio"):
                    c["image"], c["image_source"] = u("studio"), SOURCE
                elif s.kind == "cta_banner" and u("console"):
                    c["image"] = u("console")
                else:
                    continue
                s.content = c
                s.save()

        covers = [u("reading-nook"), u("living-warm"), u("console")]
        for post, cover in zip(Post.objects.order_by("id")[:3], covers):
            if cover:
                post.cover_url, post.cover_source = cover, SOURCE
                post.save()

        for slug, n in {"sofas": "sofa-emerald", "chairs": "chair-boucle", "tables": "table-walnut",
                        "lighting": "lamp-arc", "decor": "vase-ivory"}.items():
            if u(n):
                Category.objects.filter(slug=slug).update(image_url=u(n))

        for slug, n in {"aria-3-seater-sofa": "sofa-emerald", "nook-lounge-armchair": "chair-boucle",
                        "teak-coffee-table": "table-walnut", "arc-floor-lamp": "lamp-arc"}.items():
            p = Product.objects.filter(slug=slug).first()
            if p and u(n):
                ProductImage.objects.filter(product=p, source=SOURCE).delete()
                ProductImage.objects.create(product=p, url=u(n), alt=p.name, source=SOURCE, order=0)
        self.stdout.write(self.style.SUCCESS("Images linked. Refresh the site."))
