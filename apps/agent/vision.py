"""Room photo analysis for the Nest assistant.

The photo is sent to a vision model (VISION_* settings, then the optional VISION_FALLBACK_* ones) which only
describes the room. The products shown come from the live catalogue, never from the model.
The photo is not stored.
"""
import base64
import io
import json
from urllib.parse import urlparse

import httpx
from django.conf import settings
from PIL import Image, ImageOps

from apps.catalog.models import Category, Product
from apps.common import log

from .offline import CATEGORY_WORDS, describe, find_products
from .tools import pick_color, remember

MAX_BYTES = 6 * 1024 * 1024
LOCAL_HOSTS = ("localhost", "127.0.0.1")
LOCAL_TIMEOUT, REMOTE_TIMEOUT = 90, 30  # local vision models are slow
LOCAL_SIZE, CLOUD_SIZE, SMALL_SIZE = 768, 1280, 512  # longest side in px
KINDS = (b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"RIFF", "image/webp")


def image_type(data):
    """The real type of the file from its first bytes (the file name and browser type are not trusted)."""
    for magic, kind in KINDS:
        if data.startswith(magic) and (kind != "image/webp" or data[8:12] == b"WEBP"):
            return kind
    return None


def extract_json(text):
    """First JSON object in the text; models often add words or ```json fences around it."""
    decoder = json.JSONDecoder()
    for start, ch in enumerate(text or ""):
        if ch == "{":
            try:
                value, _ = decoder.raw_decode(text[start:])
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    raise ValueError("No JSON object in the answer.")


def clean(data, known_colors):
    """Keep only what the shop can use: known colours, shop categories, short text."""
    if not isinstance(data, dict):
        raise ValueError("Not an object.")
    as_list = lambda v: v if isinstance(v, list) else [v] if isinstance(v, str) else []  # noqa: E731
    colors = [c.strip().lower() for c in as_list(data.get("colors")) if isinstance(c, str)]
    wants = []
    for w in as_list(data.get("wants")):
        slug = CATEGORY_WORDS.get(str(w).strip().lower().rstrip("s")) or (str(w).strip().lower() if str(w).strip().lower() in CATEGORY_WORDS.values() else None)
        if slug and slug not in wants:
            wants.append(slug)
    result = {"room": str(data.get("room") or "")[:40], "style": str(data.get("style") or "")[:60],
              "summary": str(data.get("summary") or "")[:300], "colors": [c for c in colors if c in known_colors][:4],
              "wants": wants[:3]}
    if not (result["summary"] or result["style"] or result["colors"] or result["wants"]):
        raise ValueError("Nothing usable in the answer.")
    return result


def providers():
    """(base url, model, key) in the order they are tried; the fallback is optional."""
    out = []
    for prefix in ("VISION", "VISION_FALLBACK"):
        base, model = getattr(settings, f"{prefix}_BASE_URL", ""), getattr(settings, f"{prefix}_MODEL", "")
        if base and model:
            out.append((base.rstrip("/"), model, getattr(settings, f"{prefix}_API_KEY", "")))
    return out


class BadImage(ValueError):
    pass


def prepare(data, longest):
    """The photo as a JPEG (quality 80) whose longest side is at most `longest` px. Never made larger."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((longest, longest))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=80)
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise BadImage("The photo could not be read.") from e
    return out.getvalue()


class ContextSize(Exception):
    """The model said the image does not fit its context size."""


def error_message(e):
    """What the provider said went wrong (never the request, so the image is not logged)."""
    if isinstance(e, httpx.HTTPStatusError):
        try:
            body = e.response.json()
            err = body.get("error", body) if isinstance(body, dict) else body
            return str(err.get("message", err) if isinstance(err, dict) else err)[:300]
        except ValueError:
            return e.response.text[:300]
    return f"{e.__class__.__name__}: {e}"[:300]


def ask(base, model, key, prompt, image):
    host = urlparse(base).hostname
    timeout = LOCAL_TIMEOUT if host in LOCAL_HOSTS else REMOTE_TIMEOUT
    data_url = "data:image/jpeg;base64," + base64.b64encode(image).decode()
    try:
        res = httpx.post(f"{base}/chat/completions", timeout=timeout,
                         headers={"Authorization": f"Bearer {key}"} if key else {},
                         json={"model": model, "temperature": 0.2, "messages": [{"role": "user", "content": [
                             {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": data_url}}]}]})
        res.raise_for_status()
        return res.json()["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
        status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
        message = error_message(e)
        log.warning("Vision call failed: status=%s host=%s model=%s message=%s", status, host, model, message)
        if "context size" in message.lower():
            raise ContextSize from e
        raise


def analyse(data, kind=None):
    """Describe the room in the photo. Raises LookupError if no vision model is set up, BadImage for an unreadable
    photo, ValueError if no model gave a usable answer."""
    chain = providers()
    if not chain:
        raise LookupError("Vision is not set up.")
    known = {c for colors in Product.objects.filter(active=True).values_list("colors", flat=True) for c in colors}
    slugs = list(Category.objects.values_list("slug", flat=True))
    prompt = (f'Describe this room photo as ONE JSON object: {{"room": "", "style": "", "summary": "1-2 short sentences", '
              f'"colors": [from {sorted(known)}], "wants": [up to 3 from {slugs}]}}. No people. No prices.')
    for base, model, key in chain:  # first the main model, then the fallback
        local = urlparse(base).hostname in LOCAL_HOSTS
        sizes = [LOCAL_SIZE if local else CLOUD_SIZE, SMALL_SIZE]  # the small one only if the model says it is too big
        for n, size in enumerate(sizes):
            try:
                return clean(extract_json(ask(base, model, key, prompt, prepare(data, size))), known)
            except ContextSize:
                if n == 0:
                    continue  # one retry with the smaller image
                break
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                if isinstance(e, BadImage):
                    raise
                break
    raise ValueError("No vision model gave a usable answer.")


def photo_reply(info, session=None):
    """Plain-text reply built from the model's description and real catalogue products."""
    lines = []
    head = " · ".join(x for x in (info["room"], info["style"]) if x)
    intro = " ".join(x for x in (head.capitalize() + "." if head else "", info["summary"]) if x)
    if intro:
        lines.append(intro)
    if info["colors"]:
        lines.append("Colours I noticed: " + ", ".join(info["colors"]))
    picks = []
    for slug in info["wants"] or [None]:
        want = {"categories": [slug] if slug else [], "colors": info["colors"][:1], "tokens": []}
        rows = find_products(want)
        if not rows and want["colors"]:  # nothing in that colour: show the category anyway
            rows = find_products({**want, "colors": []})
        picks += [r for r in rows[:2] if r not in picks]
    if picks:
        remember(session, [{"product_id": r[2].id, "color": pick_color(r[2], info["colors"][0] if info["colors"] else "")} for r in picks[:4]])
        lines.append("From our store, these could suit it:\n" + describe(picks[:4]))
    else:
        lines.append("Tell me what you are looking for and I will search our range.")
    lines.append("This is based on the photo only. Check sizes before you buy.")
    return "\n\n".join(lines)
