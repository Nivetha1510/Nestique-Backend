"""Fill an empty database with starter content. Safe to run again: existing data is left alone."""
import os
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import User
from apps.agent.models import KnowledgeArticle
from apps.blog.models import Post
from apps.catalog.models import Category, Product
from apps.common import media_exists
from apps.cms.models import FooterLink, NavItem, Page, Section, SiteSettings, Testimonial
from apps.promotions.models import Coupon, Offer

CATEGORIES = [("Sofas", "sofas"), ("Chairs", "chairs"), ("Tables", "tables"), ("Lighting", "lighting"),
              ("Storage", "storage"), ("Beds", "beds"), ("Decor", "decor")]
PRODUCTS = [
    ("Aria 3-Seater Sofa", "aria-3-seater-sofa", "sofas", "Living Room", 32999, 8, "sofa", ["green", "beige", "grey"], True,
     "A deep-seated sofa with soft feather-blend cushions on a solid wood base. Seats three comfortably."),
    ("Nook Lounge Armchair", "nook-lounge-armchair", "chairs", "Living Room", 12499, 12, "armchair", ["beige", "mustard", "green", "grey"], True,
     "A compact armchair with a supportive back, made for reading corners and small living rooms."),
    ("Teak Coffee Table", "teak-coffee-table", "tables", "Living Room", 7999, 15, "coffee_table", ["brown", "black", "white"], True,
     "A low round table with a teak-finish top and a lower shelf for books and trays."),
    ("Study Chair", "study-chair", "chairs", "Study", 3499, 25, "chair", ["brown", "black", "white"], False,
     "An upright chair with a slim wooden frame for desks and dining tables."),
    ("Writing Desk", "writing-desk", "tables", "Study", 6999, 10, "desk", ["brown", "white", "black"], False,
     "A simple desk with a drawer unit, sized for laptops and home offices."),
    ("Arc Floor Lamp", "arc-floor-lamp", "lighting", "Living Room", 2799, 20, "lamp", ["black", "gold", "white"], True,
     "A tall lamp with a linen shade that gives warm, even light."),
    ("Open Bookshelf", "open-bookshelf", "storage", "Study", 4999, 9, "bookshelf", ["brown", "white", "black"], False,
     "A four-tier open shelf for books, plants and display pieces."),
    ("Haven Queen Bed", "haven-queen-bed", "beds", "Bedroom", 28999, 5, "bed", ["beige", "grey", "blue"], True,
     "An upholstered queen bed with a tall padded headboard."),
    ("Terracotta Planter", "terracotta-planter", "decor", "Living Room", 1299, 40, "plant", ["terracotta", "white", "black"], False,
     "A handmade planter with an easy-care indoor plant."),
    ("Oak Dining Table", "oak-dining-table", "tables", "Dining", 18499, 6, "dining_table", ["brown", "black"], False,
     "A four-seater dining table with tapered legs and a smooth oak-finish top."),
]

SOURCE = "AI-generated sample image"
# used only while a category has no image of its own
CATEGORY_IMAGES = {"beds": "/media/site/bedroom.jpg", "storage": "/media/site/console.jpg"}

# styles of the "furnish the room" section that have a photo in media/site/
ROOM_STYLES = ("modern", "classic", "earthy")
SHOP_TEXT = {"shop_title": "Shop this look",
             "shop_note": "Similar pieces from our store. Colours and shapes can differ from the room photo."}
ROOM_TEXT = "Scroll to watch the room fill, switch styles, then shop the look below."
OLD_ROOM_TEXT = "Scroll and watch the room fill, then switch styles. Tap any piece to add it to your cart."
# when the timber frame, woven belts, foam cushions and fabric cover appear in the sofa-build video (seconds)
CAPTION_STARTS = (0, 1.3, 2.1, 3.6)
# when the timber frame, foam core and fabric cover light up in the sofa-layers video (seconds); the woven
# support is not lit in it, so it gets the short gap after the frame
LAYER_CAPTION_STARTS = (3.5, 4.25, 4.5, 5.75)
# endings of the file names looked for in media/site/, best first
PHOTO_ENDINGS = (".jpg", ".jpg.png", ".png", ".webp")  # ".jpg.png": a PNG saved by Windows with ".jpg" typed in
VIDEO_ENDINGS = ("-scrub.mp4", ".mp4")  # "-scrub": every frame is a keyframe, so scrolling is smooth


def site_urls(stem, endings):
    return [f"{settings.MEDIA_URL}site/{stem}{end}" for end in endings]


def site_media(stem, endings):
    """URL of the first file media/site/<stem><ending> that exists, otherwise an empty string."""
    for end, url in zip(endings, site_urls(stem, endings)):
        if media_exists(f"site/{stem}{end}"):
            return url
    return ""


def fill_media(kind, content, force=False, page=""):
    """Return the section content with room photos / sofa video added, only for files that exist.

    Fields that already have a value are kept unless force is set. The one exception: a saved name of
    ours that now has a better file (a JPG instead of the PNG, the "-scrub" video) is switched to it.
    """
    new = deepcopy(content)
    added = []

    def put(target, key, stem, endings):
        url, old = site_media(stem, endings), target.get(key)
        if not url or old == url:
            return
        better = old in site_urls(stem, endings)[site_urls(stem, endings).index(url) + 1:]
        if force or not old:
            added.append(url)
        elif not better:
            return
        target[key] = url

    if kind == "furnish_room":
        if new.get("text") == OLD_ROOM_TEXT:
            new["text"] = ROOM_TEXT
        put(new, "video", "room-furnish", VIDEO_ENDINGS)
        if new.get("video") in site_urls("room-furnish", VIDEO_ENDINGS):  # the empty room is its first picture
            put(new, "poster", "room-empty", PHOTO_ENDINGS)
        put(new, "empty_image", "room-empty", PHOTO_ENDINGS)
        for style in new.get("styles", []):
            name = str(style.get("name", "")).strip().lower()
            if name in ROOM_STYLES:
                put(style, "image", f"room-{name}", PHOTO_ENDINGS)
    elif kind == "story_layers" and page == "about":  # only the About page's "Built in layers"
        put(new, "video", "sofa-layers", ("-scrub.mp4",))  # no unencoded fallback: it would scroll jerkily
        put(new, "poster", "sofa-layers-poster", PHOTO_ENDINGS)
        if new.get("video") == f"{settings.MEDIA_URL}site/sofa-layers-scrub.mp4":
            for layer, start in zip(new.get("layers", []), LAYER_CAPTION_STARTS):
                if force or layer.get("video_start") in (None, ""):
                    layer["video_start"] = start
    elif kind == "story_build":
        put(new, "video", "sofa-build", VIDEO_ENDINGS)
        put(new, "poster", "sofa-build-poster", PHOTO_ENDINGS)
        # these times belong to our video only, not to one uploaded in the admin panel
        if new.get("video") in site_urls("sofa-build", VIDEO_ENDINGS):
            for layer, start in zip(new.get("layers", []), CAPTION_STARTS):
                if force or layer.get("video_start") in (None, ""):
                    layer["video_start"] = start
    if added:
        if force or not new.get("image_source"):
            new["image_source"] = SOURCE
        if kind == "furnish_room":
            for key, text in SHOP_TEXT.items():
                new.setdefault(key, text)
    return new


HOME = [
    ("hero", "Hero slider", {"slides": [
        {"kicker": "Home decor & furniture", "title": "Your space.", "accent": "Your story.",
         "text": "Explore our featured pieces in 3D, and see every room come together before it comes home.",
         "cta_label": "Shop the collection", "cta_link": "/shop", "image": "/media/site/living-warm.jpg", "image_source": SOURCE},
        {"kicker": "New in bedroom", "title": "Rest,", "accent": "beautifully.",
         "text": "Soft shapes, solid frames and colours that calm the room.",
         "cta_label": "Explore beds", "cta_link": "/shop?category=beds", "image": "/media/site/bedroom.jpg", "image_source": SOURCE},
        {"kicker": "Ask Nest, our stylist", "title": "A corner", "accent": "made for you.",
         "text": "Tell our assistant your room and budget, and it will pick matching pieces.",
         "cta_label": "See offers", "cta_link": "/shop", "image": "/media/site/reading-nook.jpg", "image_source": SOURCE},
    ]}),
    ("furnish_room", "Furnish the room (3D)", {
        "kicker": "Scroll to furnish", "title": "An empty room.", "accent": "A full home.",
        "text": ROOM_TEXT,
        "video": "", "poster": "", "default_style": "Classic", "empty_image": "", "image_source": "", **SHOP_TEXT,
        "styles": [
            {"name": "Modern", "image": "", "wall": "#e9e4da", "floor": "#b9a184", "art": "#26262a",
             "products": "modern-grey-l-shaped-sectional-sofa:grey, modern-gold-framed-marble-side-table:gold, arc-floor-lamp:black, ivory-boucle-swivel-armchair:beige, industrial-black-metal-and-wood-bookshelf-styled-w:black, three-green-and-cream-ceramic-vases:beige"},
            {"name": "Classic", "image": "", "wall": "#eadcc3", "floor": "#7a5134", "art": "#8c3b2e",
             "products": "emerald-velvet-sofa-in-warm-studio-light:green, teak-coffee-table:brown, modern-gold-arc-floor-lamp:gold, mustard-velvet-channel-tufted-lounge-chair:mustard, styled-walnut-bookshelf-with-natural-decor:brown, framed-botanical-geometry-in-gold-and-green:gold"},
            {"name": "Earthy", "image": "", "wall": "#dcc6a8", "floor": "#9c7653", "art": "#3f6b55",
             "products": "cream-boucle-loveseat-on-oak-legs:beige, warm-walnut-nesting-coffee-tables:brown, walnut-tripod-lamp-with-pothos-shelf-decor:brown, woven-rattan-accent-chair:beige, natural-braided-jute-rug-spiral:beige, ribbed-terracotta-pot-with-lush-monstera:terracotta"},
        ]}),
    ("featured_products", "Featured products", {"kicker": "Loved this season", "title": "Featured", "accent": "pieces",
                                                "cta_label": "View all", "cta_link": "/shop", "limit": 8}),
    ("story_build", "Scroll-built sofa", {"kicker": "Scroll to build", "title": "From timber to", "accent": "home.",
                                          "video": "", "poster": "", "image_source": "",
                                          "layers": [{"name": "Timber frame", "text": "Seasoned hardwood rails carry the weight.", "video_start": ""},
                                                     {"name": "Woven support", "text": "Elastic belts spread pressure across the seat.", "video_start": ""},
                                                     {"name": "Foam core", "text": "High-density foam keeps its shape.", "video_start": ""},
                                                     {"name": "Fabric cover", "text": "Stitched upholstery in the colour you choose.", "video_start": ""}]}),
    ("categories", "Shop by category", {"kicker": "Browse", "title": "Shop by", "accent": "category",
                                        "image_source": SOURCE}),
    ("offers", "Offers", {"kicker": "Limited time", "title": "Offers worth", "accent": "a look",
                          "note": "Use code WELCOME10 for 10% off your first order above ₹5,000."}),
    ("story_layers", "Inside the sofa", {"kicker": "What is inside", "title": "Under the", "accent": "fabric.",
                                         "layers": [{"name": "Timber frame", "text": "Kiln-dried wood, joined and screwed."},
                                                    {"name": "Woven support", "text": "Belts that stay springy for years."},
                                                    {"name": "Foam core", "text": "Firm base, soft top layer."},
                                                    {"name": "Fabric cover", "text": "Removable, easy-care fabric."}]}),
    ("product_gallery", "Turning gallery", {"kicker": "Just arrived", "title": "New arrivals,", "accent": "turning for you.",
                                            "source": "new", "category": "",
                                            "hint": "Drag to turn · hover to pause · click a piece to open it"}),
    ("features", "Why NESTIQUE", {"kicker": "Why NESTIQUE", "title": "Made to be", "accent": "lived with", "items": [
        {"title": "See it in 3D", "text": "Rotate featured pieces in 3D before you buy."},
        {"title": "Honest pricing", "text": "Offers, coupons, GST and delivery are shown before you pay."},
        {"title": "Track every step", "text": "Follow your order from packing to your door."},
        {"title": "A stylist on call", "text": "Nest answers questions and can build your cart with you."}]}),
    ("testimonials", "Testimonials", {"kicker": "Customer Testimonials", "title": "What Our Customers Say",
                                      "accent": "", "image": ""}),
    ("blog_latest", "From the journal", {"kicker": "The journal", "title": "Ideas for", "accent": "every room", "limit": 3}),
    ("cta_banner", "Closing banner", {"title": "Ready to tell", "accent": "your story?",
                                      "text": "Start with one piece, or let Nest plan the whole room.",
                                      "cta_label": "Start shopping", "cta_link": "/shop", "image": ""}),
]
ABOUT = [
    ("image_text", "Our story", {"kicker": "About us", "title": "Creative, distinctive,", "accent": "contemporary.",
                                 "text": "NESTIQUE makes furniture and decor for homes that tell their own story. We pair honest materials with designs you can explore in 3D, so you know exactly what is coming home.",
                                 "image": "", "image_source": "", "cta_label": "Shop now", "cta_link": "/shop"}),
    ("features", "Our values", {"kicker": "What we care about", "title": "Our", "accent": "values", "items": [
        {"title": "Craft", "text": "Solid frames and careful finishing."},
        {"title": "Clarity", "text": "Clear prices and clear policies."},
        {"title": "Care", "text": "Help before and after you buy."}]}),
    ("story_layers", "How it is made", {"kicker": "How it is made", "title": "Built in", "accent": "layers.",
                                        "video": "", "poster": "", "image_source": "",
                                        "layers": [{"name": "Timber frame", "text": "The strong base.", "video_start": ""},
                                                   {"name": "Woven support", "text": "The springy middle.", "video_start": ""},
                                                   {"name": "Foam core", "text": "The comfort.", "video_start": ""},
                                                   {"name": "Fabric cover", "text": "The finish you choose.", "video_start": ""}]}),
    ("cta_banner", "About banner", {"title": "Come", "accent": "say hello.", "text": "Questions about a piece? We are happy to help.",
                                    "cta_label": "Contact us", "cta_link": "/contact", "image": ""}),
]
CONTACT = [
    ("contact_info", "Contact details", {"kicker": "Contact", "title": "We'd love to", "accent": "hear from you",
                                         "text": "Write to us about orders, custom sizes or styling advice.", "hours": "Mon–Sat, 10 am – 7 pm"}),
    ("contact_form", "Contact form", {"title": "Send a message", "button": "Send message",
                                      "success": "Thank you! We have emailed you a copy and will reply soon."}),
]
# invented examples for the demo; always shown with a "Sample review" tag
# (name, photo file in media/testimonials/, quote)
SAMPLE_REVIEWS = [
    ("Priya R.", "priya-r.jpg",
     "Absolutely love the sofa and living room collection! The quality is excellent and it has completely transformed our home."),
    ("Arun K.", "arun-k.jpg",
     "Great designs, timely delivery and safe packaging. The online 3D view helped us choose the perfect piece for our space."),
    ("Meena S.", "meena-s.jpg",
     "Beautiful and unique home decor items! The finishing and details are just like the pictures. Highly recommended!"),
    ("Sathish M.", "sathish-m.jpg",
     "The bedroom set is stylish, comfortable and very sturdy. Installation was quick and hassle-free."),
    ("Divya P.", "divya-p.jpg",
     "I loved the variety of styles and budget-friendly options. The customer support team was very helpful throughout."),
    ("Karthik V.", "karthik-v.jpg",
     "From browsing to delivery, the entire experience was smooth. The decor pieces add a premium look to our home."),
]
KNOWLEDGE = [
    ("Delivery and shipping", "delivery shipping dispatch time charges",
     "We deliver across India. Orders are usually dispatched in 2–4 working days and delivered in 5–10 working days, depending on the city. Delivery is free for orders of ₹25,000 or more after discounts; otherwise a flat ₹499 delivery charge applies. You will receive the courier name and tracking number by email when your order ships."),
    ("Returns and refunds", "return refund exchange damaged",
     "Unused items in original packaging can be returned within 7 days of delivery. If an item arrives damaged, email us photos within 48 hours and we will arrange a replacement or refund. Refunds go back to the original payment method within 5–7 working days after we receive the item. Cash on Delivery refunds are made by bank transfer."),
    ("Warranty", "warranty guarantee frame",
     "Sofa, chair and bed frames carry a 1-year warranty against manufacturing defects. Fabric, foam and finishes carry a 6-month warranty. The warranty does not cover normal wear, misuse or damage from moisture or direct sunlight."),
    ("Payment options", "payment cod cash upi card razorpay",
     "You can pay online through Razorpay (cards, UPI, net banking and wallets) or choose Cash on Delivery. Prices are in Indian rupees. GST is added at checkout and shown before you pay."),
    ("Order tracking", "track order status tracking number",
     "Sign in and open My Orders to see each order's status and tracking history. You can also use the Track Order page with your order number and email. We email you whenever the status changes."),
    ("Furniture care", "care clean maintain wood fabric",
     "Dust wooden furniture with a soft dry cloth and avoid harsh chemicals. Keep furniture away from direct sunlight and damp walls. Vacuum fabric gently and blot spills straight away with a clean cloth."),
    ("Assembly", "assembly install setup",
     "Sofas, armchairs and lamps arrive ready to use. Beds, desks, tables and shelves need simple assembly with the tools included. Free assembly is available in selected cities; ask us on the Contact page."),
    ("Contact and store hours", "contact phone email hours support",
     "You can reach us through the Contact page or by email. Our team replies Monday to Saturday, 10 am to 7 pm."),
]
POSTS = [
    ("How to plan a cosy reading corner", "plan-a-cosy-reading-corner",
     "Choose a chair, a light and a little storage, and a quiet corner becomes your favourite spot.",
     "A reading corner needs only three things: a chair you can sink into, good light and somewhere to put your book down.\n\n## Start with the chair\nPick an armchair with a supportive back and arms at a comfortable height. Compact chairs fit small rooms without crowding them.\n\n## Add warm light\nA floor lamp placed slightly behind your shoulder lights the page without glare. Warm white bulbs feel calmer in the evening.\n\n## Finish with a shelf and a plant\nAn open shelf keeps your next book close, and a plant softens the corner."),
    ("Choosing a sofa colour for small rooms", "sofa-colour-for-small-rooms",
     "Light neutrals open up a room, while deep greens add warmth without feeling heavy.",
     "Colour changes how big a room feels.\n\n## Light and airy\nBeige and soft grey reflect light and make a small room feel open.\n\n## Deep and cosy\nForest green and mustard feel rich and warm. Balance them with light walls and wooden accents.\n\n## Try it first\nUse the colour switcher on any product page to see each option in 3D."),
    ("Caring for wooden furniture", "caring-for-wooden-furniture",
     "Simple habits keep wood looking good for years.",
     "Wood is easy to care for if you follow a few habits.\n\n## Dust gently\nUse a soft, dry cloth. Avoid sprays with alcohol or ammonia.\n\n## Mind the sun and damp\nDirect sun fades finishes, and damp walls can swell wood. Leave a small gap between furniture and walls.\n\n## Use coasters\nHot cups and wet glasses can mark the surface."),
]


def add_sample_reviews():
    """Add the sample reviews that are not there yet, and return how many were added."""
    added = 0
    for i, (name, photo, quote) in enumerate(SAMPLE_REVIEWS):
        if not Testimonial.objects.filter(name=name, quote=quote).exists():
            found = media_exists(f"testimonials/{photo}")  # initials are shown without it
            Testimonial.objects.create(name=name, quote=quote, rating=5, order=i, is_sample=True,
                                       photo_url=f"{settings.MEDIA_URL}testimonials/{photo}" if found else "")
            added += 1
    return added


# footer: "{year}" is replaced by the current year when the page is shown
DEFAULT_COPYRIGHT = "© {year} NESTIQUE. All rights reserved."
DEFAULT_SOCIAL = {"instagram": "https://www.instagram.com/accounts/login/",
                  "facebook": "https://www.facebook.com/login/", "x": "https://x.com/i/flow/login"}
QUICK_LINKS = [("Home", "/"), ("Shop", "/shop"), ("About", "/about"), ("Journal", "/blog"), ("Contact", "/contact"),
               ("Track order", "/track"), ("My account", "/account")]
REMOVED_LINES = ("Project demo – no real orders are fulfilled.", "Product images are AI-generated samples.")


def tidy_copyright(text):
    """The new default for an empty or original copyright line; your own wording only loses the two removed sentences."""
    for line in REMOVED_LINES:
        text = text.replace(line, "")
    text = " ".join(text.split())
    return DEFAULT_COPYRIGHT if text in ("", "© NESTIQUE.", "© NESTIQUE") else text


def apply_footer_defaults():
    """Bring the footer settings up to date without touching anything you wrote. Safe to run again."""
    changes = []
    s = SiteSettings.load()
    social = dict(s.social or {})
    if "x" not in social:  # not updated yet: fill the empty links once; after that a link you clear stays cleared
        for key, url in DEFAULT_SOCIAL.items():
            if not social.get(key):
                social[key] = url
        for key in ("pinterest", "youtube"):  # the footer has no icons for these; dropped only when empty
            if key in social and not social[key]:
                del social[key]
    if social != (s.social or {}):
        s.social = social
        changes.append("social links")
    copyright_text = tidy_copyright(s.copyright or "")
    if copyright_text != s.copyright:
        s.copyright = copyright_text
        changes.append("copyright line")
    if changes:
        s.save()
    if not FooterLink.objects.filter(column="Quick Links").exists():
        for i, (label, url) in enumerate(QUICK_LINKS):
            FooterLink.objects.create(column="Quick Links", label=label, url=url, order=i)
        changes.append("Quick Links column")
    return changes


class Command(BaseCommand):
    help = "Add starter content"

    def handle(self, *args, **opts):
        s = SiteSettings.load()
        if not s.footer_about:
            s.email = os.getenv("STORE_EMAIL") or "hello@nestique.local"
            s.phone = "+91 00000 00000"
            s.address = "Your store address, City, State"
            s.footer_about = "Creative, distinctive and contemporary furniture and decor. Your Space. Your Story."
            s.copyright = DEFAULT_COPYRIGHT
            s.social = dict(DEFAULT_SOCIAL)
            s.announcement = "Free delivery on orders above ₹25,000 · Use WELCOME10 for 10% off"
            s.save()
        if not NavItem.objects.exists():
            for i, (label, url) in enumerate([("Home", "/"), ("Shop", "/shop"), ("About", "/about"),
                                              ("Blog", "/blog"), ("Contact", "/contact"), ("Track order", "/track")]):
                NavItem.objects.create(label=label, url=url, order=i)
        apply_footer_defaults()
        for slug, title, sections in [("home", "Home", HOME), ("about", "About", ABOUT), ("contact", "Contact", CONTACT)]:
            page, created = Page.objects.get_or_create(slug=slug, defaults={"title": title})
            if created:
                for i, (kind, label, content) in enumerate(sections):
                    Section.objects.create(page=page, kind=kind, label=label, order=i,
                                           content=fill_media(kind, content, page=slug))
        if not Category.objects.exists():
            for i, (name, slug) in enumerate(CATEGORIES):
                Category.objects.create(name=name, slug=slug, order=i, image_url=CATEGORY_IMAGES.get(slug, ""))
        if not Product.objects.exists():
            for name, slug, cat, room, price, stock, shape, colors, featured, desc in PRODUCTS:
                Product.objects.create(name=name, slug=slug, category=Category.objects.get(slug=cat), room=room,
                                       price=price, stock=stock, shape=shape, colors=colors, featured=featured,
                                       description=desc)
        if not Offer.objects.exists():
            Offer.objects.create(title="Sofa season", description="On every sofa", percent=15,
                                 category=Category.objects.get(slug="sofas"), ends=timezone.now() + timedelta(days=30))
            Offer.objects.create(title="Light up", description="On all lighting", percent=10,
                                 category=Category.objects.get(slug="lighting"), ends=timezone.now() + timedelta(days=30))
        if not Coupon.objects.exists():
            Coupon.objects.create(code="WELCOME10", description="10% off your first order", kind="percent", value=10, min_order=5000)
            Coupon.objects.create(code="FLAT1000", description="₹1,000 off orders above ₹20,000", kind="flat", value=1000, min_order=20000)
        if not Testimonial.objects.exists():
            add_sample_reviews()
        if not KnowledgeArticle.objects.exists():
            for title, tags, content in KNOWLEDGE:
                KnowledgeArticle.objects.create(title=title, tags=tags, content=content, is_sample=True)
        if not Post.objects.exists():
            for i, (title, slug, excerpt, body) in enumerate(POSTS):
                Post.objects.create(title=title, slug=slug, excerpt=excerpt, body=body, is_sample=True,
                                    published_at=timezone.now() - timedelta(days=3 * i + 1))
        email, password = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
        if settings.PRODUCTION:
            # online, the admin is created only by "create_admin_from_env", which refuses weak passwords
            self.stdout.write("Admin account not created here (online mode). Use: python manage.py create_admin_from_env")
        elif email and password and not User.objects.filter(email__iexact=email).exists():
            User.objects.create_superuser(email=email, password=password, name="Store Admin")
            self.stdout.write(f"Admin account created: {email}")
        self.stdout.write(self.style.SUCCESS("Starter content is ready."))
