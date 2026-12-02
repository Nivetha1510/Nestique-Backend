import hashlib
import hmac
import json
import re
import struct
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts import google_auth
from apps.accounts.models import User
from apps.agent import views as agent_views
from apps.agent import vision
from apps.catalog.models import Product
from apps.cms.management.commands import link_models
from apps.cms.models import Section, SiteSettings, Testimonial
from apps.orders.models import Order


def code_from_mail():
    return re.search(r"code is (\d{6})", mail.outbox[-1].body).group(1)


@override_settings(RAZORPAY_KEY_ID="rzp_test_x", RAZORPAY_KEY_SECRET="secret", RAZORPAY_WEBHOOK_SECRET="hook", XAI_API_KEY="")
class StoreTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", stdout=open("/dev/null", "w"))

    def setUp(self):
        cache.clear()
        self.c = APIClient()

    def signup(self, email="asha@example.com", password="Strong@123"):
        r = self.c.post("/api/auth/register", {"name": "Asha", "email": email, "password": password}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        r = self.c.post("/api/auth/verify-otp", {"code": code_from_mail()}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return User.objects.get(email=email)

    def address(self):
        return self.c.post("/api/auth/addresses", {"full_name": "Asha", "phone": "9999999999", "line1": "1 Main Rd",
                                                   "city": "Coimbatore", "state": "TN", "pincode": "641001"}, format="json").json()

    # accounts
    def test_weak_password_rejected(self):
        r = self.c.post("/api/auth/register", {"name": "A B", "email": "a@example.com", "password": "password"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("password", r.json())

    def test_login_needs_otp_and_wrong_code_fails(self):
        self.signup()
        self.c.post("/api/auth/logout")
        r = self.c.post("/api/auth/login", {"email": "asha@example.com", "password": "Strong@123"}, format="json")
        self.assertTrue(r.json()["otp_required"])
        self.assertIsNone(self.c.get("/api/auth/me").json()["user"])
        self.assertEqual(self.c.post("/api/auth/verify-otp", {"code": "000000"}, format="json").status_code, 400)
        self.assertEqual(self.c.post("/api/auth/verify-otp", {"code": code_from_mail()}, format="json").status_code, 200)
        self.assertEqual(self.c.get("/api/auth/me").json()["user"]["email"], "asha@example.com")

    def test_password_reset(self):
        self.signup()
        self.c.post("/api/auth/password-reset", {"email": "asha@example.com"}, format="json")
        uid, token = re.search(r"reset-password/([^/]+)/(\S+)", mail.outbox[-1].body).groups()
        bad = self.c.post("/api/auth/password-reset/confirm", {"uid": uid, "token": token, "password": "weak"}, format="json")
        self.assertEqual(bad.status_code, 400)
        ok = self.c.post("/api/auth/password-reset/confirm", {"uid": uid, "token": token, "password": "Newer@456"}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(User.objects.get(email="asha@example.com").check_password("Newer@456"))

    # cart and pricing
    def test_offer_coupon_tax_shipping(self):
        sofa = Product.objects.get(slug="aria-3-seater-sofa")
        r = self.c.post("/api/cart/items", {"product_id": sofa.id, "color": "green", "qty": 1}, format="json").json()
        item = r["items"][0]
        self.assertEqual(item["unit_price"], 32999 - 32999 * 15 // 100)  # 15% sofa offer
        r = self.c.post("/api/cart/coupon", {"code": "welcome10"}, format="json").json()
        after = 28050
        self.assertEqual(r["coupon_discount"], after // 10)
        taxable = after - after // 10
        self.assertEqual(r["tax"], round(taxable * 0.18))
        self.assertEqual(r["shipping"], 0)  # over ₹25,000
        self.assertEqual(r["total"], taxable + round(taxable * 0.18))

    def test_guest_cart_moves_to_account_on_login(self):
        lamp = Product.objects.get(slug="arc-floor-lamp")
        self.c.post("/api/cart/items", {"product_id": lamp.id, "color": "gold"}, format="json")
        self.signup()
        self.assertEqual(self.c.get("/api/cart/").json()["count"], 1)

    # orders
    def test_cod_checkout_reduces_stock_and_emails(self):
        self.signup()
        chair = Product.objects.get(slug="study-chair")
        self.c.post("/api/cart/items", {"product_id": chair.id, "color": "black", "qty": 2}, format="json")
        addr = self.address()["id"]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.c.post("/api/orders/checkout", {"address_id": addr, "payment_method": "cod"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Product.objects.get(pk=chair.id).stock, 23)
        self.assertEqual(self.c.get("/api/cart/").json()["count"], 0)
        self.assertTrue(any("confirmed" in m.subject for m in mail.outbox))
        number = r.json()["order"]["number"]
        t = APIClient().get("/api/orders/track", {"number": number, "email": "asha@example.com"})
        self.assertEqual(t.json()["status"], "placed")

    def test_oversell_blocked(self):
        self.signup()
        bed = Product.objects.get(slug="haven-queen-bed")
        self.c.post("/api/cart/items", {"product_id": bed.id, "color": "grey", "qty": 5}, format="json")
        Product.objects.filter(pk=bed.id).update(stock=2)
        r = self.c.post("/api/orders/checkout", {"address_id": self.address()["id"], "payment_method": "cod"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Product.objects.get(pk=bed.id).stock, 2)

    @mock.patch("apps.payments.razorpay.httpx.post")
    def test_razorpay_signature_and_webhook(self, post):
        post.return_value = mock.Mock(status_code=200, json=lambda: {"id": "order_TEST1"}, raise_for_status=lambda: None)
        self.signup()
        lamp = Product.objects.get(slug="arc-floor-lamp")
        self.c.post("/api/cart/items", {"product_id": lamp.id, "color": "black"}, format="json")
        r = self.c.post("/api/orders/checkout", {"address_id": self.address()["id"], "payment_method": "razorpay"}, format="json")
        pay = r.json()["payment"]
        self.assertEqual(pay["razorpay_order_id"], "order_TEST1")
        body = {"order_number": pay["order_number"], "razorpay_order_id": "order_TEST1", "razorpay_payment_id": "pay_1"}
        bad = self.c.post("/api/payments/verify", {**body, "razorpay_signature": "fake"}, format="json")
        self.assertEqual(bad.status_code, 400)
        sig = hmac.new(b"secret", b"order_TEST1|pay_1", hashlib.sha256).hexdigest()
        ok = self.c.post("/api/payments/verify", {**body, "razorpay_signature": sig}, format="json")
        self.assertEqual(ok.json()["payment_status"], "paid")
        raw = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_1", "order_id": "order_TEST1"}}}})
        self.assertEqual(self.c.post("/api/payments/webhook", raw, content_type="application/json",
                                     HTTP_X_RAZORPAY_SIGNATURE="wrong").status_code, 400)
        good = hmac.new(b"hook", raw.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(self.c.post("/api/payments/webhook", raw, content_type="application/json",
                                     HTTP_X_RAZORPAY_SIGNATURE=good).status_code, 200)

    # admin
    def test_admin_protected_and_tracking_update(self):
        self.signup()
        self.assertEqual(self.c.get("/api/admin/stats").status_code, 403)
        chair = Product.objects.get(slug="study-chair")
        self.c.post("/api/cart/items", {"product_id": chair.id, "color": "brown"}, format="json")
        number = self.c.post("/api/orders/checkout", {"address_id": self.address()["id"], "payment_method": "cod"},
                             format="json").json()["order"]["number"]
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        r = admin.patch(f"/api/admin/orders-list/{number}", {"status": "shipped", "courier": "Delhivery",
                                                             "tracking_number": "DL123", "note": "Left warehouse"}, format="json")
        self.assertEqual(r.json()["tracking_number"], "DL123")
        self.assertEqual(len(r.json()["events"]), 2)
        admin.patch(f"/api/admin/orders-list/{number}", {"status": "cancelled"}, format="json")
        self.assertEqual(Product.objects.get(pk=chair.id).stock, 25)
        self.assertEqual(admin.patch(f"/api/admin/orders-list/{number}", {"status": "placed"}, format="json").status_code, 400)
        stats = admin.get("/api/admin/stats").json()
        self.assertIn("in_carts", stats)

    def test_admin_edits_content(self):
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        hero = admin.get("/api/admin/sections/?page=1").json()[0]
        hero["content"]["slides"][0]["cta_label"] = "Discover"
        admin.put(f"/api/admin/sections/{hero['id']}/", hero, format="json")
        page = self.c.get("/api/pages/home").json()
        self.assertEqual(page["sections"][0]["content"]["slides"][0]["cta_label"], "Discover")
        r = admin.post("/api/admin/products/", {"name": "Test Stool", "category": 2, "price": 999, "stock": 3,
                                                "shape": "chair", "colors": ["brown"], "images": [
                                                    {"url": "/media/x.jpg", "alt": "stool", "source": "own photo"}]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.c.get("/api/products/test-stool").json()["images"][0]["source"], "own photo")

    # photos and fresh look
    def test_link_original_photos_is_repeatable(self):
        match = Product.objects.create(name="Cane chair", slug="mid-century-cane-dining-chair", category_id=2, price=999)
        match.images.create(url="/media/products/cane.jpg", source="AI-generated sample image")
        for _ in range(2):
            call_command("link_original_photos", stdout=StringIO())
        images = Product.objects.get(slug="study-chair").images.all()
        self.assertEqual([(i.url, i.source) for i in images],
                         [("/media/products/cane.jpg", "AI-generated sample image")])
        self.assertFalse(Product.objects.get(slug="writing-desk").images.exists())  # no match available

    def test_apply_fresh_look_updates_old_hero_and_keeps_edits(self):
        hero = Section.objects.get(page__slug="home", kind="hero")
        hero.content = {"slides": [{"title": "Mine", "image": "", "shape": "sofa", "color": "green"},
                                   {"title": "Two", "image": "/media/uploads/own.jpg"}, {"title": "Three"}]}
        hero.save()
        for _ in range(2):
            call_command("apply_fresh_look", stdout=StringIO())
        hero.refresh_from_db()
        one, two, three = hero.content["slides"]
        self.assertEqual(one, {"title": "Mine", "image": "/media/site/living-warm.jpg",
                               "image_source": "AI-generated sample image"})
        self.assertEqual((two["image"], two["image_source"]), ("/media/uploads/own.jpg", ""))
        self.assertEqual(three["image"], "/media/site/reading-nook.jpg")

    # room photos and sofa video
    def test_apply_fresh_look_adds_media_only_when_files_exist(self):
        def content(kind):
            return Section.objects.get(page__slug="home", kind=kind).content

        def run(*args):
            call_command("apply_fresh_look", *args, stdout=StringIO())

        room = Section.objects.get(page__slug="home", kind="furnish_room")
        room.content = {"title": "My title", "styles": [{"name": "Modern", "image": "/media/uploads/own.jpg"},
                                                        {"name": "Classic"}]}
        room.save()
        Section.objects.filter(page__slug="home", kind="story_build").update(content={"title": "Build"})
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            run()
            self.assertEqual(content("furnish_room"), room.content)
            self.assertEqual(content("story_build"), {"title": "Build"})
            site = Path(media) / "site"
            site.mkdir()
            for name in ["room-empty.jpg.png", "room-modern.jpg", "room-classic.jpg.png", "sofa-build.mp4"]:
                (site / name).write_bytes(b"x")
            run()
            first = content("furnish_room"), content("story_build")
            run()
            self.assertEqual((content("furnish_room"), content("story_build")), first)
            room_now, story = first
            self.assertEqual(room_now["title"], "My title")
            self.assertEqual(room_now["empty_image"], "/media/site/room-empty.jpg.png")
            self.assertEqual([s["image"] for s in room_now["styles"]],
                             ["/media/uploads/own.jpg", "/media/site/room-classic.jpg.png"])
            self.assertEqual(story, {"title": "Build", "video": "/media/site/sofa-build.mp4",
                                     "image_source": "AI-generated sample image"})
            run("--force")
            self.assertEqual(content("furnish_room")["styles"][0]["image"], "/media/site/room-modern.jpg")

    def test_apply_fresh_look_prefers_new_files_and_sets_caption_times(self):
        def section(kind):
            return Section.objects.get(page__slug="home", kind=kind)

        def change(kind, **values):
            s = section(kind)
            s.content.update(values)
            s.save()

        change("furnish_room", text="Scroll and watch the room fill, then switch styles. Tap any piece to add it to your cart.",
               empty_image="/media/site/room-empty.jpg.png", image_source="", title="Mine")
        change("story_build", video="/media/site/sofa-build.mp4",
               layers=[{"name": "A"}, {"name": "B", "video_start": 0}, {"name": "C", "video_start": ""}, {"name": "D"}])
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            site = Path(media) / "site"
            site.mkdir()
            for name in ["room-empty.jpg", "room-empty.jpg.png", "sofa-build.mp4", "sofa-build-scrub.mp4"]:
                (site / name).write_bytes(b"x")
            call_command("apply_fresh_look", stdout=StringIO())
            room, build = section("furnish_room").content, section("story_build").content
            self.assertEqual(room["empty_image"], "/media/site/room-empty.jpg")
            self.assertEqual(room["text"], "Scroll to watch the room fill, switch styles, then shop the look below.")
            self.assertEqual((room["title"], room["image_source"]), ("Mine", ""))  # other edits stay
            self.assertEqual(build["video"], "/media/site/sofa-build-scrub.mp4")
            self.assertEqual([x["video_start"] for x in build["layers"]], [0, 0, 2.1, 3.6])
            self.assertEqual([x["name"] for x in build["layers"]], ["A", "B", "C", "D"])

            # your own text and video are left alone, and get no caption times from our video
            change("furnish_room", text="My words")
            change("story_build", video="/media/uploads/own.mp4", layers=[{"name": "A"}])
            call_command("apply_fresh_look", stdout=StringIO())
            self.assertEqual(section("furnish_room").content["text"], "My words")
            build = section("story_build").content
            self.assertEqual((build["video"], build["layers"]), ("/media/uploads/own.mp4", [{"name": "A"}]))

    def test_about_layers_video_is_added_only_when_the_file_exists(self):
        def layers(page="about"):
            return Section.objects.get(page__slug=page, kind="story_layers")

        run = lambda: call_command("apply_fresh_look", stdout=StringIO())  # noqa: E731
        home_before = layers("home").content
        blank = layers().content  # the seed may already have found your real video file: start without one
        blank["video"] = ""
        for layer in blank["layers"]:
            layer["video_start"] = ""
        Section.objects.filter(pk=layers().pk).update(content=blank)
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            site = Path(media) / "site"
            site.mkdir()
            (site / "sofa-layers.mp4").write_bytes(b"x")  # not encoded for scrolling: not used
            run()
            self.assertEqual(layers().content.get("video", ""), "")
            (site / "sofa-layers-scrub.mp4").write_bytes(b"x")
            run()
            about = layers().content
            self.assertEqual(about["video"], "/media/site/sofa-layers-scrub.mp4")
            self.assertEqual([x["video_start"] for x in about["layers"]], [3.5, 4.25, 4.5, 5.75])
            self.assertEqual(about["title"], "Built in")
            self.assertEqual(layers("home").content, home_before)  # Home's own layers section is untouched
            about["layers"][0]["video_start"] = 1  # your own caption time stays
            Section.objects.filter(pk=layers().pk).update(content=about)
            run()
            self.assertEqual(layers().content["layers"][0]["video_start"], 1)

    def test_apply_fresh_look_adds_room_video_only_when_it_exists(self):
        def room():
            return Section.objects.get(page__slug="home", kind="furnish_room")

        def run():
            call_command("apply_fresh_look", stdout=StringIO())
            return room().content

        section = room()
        section.content = {"title": "Mine", "styles": []}
        section.save()
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            site = Path(media) / "site"
            site.mkdir()
            (site / "room-empty.jpg").write_bytes(b"x")
            content = run()  # photos only: no video, no poster
            self.assertNotIn("video", content)
            self.assertNotIn("poster", content)
            (site / "room-furnish.mp4").write_bytes(b"x")
            content = run()
            self.assertEqual((content["video"], content["poster"], content["title"]),
                             ("/media/site/room-furnish.mp4", "/media/site/room-empty.jpg", "Mine"))
            (site / "room-furnish-scrub.mp4").write_bytes(b"x")
            content = run()
            self.assertEqual(content["video"], "/media/site/room-furnish-scrub.mp4")
            self.assertEqual(run(), content)

    def test_admin_upload_accepts_mp4_up_to_25_mb(self):
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))

        def upload(name, mb):
            return admin.post("/api/admin/upload", {"file": SimpleUploadedFile(name, b"0" * int(mb * 1024 * 1024))},
                              format="multipart")

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            ok = upload("clip.mp4", 9)
            self.assertEqual(ok.status_code, 201, ok.content)
            self.assertTrue(ok.json()["url"].endswith(".mp4"))
            big = upload("clip.mp4", 25.5)
            self.assertEqual(big.status_code, 400)
            self.assertIn("25.5 MB", big.json()[0])
            self.assertIn("limit for videos is 25 MB", big.json()[0])
            self.assertIn("limit for images is 8 MB", upload("photo.jpg", 9).json()[0])
            self.assertEqual(upload("clip.mov", 1).status_code, 400)

    def test_footer_has_no_demo_lines_and_image_sources_are_kept(self):
        settings = self.c.get("/api/site").json()["settings"]
        self.assertNotIn("footer_note", settings)
        self.assertEqual(settings["copyright"], "© {year} NESTIQUE. All rights reserved.")
        self.assertNotIn("Project demo", settings["copyright"])
        self.assertEqual(settings["social"], {"instagram": "https://www.instagram.com/accounts/login/",
                                              "facebook": "https://www.facebook.com/login/", "x": "https://x.com/i/flow/login"})
        links = self.c.get("/api/site").json()["footer"]
        self.assertEqual([l["label"] for l in next(c for c in links if c["title"] == "Quick Links")["links"]],
                         ["Home", "Shop", "About", "Journal", "Contact", "Track order", "My account"])
        hero = Section.objects.get(page__slug="home", kind="hero")
        self.assertEqual(hero.content["slides"][0]["image_source"], "AI-generated sample image")

    def test_old_footer_settings_are_updated_and_your_edits_kept(self):
        from apps.cms.models import FooterLink
        run = lambda: call_command("apply_fresh_look", stdout=StringIO())  # noqa: E731
        s = SiteSettings.load()  # what an older database holds
        s.copyright = "© NESTIQUE. Project demo – no real orders are fulfilled."
        s.social = {"instagram": "https://instagram.com/mine", "facebook": "", "pinterest": "", "youtube": ""}
        s.save()
        FooterLink.objects.filter(column="Quick Links").delete()
        run()
        s = SiteSettings.load()
        self.assertEqual(s.copyright, "© {year} NESTIQUE. All rights reserved.")
        self.assertEqual(s.social, {"instagram": "https://instagram.com/mine", "facebook": "https://www.facebook.com/login/",
                                    "x": "https://x.com/i/flow/login"})
        self.assertEqual(FooterLink.objects.filter(column="Quick Links").count(), 7)
        s.copyright = "© {year} Mine Ltd. Project demo – no real orders are fulfilled. Made in India."
        s.social = {**s.social, "facebook": ""}  # cleared on purpose to hide the icon
        s.save()
        run()
        s = SiteSettings.load()
        self.assertEqual(s.copyright, "© {year} Mine Ltd. Made in India.")  # your wording stays
        self.assertEqual(s.social["facebook"], "")  # and the cleared link is not filled again
        self.assertEqual(FooterLink.objects.filter(column="Quick Links").count(), 7)

    # newsletter
    def subscribe(self, email, client=None):
        return (client or self.c).post("/api/newsletter/", {"email": email}, format="json")

    def test_newsletter_valid_invalid_and_duplicate(self):
        from apps.contact.models import NewsletterSubscriber
        r = self.subscribe("  Asha@Example.com ")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(NewsletterSubscriber.objects.get().email, "asha@example.com")
        for bad in ("", "not-an-email", "a@", "@b.com", "x" * 260 + "@example.com"):
            r = self.subscribe(bad)
            self.assertEqual(r.status_code, 400, bad)
            self.assertIn("valid email", r.json()["email"][0])
        r = self.subscribe("asha@example.com")  # the same address again: friendly, not an error, no second row
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["duplicate"])
        self.assertIn("already subscribed", r.json()["message"])
        self.assertEqual(NewsletterSubscriber.objects.count(), 1)

    def test_newsletter_is_rate_limited_and_needs_the_csrf_token(self):
        for n in range(8):
            self.assertEqual(self.subscribe(f"p{n}@example.com").status_code, 201)
        self.assertEqual(self.subscribe("p9@example.com").status_code, 429)
        cache.clear()
        strict = APIClient(enforce_csrf_checks=True)
        self.assertEqual(self.subscribe("csrf@example.com", strict).status_code, 403)
        token = strict.get("/api/auth/csrf").cookies["csrftoken"].value
        r = strict.post("/api/newsletter/", {"email": "csrf@example.com"}, format="json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 201, r.content)

    def test_admin_lists_and_exports_subscribers(self):
        self.subscribe("one@example.com")
        self.subscribe("+two@example.com")
        self.assertEqual(self.c.get("/api/admin/newsletter/").status_code, 403)
        self.assertEqual(self.c.get("/api/admin/newsletter-export").status_code, 403)
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        self.assertEqual(len(admin.get("/api/admin/newsletter/").json()), 2)
        res = admin.get("/api/admin/newsletter-export")
        self.assertEqual(res["Content-Type"], "text/csv; charset=utf-8")
        text = res.content.decode()
        self.assertIn("one@example.com", text)
        self.assertIn("'+two@example.com", text)  # a spreadsheet cannot read it as a formula


    # 3D models
    def test_link_models_is_repeatable_and_keeps_admin_uploads(self):
        def glb(path):
            body = json.dumps({"asset": {"version": "2.0", "copyright": "Test author"}}).encode().ljust(80)
            path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 20 + len(body), len(body), b"JSON") + body)

        def run(*args):
            out = StringIO()
            call_command("link_models", *args, stdout=out)
            return out.getvalue()

        def url(slug):
            return Product.objects.get(slug=slug).model_url

        Product.objects.filter(slug="study-chair").update(model_url="/media/uploads/own.glb")
        mapping = {"sofa one.glb": "aria-3-seater-sofa", "chair.glb": "study-chair", "gone.glb": "writing-desk",
                   "lamp.glb": "no-such-product"}
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media), mock.patch.dict(link_models.MODELS, mapping, clear=True):
            self.assertIn("No files found", run())
            folder = Path(media) / "models"
            folder.mkdir()
            for name in ["sofa one.glb", "chair.glb", "lamp.glb", "oak-dining-table.glb"]:
                glb(folder / name)
            (folder / "notes.txt").write_text("x")
            first = run()
            self.assertIn("copyright: Test author", first)
            self.assertIn('"oak-dining-table.glb": "oak-dining-table",', first)  # suggested, not applied
            self.assertIn("Linked 1 models", first)
            self.assertEqual(url("aria-3-seater-sofa"), "/media/models/sofa%20one.glb")
            self.assertEqual(url("study-chair"), "/media/uploads/own.glb")
            self.assertEqual((url("writing-desk"), url("oak-dining-table")), ("", ""))
            self.assertIn("Linked 0 models", run())
            self.assertIn("Linked 1 models", run("--force"))
            self.assertEqual(url("study-chair"), "/media/models/chair.glb")

    def test_preview_note_is_editable(self):
        self.assertEqual(self.c.get("/api/site").json()["settings"]["preview_note"], "Simplified 3D preview")
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        self.assertEqual(admin.put("/api/admin/settings", {"preview_note": "Sketch"}, format="json").status_code, 200)
        self.assertEqual(self.c.get("/api/site").json()["settings"]["preview_note"], "Sketch")

    # reviews
    def delivered_order(self, status="delivered"):
        self.signup()
        chair = Product.objects.get(slug="study-chair")
        for colour in ("brown", "black"):  # one product, two order items
            self.c.post("/api/cart/items", {"product_id": chair.id, "color": colour}, format="json")
        number = self.c.post("/api/orders/checkout", {"address_id": self.address()["id"], "payment_method": "cod"},
                             format="json").json()["order"]["number"]
        Order.objects.filter(number=number).update(status=status)
        return number, chair

    def send_review(self, number, product, client=None):
        return (client or self.c).post(f"/api/orders/mine/{number}/review",
                                       {"product_id": product.id, "rating": 4, "quote": "Solid and comfortable chair."},
                                       format="json")

    def test_only_delivered_orders_can_be_reviewed(self):
        number, chair = self.delivered_order("shipped")
        self.assertEqual(self.send_review(number, chair).status_code, 400)
        Order.objects.filter(number=number).update(status="delivered")
        self.assertEqual(self.send_review(number, Product.objects.get(slug="writing-desk")).status_code, 400)
        outsider = APIClient()
        self.assertEqual(self.send_review(number, chair, outsider).status_code, 403)
        outsider.force_authenticate(User.objects.create_user(email="o@example.com", password="Other@123", email_verified=True))
        self.assertEqual(self.send_review(number, chair, outsider).status_code, 404)
        self.assertEqual(self.send_review(number, chair).status_code, 201)

    def test_one_review_per_product_per_order(self):
        number, chair = self.delivered_order()
        self.assertEqual(self.send_review(number, chair).status_code, 201)
        self.assertEqual(self.send_review(number, chair).status_code, 400)
        self.assertEqual(Testimonial.objects.filter(product=chair, purchase__number=number).count(), 1)

    def test_review_is_hidden_until_approved_and_then_verified(self):
        number, chair = self.delivered_order()
        self.send_review(number, chair)

        def public():
            return [t for t in self.c.get("/api/site").json()["testimonials"] if t["quote"] == "Solid and comfortable chair."]

        self.assertEqual(public(), [])
        review = Testimonial.objects.get(purchase__number=number)
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        r = admin.patch(f"/api/admin/testimonials/{review.id}/",
                        {"visible": True, "quote": "Changed by admin", "is_sample": True}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        [shown] = public()  # the customer's words were not changed
        self.assertEqual((shown["verified"], shown["is_sample"], shown["name"]), (True, False, "Asha"))
        self.assertEqual(shown["product"]["slug"], "study-chair")
        admin.patch(f"/api/admin/testimonials/{review.id}/", {"visible": False}, format="json")
        self.assertEqual(public(), [])

    # agent
    def test_agent_offline_answers_from_knowledge_base(self):
        r = self.c.post("/api/agent/chat", {"message": "What is your return policy?"}, format="json").json()
        self.assertEqual(r["mode"], "offline")
        self.assertIn("7 days", r["reply"])
        r = self.c.post("/api/agent/chat", {"message": "who won the cricket world cup"}, format="json").json()
        self.assertIn("I can help with products", r["reply"])
        self.assertEqual(len(r["chips"]), 4)

    @override_settings(XAI_API_KEY="test-key")
    def test_agent_tools_with_grok_and_confirm(self):
        user = self.signup()
        addr = self.address()
        other = User.objects.create_user(email="other@example.com", password="Other@123", email_verified=True)
        sofa = Product.objects.get(slug="aria-3-seater-sofa")
        replies = iter([
            {"tool_calls": [{"id": "1", "function": {"name": "my_orders", "arguments": "{}"}},
                            {"id": "2", "function": {"name": "propose_order", "arguments": json.dumps(
                                {"items": [{"product_id": sofa.id, "color": "green", "qty": 1}],
                                 "address_id": addr["id"], "payment_method": "cod"})}}]},
            {"content": "Here is your order summary. Press Confirm to place it."},
        ])
        with mock.patch.object(agent_views, "call_grok", side_effect=lambda m: next(replies)):
            r = self.c.post("/api/agent/chat", {"message": "order the green sofa"}, format="json").json()
        self.assertEqual(r["mode"], "grok")
        action = r["actions"][0]
        self.assertEqual(Order.objects.count(), 0)  # nothing ordered before confirmation
        outsider = APIClient()
        outsider.force_authenticate(other)
        self.assertEqual(outsider.post(f"/api/agent/actions/{action['id']}/confirm").status_code, 404)
        done = self.c.post(f"/api/agent/actions/{action['id']}/confirm").json()
        self.assertEqual(Order.objects.get().user, user)
        self.assertEqual(done["order"]["items"][0]["name"], sofa.name)

    @override_settings(XAI_API_KEY="test-key")
    def test_agent_api_failure_gives_offline_answer(self):
        import httpx
        with mock.patch.object(agent_views, "call_grok", side_effect=httpx.ConnectError("down")):
            r = self.c.post("/api/agent/chat", {"message": "What is your return policy?"}, format="json").json()
        self.assertEqual(r["mode"], "offline")
        self.assertIn("7 days", r["reply"])
        self.assertEqual(r["note"], "Offline mode: AI unavailable, showing store search results")
        self.assertNotIn("(offline answer)", r["reply"])

    def ask(self, text):
        return self.c.post("/api/agent/chat", {"message": text}, format="json").json()

    def test_offline_sofa_under_budget_searches_catalogue(self):
        r = self.ask("Suggest a sofa under ₹35,000")
        self.assertEqual(r["note"], "Offline mode (no AI key set)")
        self.assertIn("Aria 3-Seater Sofa", r["reply"])
        self.assertIn("/product/aria-3-seater-sofa", r["reply"])
        self.assertNotIn("elivery", r["reply"])
        self.assertNotIn("Haven Queen Bed", r["reply"])
        r = self.ask("a sofa below 10k")  # nothing that cheap: closest above the budget
        self.assertIn("closest options above your budget", r["reply"])
        self.assertIn("Aria 3-Seater Sofa", r["reply"])

    def test_offline_colour_category_and_range(self):
        r = self.ask("green chair")
        self.assertIn("Nook Lounge Armchair", r["reply"])
        self.assertNotIn("Study Chair", r["reply"])  # not available in green
        self.assertNotIn("Aria 3-Seater Sofa", r["reply"])
        r = self.ask("chairs between 10000 and 12500")
        self.assertIn("Nook Lounge Armchair", r["reply"])
        self.assertNotIn("Study Chair", r["reply"])

    def test_offline_skips_out_of_stock(self):
        Product.objects.filter(slug="aria-3-seater-sofa").update(stock=0)
        self.assertNotIn("Aria 3-Seater Sofa", self.ask("sofa")["reply"])

    def test_offline_policy_and_orders(self):
        r = self.ask("return policy")
        self.assertIn("7 days", r["reply"])
        self.assertNotIn("/product/", r["reply"])
        self.assertIn("log in", self.ask("where is my order")["reply"])
        self.signup()
        self.assertIn("no orders yet", self.ask("track my order")["reply"])

    def test_offline_add_above_suggestions_waits_for_confirmation(self):
        from apps.agent.models import PendingAction
        self.signup()
        self.ask("Suggest a sofa")
        r = self.ask("add above suggested product in cart")
        [action] = r["actions"]
        self.assertEqual(action["kind"], "add_to_cart")
        self.assertEqual(action["status"], "pending")
        self.assertEqual([i["name"] for i in action["payload"]["items"]], ["Aria 3-Seater Sofa"])
        self.assertIn("Confirm", r["reply"])
        self.assertEqual(PendingAction.objects.get().status, "pending")
        self.assertEqual(self.c.get("/api/cart/").json()["items"], [])  # nothing added until Confirm
        self.c.post(f"/api/agent/actions/{action['id']}/confirm")
        self.assertEqual(len(self.c.get("/api/cart/").json()["items"]), 1)

    def test_offline_add_the_second_one_and_by_name(self):
        shown = re.findall(r"^\d\. (.+?) –", self.ask("tables")["reply"], re.M)  # in the order they were shown
        self.assertEqual(len(shown), 3)
        r = self.ask("add the 2nd one")
        self.assertEqual([i["name"] for i in r["actions"][0]["payload"]["items"]], [shown[1]])
        r = self.ask("add all")
        self.assertEqual([i["name"] for i in r["actions"][0]["payload"]["items"]], shown)
        self.ask("green sofa")
        r = self.ask("add the sofa")
        self.assertEqual([i["name"] for i in r["actions"][0]["payload"]["items"]], ["Aria 3-Seater Sofa"])
        self.assertEqual(r["actions"][0]["payload"]["items"][0]["color"], "green")  # the colour that was shown

    def test_offline_add_asks_what_when_nothing_was_suggested_or_unclear(self):
        r = self.ask("add it to cart")
        self.assertEqual(r["actions"], [])
        self.assertIn("Which product", r["reply"])
        self.ask("tables")
        r = self.ask("add it")  # three suggestions: which one?
        self.assertEqual(r["actions"], [])
        self.assertIn("Which one", r["reply"])

    def test_offline_unclear_message_gets_help_not_policy_text(self):
        for text in ("hello there", "tell me something", "who won the cricket world cup"):
            r = self.ask(text)
            self.assertIn("I can help with products, offers, orders and delivery", r["reply"])
            self.assertNotIn("7 days", r["reply"])
            self.assertEqual(len(r["chips"]), 4)
        self.assertEqual(self.ask("how long is delivery")["chips"], [])  # a real policy question: no chips
        self.assertEqual(self.ask("what is the warranty")["chips"], [])

    @override_settings(XAI_API_KEY="test-key")
    def test_live_ai_search_is_remembered_for_add_to_cart(self):
        sofa = Product.objects.get(slug="aria-3-seater-sofa")
        replies = iter([{"tool_calls": [{"id": "1", "function": {"name": "search_products",
                                                                  "arguments": json.dumps({"query": "sofa", "color": "beige"})}}]},
                        {"content": "The Aria sofa suits you."}])
        with mock.patch.object(agent_views, "call_grok", side_effect=lambda m: next(replies)):
            self.ask("a sofa please")
        with mock.patch.object(agent_views, "call_grok", side_effect=__import__('httpx').ConnectError('down')):
            r = self.ask("add it")  # AI is down now: the offline answer still knows what was suggested
        self.assertEqual(r["mode"], "offline")
        item = r["actions"][0]["payload"]["items"][0]
        self.assertEqual((item["product_id"], item["color"]), (sofa.id, "beige"))

    def llm_response(self, status, content="Hello from the model"):
        import httpx
        return httpx.Response(status, json={"choices": [{"message": {"content": content}}]},
                              request=httpx.Request("POST", "https://llm.example/v1/chat/completions"))

    @override_settings(XAI_API_KEY="test-key", XAI_BASE_URL="https://llm.example/v1", XAI_MODEL="main", LLM_FALLBACK_MODEL="")
    def test_llm_retries_once_on_503_then_succeeds(self):
        with mock.patch.object(agent_views.httpx, "post", side_effect=[self.llm_response(503), self.llm_response(200)]) as post, \
                mock.patch.object(agent_views.time, "sleep") as sleep:
            r = self.c.post("/api/agent/chat", {"message": "hi"}, format="json").json()
        self.assertEqual((r["mode"], r["reply"]), ("grok", "Hello from the model"))
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(2)
        self.assertEqual(post.call_args.kwargs["timeout"], 25)

    @override_settings(XAI_API_KEY="test-key", XAI_BASE_URL="https://llm.example/v1", XAI_MODEL="main", LLM_FALLBACK_MODEL="backup")
    def test_llm_fallback_model_used_after_main_fails(self):
        with mock.patch.object(agent_views.httpx, "post",
                               side_effect=[self.llm_response(500), self.llm_response(502), self.llm_response(200, "From backup")]) as post, \
                mock.patch.object(agent_views.time, "sleep"):
            r = self.c.post("/api/agent/chat", {"message": "hi"}, format="json").json()
        self.assertEqual(r["reply"], "From backup")
        self.assertEqual([c.kwargs["json"]["model"] for c in post.call_args_list], ["main", "main", "backup"])

    @override_settings(XAI_API_KEY="test-key", XAI_BASE_URL="https://llm.example/v1", XAI_MODEL="main", LLM_FALLBACK_MODEL="backup")
    def test_llm_all_failures_give_offline_answer(self):
        import httpx
        with mock.patch.object(agent_views.httpx, "post", side_effect=httpx.ReadTimeout("slow")) as post, \
                mock.patch.object(agent_views.time, "sleep"), self.assertLogs("nestique", level="WARNING") as logs:
            r = self.c.post("/api/agent/chat", {"message": "What is your return policy?"}, format="json").json()
        self.assertEqual(post.call_count, 3)  # main, retry, fallback
        self.assertEqual(r["mode"], "offline")
        self.assertIn("7 days", r["reply"])
        self.assertEqual(r["note"], "Offline mode: AI unavailable, showing store search results")
        self.assertIn("LLM call failed", logs.output[0])
        self.assertIn("llm.example", logs.output[0])

    @override_settings(XAI_API_KEY="test-key", XAI_BASE_URL="https://llm.example/v1", XAI_MODEL="main", LLM_FALLBACK_MODEL="")
    def test_llm_does_not_retry_a_401(self):
        with mock.patch.object(agent_views.httpx, "post", return_value=self.llm_response(401)) as post, \
                mock.patch.object(agent_views.time, "sleep") as sleep:
            r = self.c.post("/api/agent/chat", {"message": "hi"}, format="json").json()
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(r["mode"], "offline")

    # room photo
    @staticmethod
    def picture(width=2000, height=1000):
        from io import BytesIO
        from PIL import Image
        out = BytesIO()
        Image.new("RGB", (width, height), (90, 120, 80)).save(out, "PNG")
        return out.getvalue()

    @staticmethod
    def sent_size(call):
        """Width and height of the image that was sent to the vision model in this httpx.post call."""
        import base64
        from io import BytesIO
        from PIL import Image
        url = call.kwargs["json"]["messages"][0]["content"][1]["image_url"]["url"]
        assert url.startswith("data:image/jpeg;base64,")
        return Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1]))).size
    VISION = dict(VISION_BASE_URL="http://localhost:11434/v1", VISION_MODEL="llava", VISION_API_KEY="",
                  VISION_FALLBACK_BASE_URL="https://vision.example/v1", VISION_FALLBACK_MODEL="backup", VISION_FALLBACK_API_KEY="k")

    def photo(self, data=None, name="room.png"):
        return self.c.post("/api/agent/photo", {"image": SimpleUploadedFile(name, data or self.picture())}, format="multipart")

    def vision_answer(self, text):
        import httpx
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]},
                              request=httpx.Request("POST", "http://x/chat/completions"))

    def test_vision_json_is_found_inside_text_and_fences(self):
        fence = "`" * 3
        text = f'Sure! {fence}json\n{{"style": "calm", "x": {{"a": 1}}}}\n{fence} hope it helps'
        self.assertEqual(vision.extract_json(text), {"style": "calm", "x": {"a": 1}})
        with self.assertRaises(ValueError):
            vision.extract_json("no json here")

    def test_photo_upload_checks_the_file(self):
        self.assertEqual(self.photo(b"not an image").status_code, 400)
        self.assertEqual(self.c.post("/api/agent/photo", {}, format="multipart").status_code, 400)

    @override_settings(VISION_BASE_URL="", VISION_MODEL="", VISION_FALLBACK_BASE_URL="", VISION_FALLBACK_MODEL="")
    def test_photo_without_vision_setup_says_so(self):
        r = self.photo().json()
        self.assertEqual(r["mode"], "error")
        self.assertIn("not set up", r["reply"])

    def test_photo_uses_fallback_and_suggests_real_products(self):
        import httpx
        answer = ('Here you go: {"room": "living room", "style": "warm", "summary": "A cosy room.", '
                  '"colors": ["green", "neon"], "wants": ["sofas", "lamps", "spaceships"]} Enjoy!')
        with override_settings(**self.VISION), mock.patch.object(
                vision.httpx, "post", side_effect=[httpx.ReadTimeout("slow"), self.vision_answer(answer)]) as post:
            r = self.photo().json()
        self.assertEqual([c.args[0] for c in post.call_args_list],
                         ["http://localhost:11434/v1/chat/completions", "https://vision.example/v1/chat/completions"])
        self.assertEqual(post.call_args_list[0].kwargs["timeout"], 90)  # local model: slow
        self.assertNotEqual(post.call_args_list[1].kwargs["timeout"], 90)
        self.assertEqual(post.call_args_list[1].kwargs["headers"], {"Authorization": "Bearer k"})
        self.assertEqual(r["mode"], "photo")
        self.assertIn("A cosy room.", r["reply"])
        self.assertIn("Colours I noticed: green", r["reply"])  # "neon" is not a shop colour
        self.assertIn("/product/aria-3-seater-sofa", r["reply"])  # real product, in green
        self.assertIn("/product/arc-floor-lamp", r["reply"])

    def test_photo_is_resized_by_provider_kind(self):
        ok = '{"summary": "Fine."}'
        with override_settings(**self.VISION), mock.patch.object(vision.httpx, "post", return_value=self.vision_answer(ok)) as post:
            self.photo()  # local model first: it answers, so the cloud one is not called
        self.assertEqual(self.sent_size(post.call_args), (768, 384))
        with override_settings(VISION_BASE_URL="https://vision.example/v1", VISION_MODEL="big", VISION_FALLBACK_BASE_URL="",
                               VISION_FALLBACK_MODEL=""), \
                mock.patch.object(vision.httpx, "post", return_value=self.vision_answer(ok)) as post:
            self.photo(self.picture(3000, 1500))
        self.assertEqual(self.sent_size(post.call_args), (1280, 640))
        with override_settings(VISION_BASE_URL="http://127.0.0.1:11434/v1", VISION_MODEL="llava", VISION_FALLBACK_BASE_URL="",
                               VISION_FALLBACK_MODEL=""), \
                mock.patch.object(vision.httpx, "post", return_value=self.vision_answer(ok)) as post:
            self.photo(self.picture(400, 300))  # small photos are never made bigger
        self.assertEqual(self.sent_size(post.call_args), (400, 300))

    def test_photo_retries_once_smaller_on_context_size_error(self):
        import httpx
        too_big = httpx.Response(400, json={"error": {"message": "image exceeds the context size of the model"}},
                                 request=httpx.Request("POST", "http://x/chat/completions"))
        with override_settings(**self.VISION), mock.patch.object(
                vision.httpx, "post", side_effect=[too_big, self.vision_answer('{"summary": "Fine."}')]) as post, \
                self.assertLogs("nestique", level="WARNING") as logs:
            r = self.photo().json()
        self.assertEqual([self.sent_size(c) for c in post.call_args_list], [(768, 384), (512, 256)])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(r["mode"], "photo")
        self.assertIn("status=400", logs.output[0])
        self.assertIn("context size", logs.output[0])
        self.assertNotIn("base64", logs.output[0])

    def test_photo_context_size_retry_happens_only_once(self):
        import httpx
        too_big = httpx.Response(400, json={"error": {"message": "context size exceeded"}},
                                 request=httpx.Request("POST", "http://x/chat/completions"))
        with override_settings(**{**self.VISION, "VISION_FALLBACK_BASE_URL": "", "VISION_FALLBACK_MODEL": ""}), \
                mock.patch.object(vision.httpx, "post", return_value=too_big) as post:
            r = self.photo().json()
        self.assertEqual(post.call_count, 2)  # the normal size, then 512 px, then give up
        self.assertEqual(r["mode"], "error")

    def test_photo_that_cannot_be_decoded_is_refused(self):
        with override_settings(**self.VISION):
            r = self.photo(bytes([0xff, 0xd8, 0xff]) + b"broken")
        self.assertEqual(r.status_code, 400)

    def test_photo_when_every_model_fails(self):
        import httpx
        with override_settings(**self.VISION), mock.patch.object(vision.httpx, "post", side_effect=httpx.ConnectError("down")):
            r = self.photo().json()
        self.assertEqual(r["mode"], "error")
        self.assertIn("couldn't analyse", r["reply"])


    # deployment safety
    def settings_run(self, **env):
        """Import config.settings in a fresh process with exactly these variables, and return (exit code, output)."""
        import os
        import subprocess
        import sys
        base = {k: v for k, v in os.environ.items() if k.startswith(("SYSTEMROOT", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE"))}
        base.update(DJANGO_SETTINGS_MODULE="config.settings", PYTHONIOENCODING="utf-8", SKIP_DOTENV="1", **env)
        code = ("import config.settings as s; "
                "print('LLM', 'set' if s.XAI_API_KEY else 'empty', repr(s.LLM_FALLBACK_MODEL), repr(s.VISION_BASE_URL), repr(s.VISION_FALLBACK_BASE_URL)); "
                "print('RZP', 'set' if s.RAZORPAY_KEY_ID else 'empty', s.RAZORPAY_MODE); print('STORE', s.STORAGES['default']['BACKEND']); "
                "print('SEC', s.SECURE_SSL_REDIRECT, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_HSTS_SECONDS, s.X_FRAME_OPTIONS, "
                "s.CACHES['default']['BACKEND'].rsplit('.', 1)[-1], s.EMAIL_BACKEND.rsplit('.', 2)[-2])")  # never prints a secret
        res = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parent.parent, env=base,
                             capture_output=True, text=True, timeout=60)
        return res.returncode, res.stdout + res.stderr

    GOOD = dict(DEBUG="false", DJANGO_SECRET_KEY="k" * 50, DATABASE_URL="sqlite:///x.db", ALLOWED_HOSTS="a.vercel.app,b.onrender.com",
                CSRF_TRUSTED_ORIGINS="https://a.vercel.app,https://b.onrender.com")

    def test_production_refuses_unsafe_start(self):
        for bad in (dict(DJANGO_SECRET_KEY=""), dict(DJANGO_SECRET_KEY="change-me-to-a-long-random-string"),
                    dict(DJANGO_SECRET_KEY="short"), dict(ALLOWED_HOSTS=""), dict(CSRF_TRUSTED_ORIGINS=""), dict(DATABASE_URL="")):
            code, out = self.settings_run(**{**self.GOOD, **bad})
            self.assertNotEqual(code, 0, bad)
            self.assertIn("ImproperlyConfigured", out)
        self.assertEqual(self.settings_run(**self.GOOD)[0], 0)

    def test_production_turns_the_protections_on(self):
        code, out = self.settings_run(**self.GOOD)
        self.assertIn("SEC True True True 3600 DENY DatabaseCache dummy", out)  # no email host: nothing is printed to the log
        self.assertIn("EMAIL_HOST is empty", out)  # the clear warning
        code, out = self.settings_run(**{**self.GOOD, "HSTS_SECONDS": "86400"})
        self.assertIn("86400", out)

    def test_localhost_ai_providers_are_switched_off_online(self):
        local = dict(XAI_API_KEY="k", XAI_BASE_URL="http://localhost:11434/v1", LLM_FALLBACK_MODEL="m",
                     LLM_FALLBACK_BASE_URL="http://127.0.0.1:9/v1", VISION_BASE_URL="http://localhost:11434/v1",
                     VISION_MODEL="llava", VISION_FALLBACK_BASE_URL="http://127.0.0.1:11434/v1", VISION_FALLBACK_MODEL="x")
        code, out = self.settings_run(**{**self.GOOD, **local})
        self.assertIn("LLM empty '' '' ''", out)
        for name in ("XAI_BASE_URL", "LLM_FALLBACK_BASE_URL", "VISION_BASE_URL", "VISION_FALLBACK_BASE_URL"):
            self.assertIn(f"{name} points at localhost", out)
        code, out = self.settings_run(**{**self.GOOD, **local, "DEBUG": "true"})  # on your own computer they stay
        self.assertIn("LLM set 'm'", out)

    def test_razorpay_live_keys_need_permission(self):
        code, out = self.settings_run(**{**self.GOOD, "RAZORPAY_KEY_ID": "rzp_live_abc123", "RAZORPAY_KEY_SECRET": "s"})
        self.assertIn("RZP empty off", out)
        self.assertNotIn("rzp_live_abc123", out)  # the key is never printed
        code, out = self.settings_run(**{**self.GOOD, "RAZORPAY_KEY_ID": "rzp_live_abc123", "RAZORPAY_KEY_SECRET": "s",
                                         "RAZORPAY_ALLOW_LIVE": "true"})
        self.assertIn("RZP set LIVE", out)
        code, out = self.settings_run(**{**self.GOOD, "RAZORPAY_KEY_ID": "rzp_test_abc123", "RAZORPAY_KEY_SECRET": "s"})
        self.assertIn("RZP set test", out)

    def test_bucket_settings_switch_media_to_s3(self):
        s3 = dict(USE_S3="true", AWS_ACCESS_KEY_ID="a", AWS_SECRET_ACCESS_KEY="b", AWS_STORAGE_BUCKET_NAME="c",
                  AWS_S3_ENDPOINT_URL="https://x.r2.cloudflarestorage.com", AWS_S3_CUSTOM_DOMAIN="media.example.com")
        self.assertIn("STORE storages.backends.s3.S3Storage", self.settings_run(**{**self.GOOD, **s3})[1])
        incomplete = {k: v for k, v in s3.items() if k != "AWS_S3_CUSTOM_DOMAIN"}
        code, out = self.settings_run(**{**self.GOOD, **incomplete})
        self.assertNotEqual(code, 0)
        self.assertIn("AWS_S3_CUSTOM_DOMAIN", out)

    def test_health_check_needs_the_database(self):
        r = self.c.get("/healthz")
        self.assertEqual((r.status_code, r.json()), (200, {"status": "ok"}))
        with mock.patch("config.urls.connection.cursor", side_effect=RuntimeError("secret detail")):
            r = self.c.get("/healthz")
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("secret", r.content.decode())

    def test_content_security_policy_allows_only_the_named_services(self):
        from config import middleware
        with override_settings(MEDIA_CDN_ORIGIN="https://media.example.com", CONTENT_SECURITY_POLICY_ENABLED=True):
            policy = middleware.policy()
            response = middleware.ContentSecurityPolicyMiddleware(lambda request: HttpResponse("x"))(RequestFactory().get("/"))
        for allowed in ("accounts.google.com/gsi/client", "checkout.razorpay.com", "https://media.example.com"):
            self.assertIn(allowed, policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("unsafe-eval", policy)
        self.assertEqual(response["Content-Security-Policy"], policy)

    def test_media_addresses_go_to_the_bucket_when_it_is_in_use(self):
        from config.urls import media_to_bucket
        with override_settings(MEDIA_CDN_ORIGIN="https://media.example.com"):
            r = media_to_bucket(RequestFactory().get("/media/site/hero image.jpg"), "site/hero image.jpg")
            self.assertEqual((r.status_code, r["Location"]), (302, "https://media.example.com/site/hero%20image.jpg"))
            self.assertEqual(media_to_bucket(RequestFactory().get("/"), "../../etc/passwd").status_code, 404)

    def test_api_answers_carry_full_bucket_links_only_when_the_bucket_is_in_use(self):
        from config.middleware import MediaUrlMiddleware
        make = lambda: JsonResponse({"image": "/media/site/hero.jpg", "x": "/other"})
        request = RequestFactory().get("/api/home")
        with override_settings(MEDIA_CDN_ORIGIN="https://pub-x.r2.dev"):
            body = json.loads(MediaUrlMiddleware(lambda r: make())(request).content)
        self.assertEqual(body, {"image": "https://pub-x.r2.dev/site/hero.jpg", "x": "/other"})
        with override_settings(MEDIA_CDN_ORIGIN=""):
            self.assertEqual(json.loads(MediaUrlMiddleware(lambda r: make())(request).content)["image"], "/media/site/hero.jpg")
        # CommonMiddleware sets Content-Length before the rewrite: it must match the longer body or the JSON is cut short
        def with_length():
            r = make()
            r["Content-Length"] = str(len(r.content))
            return r
        with override_settings(MEDIA_CDN_ORIGIN="https://pub-x.r2.dev"):
            r = MediaUrlMiddleware(lambda _: with_length())(request)
        self.assertEqual(r["Content-Length"], str(len(r.content)))
        # and through the real middleware stack
        with override_settings(MEDIA_CDN_ORIGIN="https://pub-x.r2.dev"):
            real = self.client.get("/api/site", HTTP_HOST="testserver")
        self.assertEqual(int(real.get("Content-Length", len(real.content))), len(real.content))
        json.loads(real.content)

    def test_brevo_backend_posts_to_the_api_and_never_logs_the_key(self):
        import urllib.error
        from django.core.mail import EmailMultiAlternatives, send_mail
        from config.brevo_email import BrevoEmailBackend, BrevoError
        key = "xkeysib-SECRET123"
        with override_settings(BREVO_API_KEY=key, EMAIL_BACKEND="config.brevo_email.BrevoEmailBackend",
                               DEFAULT_FROM_EMAIL="NESTIQUE <no-reply@example.com>"):
            with mock.patch("urllib.request.urlopen") as urlopen:
                self.assertEqual(send_mail("Code", "Your code is 123456", None, ["a@example.com"]), 1)
                msg = EmailMultiAlternatives("Hi", "plain", "Shop <s@example.com>", ["b@example.com"])
                msg.attach_alternative("<b>html</b>", "text/html")
                self.assertEqual(msg.send(), 1)
            first, second = (c.args[0] for c in urlopen.call_args_list)
            self.assertEqual((first.full_url, first.get_method()), ("https://api.brevo.com/v3/smtp/email", "POST"))
            self.assertEqual(first.get_header("Api-key"), key)
            body = json.loads(first.data)
            self.assertEqual((body["sender"], body["to"], body["subject"], body["textContent"]),
                             ({"email": "no-reply@example.com", "name": "NESTIQUE"}, [{"email": "a@example.com"}],
                              "Code", "Your code is 123456"))
            body = json.loads(second.data)
            self.assertEqual((body["htmlContent"], body["textContent"]), ("<b>html</b>", "plain"))
            error = urllib.error.HTTPError("u", 401, "x", {}, StringIO('{"message": "Key not found"}'))
            with mock.patch("urllib.request.urlopen", side_effect=error), self.assertLogs("nestique", "ERROR") as logs:
                with self.assertRaises(BrevoError):
                    send_mail("Code", "x", None, ["a@example.com"])
                self.assertEqual(send_mail("Code", "x", None, ["a@example.com"], fail_silently=True), 0)
            self.assertIn("HTTP 401", logs.output[0])
            self.assertNotIn("SECRET123", "".join(logs.output))
        with override_settings(BREVO_API_KEY=""):
            self.assertEqual(BrevoEmailBackend(fail_silently=True).send_messages([mail.EmailMessage("s", "b", "f@x.com", ["a@x.com"])]), 0)

    def test_import_content_resets_sequences_one_statement_at_a_time_without_colour_codes(self):
        from django.db import connection
        from apps.catalog.models import Category
        from apps.cms.management.commands import import_content_replace as icr
        models = [Category, Product]
        cursor = mock.MagicMock()
        fake_ops = mock.MagicMock()
        fake_ops.sequence_reset_sql.return_value = ["SELECT 1;", "SELECT 2;"]
        with mock.patch.object(icr, "connection") as conn:
            conn.ops = fake_ops
            conn.cursor.return_value.__enter__.return_value = cursor
            icr.reset_sequences(models)
        style = fake_ops.sequence_reset_sql.call_args.args[0]
        self.assertEqual(style.SQL_KEYWORD("SELECT"), "SELECT")  # no_style: plain text, no escape codes
        self.assertEqual([c.args for c in cursor.execute.call_args_list], [("SELECT 1;",), ("SELECT 2;",)])
        # the real statements for this database are plain text and run one by one
        statements = connection.ops.sequence_reset_sql(icr.no_style(), models)
        self.assertTrue(all("\x1b" not in s for s in statements))
        with connection.cursor() as real:
            icr_cursor_calls = 0
            for s in statements:
                real.execute(s)
                icr_cursor_calls += 1
        self.assertEqual(icr_cursor_calls, len(statements))

    def test_login_flow_answers_are_valid_json_with_the_bucket_in_use(self):
        from apps.catalog.models import ProductImage
        product = Product.objects.first()
        ProductImage.objects.create(product=product, url="/media/products/x.jpg", alt="x")
        with override_settings(MEDIA_CDN_ORIGIN="https://pub-x.r2.dev"):
            self.c.post("/api/cart/items", {"product_id": product.id, "color": product.colors[0], "qty": 1}, format="json")
            self.c.post("/api/auth/register", {"name": "Asha", "email": "o@example.com", "password": "Strong@123"}, format="json")
            answers = [self.c.post("/api/auth/verify-otp", {"code": code_from_mail()}, format="json"),
                       self.c.get("/api/cart/"), self.c.get("/api/auth/me"), self.c.get("/api/products")]
        for r in answers:
            self.assertEqual(r.status_code, 200)
            json.loads(r.content)  # never cut short or empty
            self.assertEqual(int(r.get("Content-Length", len(r.content))), len(r.content))
        self.assertIn(b"https://pub-x.r2.dev/products/x.jpg", answers[1].content)

    def test_vercel_rewrites_keep_the_trailing_slash_of_api_paths(self):
        # /api/cart/, /api/newsletter/, /api/auth/google/ need their slash; "/api/:path*" dropped it and Vercel answered
        # with the web page (HTML, status 200) instead of the API
        config = json.loads((Path(__file__).resolve().parents[2] / "frontend" / "vercel.json").read_text(encoding="utf-8"))
        rewrites = {r["source"]: r["destination"] for r in config["rewrites"]}
        self.assertEqual(rewrites["/api/(.*)"], "https://nestique-fjcx.onrender.com/api/$1")
        self.assertEqual(rewrites["/media/(.*)"], "https://nestique-fjcx.onrender.com/media/$1")
        self.assertNotIn("/api/:path*", rewrites)

    def test_media_helpers_work_with_local_storage(self):
        from apps.common import media_exists, media_save
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.assertFalse(media_exists("site/a.jpg"))
            self.assertEqual(media_save("site/a.jpg", b"1"), "site/a.jpg")
            self.assertEqual(media_save("site/a.jpg", b"22"), "site/a.jpg")  # replaced, not renamed
            self.assertTrue(media_exists("site/a.jpg"))
            self.assertEqual((Path(media) / "site" / "a.jpg").read_bytes(), b"22")

    def test_upload_media_to_s3_is_repeatable_and_has_dry_run(self):
        from botocore.exceptions import ClientError
        sizes = {}

        class Client:
            def head_object(self, Bucket, Key):
                if Key not in sizes:
                    raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
                return {"ContentLength": sizes[Key]}

            def upload_file(self, path, Bucket, Key, ExtraArgs):
                sizes[Key] = Path(path).stat().st_size
                self.last = ExtraArgs

        client = Client()
        storage = mock.Mock(bucket_name="bucket")
        storage.connection.meta.client = client
        run = lambda *a: call_command("upload_media_to_s3", *a, stdout=(out := StringIO()))  # noqa: E731
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media, USE_S3=True), \
                mock.patch("apps.cms.management.commands.upload_media_to_s3.default_storage", storage):
            (Path(media) / "site").mkdir()
            (Path(media) / "site" / "hero.jpg").write_bytes(b"abc")
            (Path(media) / "x.glb").write_bytes(b"12345")
            run("--dry-run")
            self.assertEqual(sizes, {})  # nothing copied
            run()
            self.assertEqual(sizes, {"site/hero.jpg": 3, "x.glb": 5})  # same paths as the local folder
            self.assertEqual(client.last["ContentType"], "model/gltf-binary")  # the last file sent is x.glb
            (Path(media) / "site" / "hero.jpg").write_bytes(b"abcd")  # one file changed
            run()
            self.assertEqual(sizes["site/hero.jpg"], 4)
        with override_settings(USE_S3=False), self.assertRaises(CommandError):
            call_command("upload_media_to_s3", stdout=StringIO())

    def test_create_admin_from_env_refuses_weak_passwords_and_hides_them(self):
        import os
        out = StringIO()

        def run(email, password):
            with mock.patch.dict(os.environ, {"ADMIN_EMAIL": email, "ADMIN_PASSWORD": password}):
                call_command("create_admin_from_env", stdout=out)

        for weak in ("ChangeMe@123", "Password@12345", "Sh0rt!", "nestique-Admin#2026", "alllowercaseletters"):
            with self.assertRaises(CommandError):
                run("owner@example.com", weak)
        self.assertFalse(User.objects.filter(email="owner@example.com").exists())
        run("owner@example.com", "Tr1cky-Orchard-Lantern#47")
        user = User.objects.get(email="owner@example.com")
        self.assertTrue(user.is_superuser and user.is_staff and user.email_verified)
        self.assertTrue(user.check_password("Tr1cky-Orchard-Lantern#47"))
        run("OWNER@example.com", "Another-Quiet-Harbour#92")  # the same person: updated, not duplicated
        self.assertEqual(User.objects.filter(email__iexact="owner@example.com").count(), 1)
        self.assertTrue(User.objects.get(email="owner@example.com").check_password("Another-Quiet-Harbour#92"))
        self.assertNotIn("Harbour", out.getvalue())  # the password is never printed
        before = User.objects.count()
        with mock.patch.dict(os.environ, {"ADMIN_EMAIL": "", "ADMIN_PASSWORD": ""}):
            call_command("create_admin_from_env", stdout=out)  # both must be set
        self.assertEqual(User.objects.count(), before)

    def test_seed_never_creates_the_admin_online(self):
        import os
        with mock.patch.dict(os.environ, {"ADMIN_EMAIL": "boss@example.com", "ADMIN_PASSWORD": "ChangeMe@123"}):
            with override_settings(PRODUCTION=True):
                call_command("seed", stdout=StringIO())
            self.assertFalse(User.objects.filter(email="boss@example.com").exists())

    def test_demo_banner_is_a_site_setting_you_can_edit(self):
        self.assertEqual(self.c.get("/api/site").json()["settings"]["demo_banner"],
                         "Demo store: products, prices and reviews are samples. No real orders are fulfilled.")
        admin = APIClient()
        admin.force_authenticate(User.objects.get(is_staff=True))
        self.assertEqual(admin.put("/api/admin/settings", {"demo_banner": ""}, format="json").status_code, 200)
        self.assertEqual(self.c.get("/api/site").json()["settings"]["demo_banner"], "")
        self.assertTrue(Testimonial.objects.filter(is_sample=True).exists())  # the "Sample review" tag stays

    def test_webhook_without_a_valid_signature_is_rejected(self):
        for headers in ({}, {"HTTP_X_RAZORPAY_SIGNATURE": ""}, {"HTTP_X_RAZORPAY_SIGNATURE": "forged"}):
            for url in ("/api/payments/webhook", "/api/payments/webhook/"):
                r = self.c.post(url, b'{"event": "payment.captured"}', content_type="application/json", **headers)
                self.assertEqual(r.status_code, 400, (url, headers))
        with override_settings(RAZORPAY_WEBHOOK_SECRET=""):  # no secret set: nothing is accepted
            self.assertEqual(self.c.post("/api/payments/webhook", b"{}", content_type="application/json").status_code, 400)

    @override_settings(XAI_API_KEY="main-key", XAI_BASE_URL="https://one.example/v1", XAI_MODEL="main",
                       LLM_FALLBACK_MODEL="backup", LLM_FALLBACK_BASE_URL="https://two.example/v1", LLM_FALLBACK_API_KEY="second-key")
    def test_llm_fallback_can_be_another_provider(self):
        with mock.patch.object(agent_views.httpx, "post", side_effect=[self.llm_response(500), self.llm_response(500),
                                                                      self.llm_response(200, "From provider two")]) as post, \
                mock.patch.object(agent_views.time, "sleep"):
            r = self.c.post("/api/agent/chat", {"message": "hi"}, format="json").json()
        self.assertEqual(r["reply"], "From provider two")
        self.assertEqual([c.args[0] for c in post.call_args_list],
                         ["https://one.example/v1/chat/completions"] * 2 + ["https://two.example/v1/chat/completions"])
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer second-key")


@override_settings(GOOGLE_CLIENT_ID="test.apps.googleusercontent.com")
class GoogleLoginTests(TestCase):
    """Google's token check is replaced by a fake, so no network or real account is needed."""

    def setUp(self):
        cache.clear()
        self.c = APIClient()

    def google(self, error=None, **claims):
        data = {"iss": "https://accounts.google.com", "aud": "test.apps.googleusercontent.com", "sub": "g-1",
                "email": "ravi@gmail.com", "email_verified": True, "name": "Ravi Kumar", **claims}
        fake = {"side_effect": error} if error else {"return_value": data}
        with mock.patch.object(google_auth.id_token, "verify_oauth2_token", **fake) as check:
            # name and email sent by the browser must be ignored
            r = self.c.post("/api/auth/google/", {"credential": "token", "email": "evil@example.com", "name": "Evil"},
                            format="json")
        self.assertEqual(check.call_args.args[2], "test.apps.googleusercontent.com")
        return r

    def signed_in(self):
        return self.c.get("/api/auth/me").json()["user"]

    def enter_code(self):
        return self.c.post("/api/auth/verify-otp", {"code": code_from_mail()}, format="json")

    def no_code_setting(self):
        s = SiteSettings.load()
        s.otp_for_google = False
        s.save()

    def test_new_user_gets_a_code_and_no_session_until_it_is_entered(self):
        r = self.google()
        self.assertEqual(r.json(), {"otp_required": True, "email": "ravi@gmail.com"})
        user = User.objects.get()
        self.assertEqual((user.email, user.name, user.google_sub), ("ravi@gmail.com", "Ravi Kumar", "g-1"))
        self.assertTrue(user.email_verified)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(mail.outbox[-1].to, ["ravi@gmail.com"])
        self.assertIsNone(self.signed_in())
        self.assertEqual(self.c.post("/api/auth/verify-otp", {"code": "x"}, format="json").status_code, 400)
        self.assertIsNone(self.signed_in())
        self.assertEqual(self.enter_code().status_code, 200)
        self.assertEqual(self.signed_in()["email"], "ravi@gmail.com")

    def test_existing_email_is_linked_to_the_same_user(self):
        old = User.objects.create_user(email="ravi@gmail.com", password="Strong@123", name="R", email_verified=True)
        self.assertEqual(self.google(email="Ravi@Gmail.com").status_code, 200)
        old.refresh_from_db()
        self.assertEqual((User.objects.count(), old.google_sub, old.name), (1, "g-1", "R"))
        self.assertTrue(old.check_password("Strong@123"))
        self.assertEqual(self.google(sub="g-2").status_code, 400)  # a second Google account cannot take it over

    def test_password_set_on_an_unverified_account_is_discarded(self):
        User.objects.create_user(email="ravi@gmail.com", password="Planted@123")
        self.google()
        self.assertFalse(User.objects.get().has_usable_password())

    def test_bad_tokens_are_rejected(self):
        for kwargs in [{"error": ValueError("Token has wrong audience")}, {"error": ValueError("Token expired")},
                       {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"email_verified": False}]:
            r = self.google(**kwargs)
            self.assertEqual(r.status_code, 400, kwargs)
            self.assertIn("could not be verified", str(r.json()))
        self.assertEqual((User.objects.count(), len(mail.outbox)), (0, 0))

    def test_admin_always_needs_the_code(self):
        User.objects.create_superuser(email="ravi@gmail.com", password="Admin@1234")
        self.no_code_setting()
        self.assertTrue(self.google().json()["otp_required"])
        self.assertIsNone(self.signed_in())
        self.assertEqual(self.enter_code().status_code, 200)
        self.assertTrue(self.signed_in()["is_admin"])

    def test_code_can_be_switched_off_for_customers(self):
        self.no_code_setting()
        self.assertEqual(self.google().json()["user"]["email"], "ravi@gmail.com")
        self.assertEqual((self.signed_in()["email"], len(mail.outbox)), ("ravi@gmail.com", 0))
        self.c.post("/api/auth/logout")
        # Google does not run this mailbox, so the code is still sent
        self.assertTrue(self.google(sub="g-9", email="ravi@example.com").json()["otp_required"])
        self.assertIsNone(self.signed_in())

    def test_google_only_user_can_set_a_password(self):
        self.google()
        self.c.post("/api/auth/password-reset", {"email": "ravi@gmail.com"}, format="json")
        uid, token = re.search(r"reset-password/([^/]+)/(\S+)", mail.outbox[-1].body).groups()
        r = self.c.post("/api/auth/password-reset/confirm", {"uid": uid, "token": token, "password": "Newer@456"}, format="json")
        self.assertEqual(r.status_code, 200)
        r = self.c.post("/api/auth/login", {"email": "ravi@gmail.com", "password": "Newer@456"}, format="json")
        self.assertTrue(r.json()["otp_required"])

    def test_form_posts_and_missing_setup_are_refused(self):
        self.assertEqual(self.c.post("/api/auth/google/", {"credential": "token"}).status_code, 400)
        self.assertEqual(self.c.get("/api/site").json()["google_client_id"], "test.apps.googleusercontent.com")
        with override_settings(GOOGLE_CLIENT_ID=""):
            r = self.c.post("/api/auth/google/", {"credential": "token"}, format="json")
            self.assertIn("not set up", str(r.json()))
