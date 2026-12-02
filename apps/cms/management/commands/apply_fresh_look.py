"""Bring an existing database up to date with the photo-based look.

Usage:  python manage.py apply_fresh_look          keeps any image you chose in the admin panel
        python manage.py apply_fresh_look --force  resets hero photos, room photos and the sofa video

Updates the Home page sections, the footer settings (social links, copyright line, Quick Links column) and fills empty category images. Room photos and the sofa video (and
the About page's sofa-layers-scrub.mp4) are added only when the files are in media/site/; a saved PNG or video name is switched to the JPG or "-scrub"
file once that exists. Your text and buttons are not changed, except that the original "furnish the room"
text is replaced by the current one. Safe to run again.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Category
from apps.common import media_exists
from apps.cms.models import Section

from .seed import CATEGORY_IMAGES, HOME, apply_footer_defaults, fill_media

DEFAULTS = {kind: content for kind, _, content in HOME}


class Command(BaseCommand):
    help = "Apply the fresh look to the existing Home page content"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="replace photos and video that are already set")

    def check_file(self, url):
        if url.startswith(settings.MEDIA_URL) and not media_exists(url[len(settings.MEDIA_URL):]):
            self.stdout.write(self.style.WARNING(f"Image file not found yet: {url}"))

    @transaction.atomic
    def handle(self, *args, **opts):
        changed = 0
        kinds = ["hero", "categories", "product_gallery", "furnish_room", "story_build", "story_layers"]
        for section in Section.objects.filter(page__slug__in=["home", "about"], kind__in=kinds).select_related("page"):
            about_layers = section.kind == "story_layers" and section.page.slug == "about"
            if (section.page.slug == "about") != about_layers:  # About: only its layers; Home: everything else
                continue
            content = dict(section.content)
            if section.kind == "hero":
                slides = [dict(s) for s in content.get("slides", [])]
                for i, slide in enumerate(slides):
                    slide.pop("shape", None)  # hero slides no longer draw 3D shapes
                    slide.pop("color", None)
                    default = DEFAULTS["hero"]["slides"][i] if i < len(DEFAULTS["hero"]["slides"]) else None
                    if default and (opts["force"] or not slide.get("image")):
                        slide["image"], slide["image_source"] = default["image"], default["image_source"]
                    slide.setdefault("image", "")
                    # label our own sample photos; a label you cleared or wrote yourself stays as it is
                    ours = default and slide["image"] == default["image"]
                    slide.setdefault("image_source", default["image_source"] if ours else "")
                    if slide["image"]:
                        self.check_file(slide["image"])
                content["slides"] = slides
            elif section.kind in ("furnish_room", "story_build", "story_layers"):
                content = fill_media(section.kind, content, opts["force"], page=section.page.slug)
            else:
                for key in ("image_source", "hint"):
                    if key in DEFAULTS[section.kind]:
                        content.setdefault(key, DEFAULTS[section.kind][key])
            if content != section.content:
                section.content = content
                section.save(update_fields=["content"])
                self.stdout.write(f"Updated section: {section.label or section.kind}")
                changed += 1

        for slug, url in CATEGORY_IMAGES.items():
            if Category.objects.filter(slug=slug, image_url="").update(image_url=url):
                self.check_file(url)
                self.stdout.write(f"Added category image: {slug}")
                changed += 1
        for what in apply_footer_defaults():
            self.stdout.write(f"Updated footer: {what}")
            changed += 1
        self.stdout.write(self.style.SUCCESS(f"Fresh look applied ({changed} changes)."))
