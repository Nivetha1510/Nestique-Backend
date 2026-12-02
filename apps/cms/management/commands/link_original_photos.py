"""Give the original starter products a photo, borrowed from the most similar imported product.

Usage:  python manage.py link_original_photos

Only products with no photo are changed, so photos added in the admin panel are never replaced.
Safe to run again.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Product, ProductImage

SOURCE = "AI-generated sample image"

# original product slug -> imported product whose photo looks most like it
MATCHES = {
    "aria-3-seater-sofa": "emerald-velvet-sofa-in-warm-studio-light",
    "nook-lounge-armchair": "ivory-boucle-swivel-armchair",
    "teak-coffee-table": "round-teak-coffee-table-with-lower-shelf",
    "study-chair": "mid-century-cane-dining-chair",
    "writing-desk": "minimalist-white-writing-desk-with-brass-handle",
    "arc-floor-lamp": "modern-gold-arc-floor-lamp",
    "open-bookshelf": "styled-walnut-bookshelf-with-natural-decor",
    "haven-queen-bed": "elegant-grey-upholstered-bed-with-green-accents",
    "terracotta-planter": "ribbed-terracotta-pot-with-lush-monstera",
    "oak-dining-table": "warm-oak-dining-set-with-woven-accents",
}


class Command(BaseCommand):
    help = "Attach photos to the original starter products that have none"

    @transaction.atomic
    def handle(self, *args, **opts):
        slugs = list(Product.objects.values_list("slug", flat=True))
        self.stdout.write(f"Products in the database ({len(slugs)}):")
        for slug in slugs:
            self.stdout.write(f"  {slug}")

        linked = 0
        for slug, match in MATCHES.items():
            product = Product.objects.filter(slug=slug).first()
            if not product:
                self.stdout.write(self.style.WARNING(f"{slug}: no such product, skipped"))
                continue
            if product.images.exists():
                self.stdout.write(f"{slug}: already has a photo, left alone")
                continue
            photo = ProductImage.objects.filter(product__slug=match).first()
            if not photo:
                self.stdout.write(self.style.WARNING(f"{slug}: '{match}' is missing or has no photo, skipped"))
                continue
            ProductImage.objects.create(product=product, url=photo.url, alt=product.name, source=SOURCE, order=0)
            self.stdout.write(f"{slug}: linked the photo of {match}")
            linked += 1
        self.stdout.write(self.style.SUCCESS(f"Linked {linked} photos."))
