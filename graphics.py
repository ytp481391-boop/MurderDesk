"""
graphics.py - Pillow rendering for MurderDesk.

Public API (matches bot.py):
    await fetch_portrait(url, timeout=..., max_wait=...)                       -> bytes | None
    await check_image_service(url, timeout=...)                                -> (bool, str)
    image_cooldown_seconds()                                                   -> int
    text_layout_status()                                                       -> str
    build_investigation_wall(case_title, suspects, clues, portraits=None,
                             lang="en")                                        -> bytes (PNG)
    build_newspaper(masthead=None, headline="", subheadline="", body="",
                    dateline="", theme="victorian", portrait=None,
                    photo_caption="", lang="en")                               -> bytes (PNG)

suspects:  list of dicts with "id", "name" and "role" keys
clues:     list of dicts {"text": str, "suspect_id": str} (plain strings also accepted)
portraits: dict mapping suspect name -> image bytes (or None)
lang:      language code. Unknown codes use English. A language is enabled here by adding
           its entries to LABELS and NEWS_CONTENT.

build_* functions are synchronous. Call them with asyncio.to_thread() from async code.
"""

import asyncio
import io
import os
import random
import re
import time

import aiohttp
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

WALL_SIZE = (1280, 900)
PAPER_SIZE = (1000, 1400)
MAX_WALL_SUSPECTS = 6
MAX_WALL_CLUES = 8
PORTRAIT_TIMEOUT = 60
HTTP_HEADERS = {"User-Agent": "MurderDesk/1.0"}

# Pollinations free tier: 1 image every 45 seconds per network.
MIN_IMAGE_INTERVAL = 46
# If the next free slot is further away than this, skip the image and send text.
MAX_IMAGE_WAIT = 12
DEFAULT_RETRY_AFTER = {402: 45, 429: 45, 503: 15}

INK = (38, 30, 22, 255)
PIN_RED = (190, 25, 30, 255)
STRING_RED = (185, 22, 30, 255)

# Wall and newspaper labels. Add a language here to enable it.
LABELS = {
    "en": {
        "wall_empty": "No evidence logged yet.",
        "untitled": "Unsolved Case",
        "unknown": "Unknown",
        "advert": "ADVERTISEMENT",
        "file_photo": "FILE PHOTO",
    },
}

_next_image_slot = 0.0   # monotonic time when the next image request may start

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")

# System fonts, tried first for Latin and Cyrillic.
_FONT_CANDIDATES = {
    "serif_bold": ["DejaVuSerif-Bold.ttf", "timesbd.ttf", "LiberationSerif-Bold.ttf", "georgiab.ttf"],
    "serif": ["DejaVuSerif.ttf", "times.ttf", "LiberationSerif-Regular.ttf", "georgia.ttf"],
    "sans_bold": ["DejaVuSans-Bold.ttf", "arialbd.ttf", "LiberationSans-Bold.ttf"],
    "sans": ["DejaVuSans.ttf", "arial.ttf", "LiberationSans-Regular.ttf"],
    "mono": ["DejaVuSansMono.ttf", "cour.ttf", "LiberationMono-Regular.ttf"],
}

# Bundled fonts in the repo's fonts/ folder.
# Latin and Cyrillic use Noto Sans. Hindi uses Noto Sans Devanagari.
BUNDLED_FONTS = {
    ("latin", False): ["NotoSans-Regular.ttf"],
    ("latin", True): ["NotoSans-Bold.ttf", "NotoSans-Regular.ttf"],
    ("devanagari", False): ["NotoSansDevanagari-Regular.ttf"],
    ("devanagari", True): ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
}

_font_cache = {}
_warned = set()


def _warn_once(key: str, message: str):
    if key not in _warned:
        _warned.add(key)
        print(message, flush=True)


def _resolve_lang(lang: str) -> str:
    return lang if lang in LABELS else "en"


def _font(style: str, size: int, lang: str = "en"):
    script = "devanagari" if lang == "hi" else "latin"
    key = (style, size, script)
    if key in _font_cache:
        return _font_cache[key]
    bold = style.endswith("_bold")
    bundled = [os.path.join(FONT_DIR, name) for name in BUNDLED_FONTS.get((script, bold), [])]
    system = list(_FONT_CANDIDATES.get(style, []))
    if script == "devanagari":
        candidates = bundled
        if not any(os.path.exists(path) for path in bundled):
            _warn_once("hindi-font", "⚠️ Hindi font missing: add fonts/NotoSansDevanagari-Regular.ttf")
            candidates = system
    else:
        candidates = system + bundled
    font = None
    for name in candidates:
        try:
            font = ImageFont.truetype(name, size)
            break
        except OSError:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def text_layout_status() -> str:
    """Short status for /testapi: whether Hindi shaping and the Devanagari font are available."""
    try:
        raqm = bool(features.check("raqm"))
    except Exception:
        raqm = False
    layout = "RAQM layout (Hindi shaping OK)" if raqm else "basic layout (Hindi may look broken)"
    font_ok = os.path.exists(os.path.join(FONT_DIR, "NotoSansDevanagari-Regular.ttf"))
    return f"{layout}; Devanagari font {'found' if font_ok else 'missing'}"


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def _text_size(draw, text, font):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left, bottom - top


def _line_h(draw, font, lang="en", extra=0):
    """Line height for a font. Devanagari needs more room for vowel marks above the line."""
    sample = "कीग" if lang == "hi" else "Ag"
    if lang == "hi":
        extra += 8
    return _text_size(draw, sample, font)[1] + extra


def _fit_text(draw, text, font, max_w):
    """Return text unchanged if it fits, otherwise trim it and add '...'."""
    if _text_size(draw, text, font)[0] <= max_w:
        return text
    return _truncate(draw, text, font, max_w)


def _truncate(draw, text, font, max_w):
    """Trim text so that text + '...' fits within max_w."""
    while text and _text_size(draw, text + "...", font)[0] > max_w:
        text = text[:-1]
    return text.rstrip() + "..."


def _wrap_pixels(draw, text, font, max_w):
    words = (text or "").split()
    lines = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if _text_size(draw, trial, font)[0] <= max_w:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _paragraph_lines(draw, text, font, width, max_lines):
    """Wrap text to width and cut it to max_lines, ending the last line with '...' if cut."""
    max_lines = max(1, max_lines)
    lines = _wrap_pixels(draw, text or "", font, width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _truncate(draw, lines[-1], font, width)
    return lines


def _to_png(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Image requests (rate limited)
# ---------------------------------------------------------------------------
def image_cooldown_seconds() -> int:
    """Seconds until the next image request is allowed. 0 means a request can go now."""
    return max(0, int(_next_image_slot - time.monotonic()))


def _reserve_image_slot(max_wait: float):
    """Reserve the next request slot. Returns the seconds to wait, or None if the wait exceeds max_wait."""
    global _next_image_slot
    now = time.monotonic()
    start = max(now, _next_image_slot)
    wait = start - now
    if wait > max_wait:
        return None
    _next_image_slot = start + MIN_IMAGE_INTERVAL
    return wait


def _parse_retry_after(body: str, status: int) -> float:
    match = re.search(r"Retry after (\d+)", body or "")
    if match:
        return float(match.group(1)) + 2
    return float(DEFAULT_RETRY_AFTER.get(status, 30))


async def _download(url: str, timeout: float):
    """Single download attempt, no retries. Returns (bytes | None, reason)."""
    global _next_image_slot
    try:
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        async with aiohttp.ClientSession(timeout=client_timeout, headers=HTTP_HEADERS) as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if data:
                        return data, "OK"
                    return None, "empty response"
                body = (await resp.text())[:150]
                if resp.status in (402, 429, 503):
                    retry = _parse_retry_after(body, resp.status)
                    _next_image_slot = max(_next_image_slot, time.monotonic() + retry)
                return None, f"HTTP {resp.status}: {body}"
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        return None, f"{type(e).__name__}: {e}"


async def fetch_portrait(url, timeout=PORTRAIT_TIMEOUT, max_wait=MAX_IMAGE_WAIT):
    """Return image bytes, or None if the image is rate limited or failed.
    Caching is done by bot.py, keyed by case and suspect or room, because every URL has a random seed."""
    if not url:
        return None
    wait = _reserve_image_slot(max_wait)
    if wait is None:
        print(f"⚠️ Image skipped: provider cooldown ({image_cooldown_seconds()}s left)", flush=True)
        return None
    if wait > 0:
        await asyncio.sleep(wait)
    data, reason = await _download(url, timeout)
    if data:
        return data
    print(f"⚠️ Image failed: {reason}", flush=True)
    return None


async def check_image_service(url, timeout=PORTRAIT_TIMEOUT):
    """Owner diagnostic. Returns (ok, message). Uses one image slot if one is free."""
    if _reserve_image_slot(0) is None:
        return False, f"rate limited, next slot in {image_cooldown_seconds()}s"
    data, reason = await _download(url, timeout)
    return (data is not None), ("OK" if data else reason)


# ---------------------------------------------------------------------------
# Image processing
# ---------------------------------------------------------------------------
def _cover(img, size):
    """Scale and centre-crop an image to fill size exactly."""
    tw, th = size
    w, h = img.size
    scale = max(tw / w, th / h)
    resized = img.resize((max(tw, int(w * scale) + 1), max(th, int(h * scale) + 1)), Image.LANCZOS)
    left = (resized.width - tw) // 2
    top = (resized.height - th) // 2
    return resized.crop((left, top, left + tw, top + th))


def _placeholder(size):
    w, h = size
    img = Image.new("RGB", size, (120, 120, 128))
    d = ImageDraw.Draw(img)
    d.ellipse((int(w * 0.30), int(h * 0.15), int(w * 0.70), int(h * 0.55)), fill=(60, 60, 66))
    d.ellipse((int(w * 0.10), int(h * 0.55), int(w * 0.90), int(h * 1.20)), fill=(60, 60, 66))
    return img


def _load_portrait(data, size):
    if data:
        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")
            return _cover(img, size)
        except Exception:
            pass
    return _placeholder(size)


# ---------------------------------------------------------------------------
# Investigation wall
# ---------------------------------------------------------------------------
def _cork_background(size):
    base = Image.new("RGB", size, (176, 128, 84))
    noise = Image.effect_noise(size, 60).convert("RGB")
    return Image.blend(base, noise, 0.25).filter(ImageFilter.GaussianBlur(0.8))


def _polaroid(name, role, portrait_bytes, photo, lang="en"):
    L = LABELS[lang]
    card_w = photo + 28
    card_h = photo + 28 + 74
    card = Image.new("RGBA", (card_w, card_h), (246, 243, 232, 255))
    card.paste(_load_portrait(portrait_bytes, (photo, photo)), (14, 14))
    d = ImageDraw.Draw(card)
    name_font = _font("serif_bold", 21, lang)
    role_font = _font("serif", 16, lang)
    name = _fit_text(d, name or L["unknown"], name_font, card_w - 16)
    role = _fit_text(d, role or "", role_font, card_w - 16)
    base_y = photo + 14
    d.text((card_w // 2, base_y + 24), name, font=name_font, fill=(30, 25, 20, 255), anchor="mm")
    d.text((card_w // 2, base_y + 50), role, font=role_font, fill=(80, 70, 60, 255), anchor="mm")
    d.ellipse((card_w // 2 - 7, 3, card_w // 2 + 7, 17), fill=PIN_RED)
    return card


def _note_image(text, size, font, lang="en"):
    img = Image.new("RGBA", size, (250, 246, 222, 255))
    d = ImageDraw.Draw(img)
    pad_x = 16
    top = 28
    bottom_pad = 14
    width = size[0] - 2 * pad_x
    line_h = _line_h(d, font, lang, 5)
    max_lines = max(1, (size[1] - top - bottom_pad) // line_h)
    lines = _wrap_pixels(d, text, font, width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _truncate(d, lines[-1], font, width)
    y = top
    for line in lines:
        d.text((pad_x, y), line, font=font, fill=(35, 28, 20, 255))
        y += line_h
    d.ellipse((size[0] // 2 - 7, 6, size[0] // 2 + 7, 20), fill=PIN_RED)
    return img


def _paste_rotated(canvas, img, center, angle):
    rot = img.rotate(angle, expand=True, resample=Image.BICUBIC)
    shadow = Image.new("RGBA", rot.size, (0, 0, 0, 255))
    shadow.putalpha(rot.split()[3].point(lambda a: a * 90 // 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(5))
    x = int(center[0] - rot.width / 2)
    y = int(center[1] - rot.height / 2)
    x = max(14, min(x, canvas.width - rot.width - 14))
    y = max(14, min(y, canvas.height - rot.height - 14))
    canvas.alpha_composite(shadow, (x + 6, y + 8))
    canvas.alpha_composite(rot, (x, y))


def _clue_entries(clues):
    """Return a list of (text, suspect_id) for every clue that has text."""
    entries = []
    for c in clues or []:
        if isinstance(c, dict):
            text = str(c.get("text") or "").strip()
            sid = str(c.get("suspect_id") or "").strip()
        else:
            text = str(c or "").strip()
            sid = ""
        if text:
            entries.append((text, sid))
    return entries[:MAX_WALL_CLUES]


def build_investigation_wall(case_title, suspects, clues, portraits=None, lang="en"):
    lang = _resolve_lang(lang)
    L = LABELS[lang]
    portraits = portraits or {}
    W, H = WALL_SIZE
    canvas = _cork_background(WALL_SIZE).convert("RGBA")

    # Title plate
    d = ImageDraw.Draw(canvas)
    title_font = _font("serif_bold", 42, lang)
    title = _fit_text(d, (case_title or L["untitled"]).upper(), title_font, W - 140)
    tw, th = _text_size(d, title, title_font)
    plate_h = th + 26
    plate = (W // 2 - tw // 2 - 36, 22, W // 2 + tw // 2 + 36, 22 + plate_h)
    d.rectangle(plate, fill=(236, 228, 205, 255), outline=(60, 40, 25, 255), width=3)
    d.text((W // 2, 22 + plate_h // 2), title, font=title_font, fill=(40, 25, 15, 255), anchor="mm")

    suspects = list(suspects or [])[:MAX_WALL_SUSPECTS]
    entries = _clue_entries(clues)
    n = len(suspects)

    # Suspect cards across the top
    photo = 190 if n <= 3 else (165 if n == 4 else 140)
    card_h = photo + 28 + 74
    card_y = 124 + card_h // 2
    card_pos = [(int(W * (i + 1) / (n + 1)), card_y) for i in range(n)]
    index_by_id = {str(s.get("id")): i for i, s in enumerate(suspects) if s.get("id")}

    # Evidence notes, ordered by linked suspect so strings run left to right
    ordered = sorted(entries, key=lambda e: index_by_id.get(e[1], n))
    count = len(ordered)
    cols = 4 if count > 3 else max(1, count)
    note_w = 240 if cols == 4 else 290
    note_h = 150
    note_pos = []
    for row_start in range(0, count, cols):
        row_items = min(cols, count - row_start)
        row_y = 580 + (row_start // cols) * 172
        for k in range(row_items):
            note_pos.append((int(W * (k + 1) / (row_items + 1)), row_y))

    if not ordered:
        d.text((W // 2, 650), L["wall_empty"], font=_font("serif", 28, lang),
               fill=(235, 225, 200, 255), anchor="mm")

    # Red string: only from a clue to the suspect it implicates
    for (text, sid), (nx, ny) in zip(ordered, note_pos):
        if sid in index_by_id:
            sx, sy = card_pos[index_by_id[sid]]
            d.line([(sx, sy + card_h // 2 - 20), (nx, ny - note_h // 2 + 12)], fill=STRING_RED, width=4)

    # Evidence notes
    note_font = _font("serif", 19 if cols < 4 else 17, lang)
    for j, ((text, _sid), (nx, ny)) in enumerate(zip(ordered, note_pos)):
        note = _note_image(text, (note_w, note_h), note_font, lang)
        angle = random.Random(j * 7 + 3).uniform(-3, 3)
        _paste_rotated(canvas, note, (nx, ny), angle)

    # Suspect cards on top of the string
    for i, suspect in enumerate(suspects):
        name = suspect.get("name", "")
        role = suspect.get("role", "")
        card = _polaroid(name, role, portraits.get(name), photo, lang)
        angle = random.Random(i * 31 + 7).uniform(-4, 4)
        _paste_rotated(canvas, card, card_pos[i], angle)

    return _to_png(canvas)


# ---------------------------------------------------------------------------
# Newspaper: genre styles, filler content and illustrations
# ---------------------------------------------------------------------------
PAPER_STYLES = {
    "victorian": {
        "masthead": "The Daily Call",
        "paper": (233, 222, 192), "stain": (130, 92, 50),
        "ink": (38, 30, 22), "accent": (122, 28, 22), "accent2": (92, 70, 45),
        "muted": (95, 80, 62), "box": (226, 211, 172), "frame": (38, 30, 22),
        "mast_color": (38, 30, 22), "mast_fill": None, "mast_text": None,
        "head_color": (38, 30, 22), "mast_style": "serif_bold", "head_style": "serif_bold",
        "body_style": "serif", "mast_size": 80, "border": "double", "neon": False, "dark": False,
        "art_ink": (38, 30, 22), "art_fill": (240, 230, 205),
        "weather": "Fog on the Thames, 4°C", "price": "PRICE: 2 PENCE",
    },
    "true_crime": {
        "masthead": "The Night Crier",
        "paper": (228, 222, 206), "stain": (120, 110, 90),
        "ink": (18, 18, 18), "accent": (190, 22, 22), "accent2": (40, 40, 40),
        "muted": (80, 80, 80), "box": (214, 206, 186), "frame": (18, 18, 18),
        "mast_color": (250, 245, 230), "mast_fill": (190, 22, 22), "mast_text": (250, 245, 230),
        "head_color": (18, 18, 18), "mast_style": "sans_bold", "head_style": "sans_bold",
        "body_style": "serif", "mast_size": 92, "border": "thick", "neon": False, "dark": False,
        "art_ink": (18, 18, 18), "art_fill": (244, 238, 222),
        "weather": "Rain by evening, 58°F", "price": "PRICE: 5 CENTS",
    },
    "cyberpunk": {
        "masthead": "NEO-TOKYO SIGNAL",
        "paper": (16, 12, 30), "stain": (0, 0, 0),
        "ink": (236, 236, 255), "accent": (255, 40, 170), "accent2": (0, 240, 255),
        "muted": (150, 140, 195), "box": (30, 22, 52), "frame": (255, 40, 170),
        "mast_color": (0, 240, 255), "mast_fill": None, "mast_text": None,
        "head_color": (255, 40, 170), "mast_style": "sans_bold", "head_style": "sans_bold",
        "body_style": "mono", "mast_size": 84, "border": "neon", "neon": True, "dark": True,
        "art_ink": (0, 240, 255), "art_fill": (30, 22, 52),
        "weather": "Acid rain, 19°C", "price": "PRICE: 2 CREDITS",
    },
    "fantasy": {
        "masthead": "The Castle Herald",
        "paper": (222, 205, 160), "stain": (110, 70, 30),
        "ink": (60, 35, 15), "accent": (120, 30, 20), "accent2": (40, 90, 60),
        "muted": (100, 80, 55), "box": (212, 192, 145), "frame": (60, 35, 15),
        "mast_color": (60, 35, 15), "mast_fill": None, "mast_text": None,
        "head_color": (60, 35, 15), "mast_style": "serif_bold", "head_style": "serif_bold",
        "body_style": "serif", "mast_size": 80, "border": "double", "neon": False, "dark": False,
        "art_ink": (60, 35, 15), "art_fill": (232, 214, 172),
        "weather": "Cold rain from the north, 3°C", "price": "PRICE: 1 SILVER",
    },
    "horror": {
        "masthead": "The Dunwich Ledger",
        "paper": (190, 200, 182), "stain": (80, 95, 80),
        "ink": (22, 32, 28), "accent": (70, 120, 90), "accent2": (120, 30, 40),
        "muted": (70, 85, 75), "box": (178, 188, 170), "frame": (22, 32, 28),
        "mast_color": (22, 32, 28), "mast_fill": None, "mast_text": None,
        "head_color": (22, 32, 28), "mast_style": "serif_bold", "head_style": "serif_bold",
        "body_style": "serif", "mast_size": 82, "border": "double", "neon": False, "dark": False,
        "art_ink": (22, 32, 28), "art_fill": (200, 210, 192),
        "weather": "Sea mist, 6°C", "price": "PRICE: 3 PENCE",
    },
    "scifi": {
        "masthead": "The Orbital Dispatch",
        "paper": (14, 26, 38), "stain": (0, 0, 0),
        "ink": (205, 235, 240), "accent": (255, 140, 40), "accent2": (80, 220, 220),
        "muted": (120, 160, 170), "box": (22, 40, 56), "frame": (80, 220, 220),
        "mast_color": (80, 220, 220), "mast_fill": None, "mast_text": None,
        "head_color": (255, 140, 40), "mast_style": "sans_bold", "head_style": "sans_bold",
        "body_style": "sans", "mast_size": 84, "border": "neon", "neon": True, "dark": True,
        "art_ink": (80, 220, 220), "art_fill": (22, 40, 56),
        "weather": "Hull temperature stable, 19°C", "price": "PRICE: 1 CREDIT",
    },
}

NEWS_CONTENT_EN = {
    "victorian": {
        "briefs": [
            ("MASKED BANDIT ROBS LOMBARD STREET BANK",
             "A man in a black mask and striped jersey escaped with two hundred pounds in gold sovereigns. Constables have no description beyond the mask.",
             "robber"),
            ("CITY MARKET PRICES SOAR",
             "Cabbages now fetch sixpence a head after the wet spring. Costermongers blame the fog that has ruined the Covent Garden carrots.",
             "produce"),
            ("NEW COUGH REMEDY SWEEPS LONDON",
             "Physicians warn that Dr. Harrow's Lung Tonic holds far more laudanum than its label admits. Sales continue regardless.",
             "tonic"),
        ],
        "ads": [
            ("Pollard's Greengrocer",
             "Fresh apples, pears and winter greens. Delivered by Tuesday to all Bow Street addresses.", "produce"),
            ("Bramwell's Lavender Soap",
             "Keeps the complexion as fresh as a spring morning. Sold at every chemist in the city.", "tonic"),
        ],
        "classified": [
            "LOST: Brass pocket watch, engraved 'H.B.' Reward offered. Apply Mrs. Hale, Tanner's Row.",
            "WANTED: Honest coachman for night work. Good wages. Apply Mews Lane, No. 9.",
        ],
    },
    "true_crime": {
        "briefs": [
            ("GUNMAN IN MASK HITS SECOND NATIONAL",
             "Tellers say the robber wore a black silk mask and fled in a green sedan. Twelve thousand dollars is missing and police have no leads.",
             "robber"),
            ("SPEAKEASY RAIDED ON DOCK STREET",
             "Officers closed a basement club after a tip. Five guests and a jazz band were taken in for questioning.",
             "tonic"),
            ("MARKET FLOODED WITH CHEAP PRODUCE",
             "Tomatoes sell for a nickel a pound as valley shipments arrive. Housewives are urged to shop early.",
             "produce"),
        ],
        "ads": [
            ("Market Street Produce",
             "Apples three for a dime, potatoes by the sack. Open until nine every night.", "produce"),
            ("Doc Hartley's Nerve Tonic",
             "For sleepless nights and jumpy nerves. Two bottles for one dollar, money back if unsatisfied.", "tonic"),
        ],
        "classified": [
            "WANTED: Driver for night work, no questions asked. Apply Pier 9.",
            "FOR SALE: Packard touring car, low mileage. Inquire at the Ritz Garage.",
        ],
    },
    "cyberpunk": {
        "briefs": [
            ("NEON MASK BANDIT HITS SYNBANK TOWER",
             "Security drones lost the suspect in the sixtieth-floor vents. Losses exceed four million credits.",
             "robber"),
            ("HYDRO-FARM RECORD HARVEST",
             "Vertical farms in Shinjuku report record tomatoes and cucumbers. Synth-protein prices fall again this week.",
             "produce"),
            ("CLINIC WARNS OF BOOTLEG IMPLANTS",
             "Three patients lost neural feeds after installing unlicensed chips. Check your serial numbers before you plug in.",
             "tonic"),
        ],
        "ads": [
            ("Sakura Hydro Market",
             "Fresh greens, cherry tomatoes and mango, delivered by drone. Shop now in the Ginza sky-lane.", "produce"),
            ("NeuroFix Clinic",
             "Certified implants and free neural checkups. Walk in, glow out. Open all night.", "tonic"),
        ],
        "classified": [
            "WANTED: Runner, no questions. Pay in crypto. Alley 9, Sector Red.",
            "LOST: Cyber-cat, chrome ears, answers to Byte. Reward: 500 credits.",
        ],
    },
    "fantasy": {
        "briefs": [
            ("MASKED ROGUE RAIDS ROYAL TREASURY",
             "A thief in a black mask and striped jerkin slipped past the guards and vanished with a sack of silver crowns.",
             "robber"),
            ("MARKET DAY: TURNIPS AND LEEKS",
             "Farmers from the western valley brought fine onions, carrots and turnips. The Bakers' Guild requests prompt payment.",
             "produce"),
            ("HEALER WARNS OF FEVER",
             "Maren the apothecary advises boiling well water and drinking willow-bark tonic until the sickness passes.",
             "tonic"),
        ],
        "ads": [
            ("Greenvale Orchards",
             "Apples, pears and winter cabbage carted to any castle gate in the realm. Ask for Old Tobias.", "produce"),
            ("Maren's Elixir House",
             "Tonics for gout, fever and broken hearts. Ask within, and mind the cat.", "tonic"),
        ],
        "classified": [
            "LOST: Silver ring of House Corran, reward offered. Apply at the Castle gate.",
            "WANTED: Strong lad to carry barrels. Meals provided. Ask at the Gilded Goose.",
        ],
    },
    "horror": {
        "briefs": [
            ("MASKED STRANGER ROBS HARBOUR BANK",
             "A man in a grey mask and striped coat fled the Dunwich Savings Bank before dawn, leaving wet footprints that stop at the pier.",
             "robber"),
            ("FISHING FLEET RETURNS EMPTY",
             "Boats came back with bare nets and a warning from the harbour master. Fishmongers have raised their prices.",
             "produce"),
            ("PHARMACIST CLOSES SHOP",
             "Mr. Ambrose has shut his doors after a bottle of his tonic was found unlabelled on the pier. Nobody will say why.",
             "tonic"),
        ],
        "ads": [
            ("Dockside Greengrocer",
             "Potatoes, onions and fresh-picked cabbage. Cash only, and please do not ask about the cellar.", "produce"),
            ("Ambrose Nerve Tonic",
             "Sleep soundly. Guaranteed to quiet the whispers. Two shillings the bottle.", "tonic"),
        ],
        "classified": [
            "FOUND: Brass key with no name. Claim at the lighthouse before the tide.",
            "LOST: Grey cat, one eye green. Please return to Water Street.",
        ],
    },
    "scifi": {
        "briefs": [
            ("MASKED SMUGGLER BREACHES CARGO DECK 4",
             "A figure in a silver visor and striped flight suit stole medical supplies and vanished into a service shaft.",
             "robber"),
            ("HYDROPONICS HARVEST ON DECK 7",
             "Cucumbers, kale and carrots ripen early. Crew rations rise ten percent this cycle.",
             "produce"),
            ("MEDBAY ADVISORY",
             "The blue tonic is for radiation exposure only. Do not share pharmacy stock with off-shift crew.",
             "tonic"),
        ],
        "ads": [
            ("Deck 7 Greens Co-op",
             "Fresh tomatoes, kale and carrots. Pick up at the airlock market, bring your own bag.", "produce"),
            ("Helix Cryo-Insurance",
             "Sleep safe through the long voyage. Premiums from one ration bar a month.", "tonic"),
        ],
        "classified": [
            "LOST: Cat named Pilot, last seen in Engineering. Reward: two ration bars.",
            "WANTED: Pilot for short hops. Hazard pay. Apply Bay 2.",
        ],
    },
}

# Filler content per language. Hindi and Russian entries are added when those languages are enabled.
NEWS_CONTENT = {"en": NEWS_CONTENT_EN}


def _art_robber(d, ink, fill, accent):
    d.polygon([(34, 200), (48, 146), (152, 146), (166, 200)], fill=fill, outline=ink)
    for y in (160, 174, 188):
        d.line((44, y, 156, y), fill=accent, width=4)
    d.ellipse((62, 58, 138, 146), fill=fill, outline=ink, width=4)       # head
    d.ellipse((50, 26, 150, 66), fill=ink)                                # hat crown
    d.rounded_rectangle((30, 54, 170, 70), radius=6, fill=ink)            # hat brim
    d.rounded_rectangle((64, 92, 136, 120), radius=12, fill=ink)          # mask
    d.ellipse((80, 99, 98, 113), fill=fill)                               # eye holes
    d.ellipse((102, 99, 120, 113), fill=fill)
    d.ellipse((128, 122, 194, 194), fill=accent, outline=ink, width=4)    # money sack
    d.text((161, 158), "$", font=_font("serif_bold", 50), fill=ink, anchor="mm")


def _art_produce(d, ink, fill, accent, accent2):
    d.polygon([(28, 110), (172, 110), (154, 190), (46, 190)], fill=fill, outline=ink)  # basket
    for x in (66, 100, 134):
        d.line((x, 116, x - 10, 184), fill=ink, width=2)
    d.ellipse((46, 72, 96, 122), fill=accent, outline=ink, width=3)                     # apples
    d.ellipse((104, 66, 154, 116), fill=accent, outline=ink, width=3)
    d.line((72, 72, 78, 50), fill=ink, width=4)
    d.polygon([(88, 118), (112, 118), (100, 40)], fill=accent2, outline=ink)            # carrot
    d.line((100, 40, 96, 26), fill=ink, width=3)


def _art_tonic(d, ink, fill, accent, accent2):
    d.rounded_rectangle((90, 14, 110, 46), radius=4, fill=ink)                          # cork
    d.rectangle((84, 44, 116, 70), fill=fill, outline=ink, width=3)                     # neck
    d.rounded_rectangle((50, 66, 150, 186), radius=26, fill=fill, outline=ink, width=4)  # bottle
    d.rounded_rectangle((64, 104, 136, 156), radius=6, fill=accent, outline=ink, width=2)  # label
    d.text((100, 130), "TONIC", font=_font("serif_bold", 22), fill=fill, anchor="mm")
    d.ellipse((66, 84, 76, 94), fill=accent2)                                           # highlight


def _art(kind, size, style):
    """Draw a small illustration in the paper's ink colours and scale it to size."""
    canvas = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    ink, fill = style["art_ink"], style["art_fill"]
    accent, accent2 = style["accent"], style["accent2"]
    if kind == "produce":
        _art_produce(d, ink, fill, accent, accent2)
    elif kind == "tonic":
        _art_tonic(d, ink, fill, accent, accent2)
    else:
        _art_robber(d, ink, fill, accent)
    return canvas.resize(size, Image.LANCZOS)


def _paper_background(style):
    W, H = PAPER_SIZE
    base = Image.new("RGB", PAPER_SIZE, style["paper"])
    noise = Image.effect_noise(PAPER_SIZE, 28).convert("RGB")
    img = Image.blend(base, noise, 0.10).filter(ImageFilter.GaussianBlur(0.5))
    if not style["dark"]:
        stain = Image.new("RGB", PAPER_SIZE, style["stain"])
        vignette = Image.new("L", PAPER_SIZE, 0)
        ImageDraw.Draw(vignette).rectangle((50, 50, W - 50, H - 50), fill=255)
        vignette = vignette.filter(ImageFilter.GaussianBlur(70))
        img = Image.composite(img, Image.blend(img, stain, 0.45), vignette)
    canvas = img.convert("RGBA")
    if style["dark"]:
        # Faint neon grid for cyberpunk and sci-fi
        grid = Image.new("RGBA", PAPER_SIZE, (0, 0, 0, 0))
        gd = ImageDraw.Draw(grid)
        line_col = style["accent2"] + (34,)
        for x in range(0, W, 40):
            gd.line((x, 0, x, H), fill=line_col, width=1)
        for y in range(0, H, 40):
            gd.line((0, y, W, y), fill=line_col, width=1)
        canvas.alpha_composite(grid)
    return canvas


def _draw_frame(d, style):
    W, H = PAPER_SIZE
    c = style["frame"]
    if style["border"] == "thick":
        d.rectangle((14, 14, W - 14, H - 14), outline=c, width=10)
    else:
        d.rectangle((22, 22, W - 22, H - 22), outline=c, width=3)
        d.rectangle((32, 32, W - 32, H - 32), outline=c, width=1)


def _glow_text(canvas, xy, text, font, color, anchor="mt", radius=6):
    """Draw text with a soft neon glow onto an RGBA canvas (in place)."""
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=tuple(color) + (255,), anchor=anchor)
    glow = layer.filter(ImageFilter.GaussianBlur(radius))
    canvas.alpha_composite(glow)
    canvas.alpha_composite(layer)


def _news_box(canvas, style, box, width):
    ImageDraw.Draw(canvas).rectangle(box, fill=style["box"], outline=style["frame"], width=width)


def _photo_frame(canvas, style, box, portrait, caption, lang="en"):
    """Accused photo if one is available, otherwise the drawn robber, with a caption."""
    L = LABELS[lang]
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    _news_box(canvas, style, box, 2)
    inner = (w - 20, h - 56)
    photo = None
    if portrait:
        try:
            photo = _cover(Image.open(io.BytesIO(portrait)).convert("RGB"), inner)
        except Exception:
            photo = None
    if photo is not None:
        canvas.paste(photo, (x0 + 10, y0 + 10))
    else:
        canvas.alpha_composite(_art("robber", inner, style), (x0 + 10, y0 + 10))
    d = ImageDraw.Draw(canvas)
    cap_font = _font(style["body_style"], 16, lang)
    cap = _fit_text(d, caption or L["file_photo"], cap_font, w - 20)
    d.text((x0 + w // 2, y1 - 26), cap, font=cap_font, fill=style["ink"], anchor="mm")


def build_newspaper(masthead=None, headline="", subheadline="", body="", dateline="",
                    theme="victorian", portrait=None, photo_caption="", lang="en"):
    lang = _resolve_lang(lang)
    L = LABELS[lang]
    style = PAPER_STYLES.get(theme) or PAPER_STYLES["victorian"]
    lang_content = NEWS_CONTENT.get(lang, NEWS_CONTENT["en"])
    content = lang_content.get(theme) or NEWS_CONTENT_EN["victorian"]
    rng = random.Random(f"{headline}|{theme}")
    W, H = PAPER_SIZE
    M = 60

    canvas = _paper_background(style)
    d = ImageDraw.Draw(canvas)
    _draw_frame(d, style)
    ink, muted, box, frame_c = style["ink"], style["muted"], style["box"], style["frame"]

    # Masthead
    mast_text = (masthead or style["masthead"]).upper()
    mast_font = None
    for size in (style["mast_size"], style["mast_size"] - 10, style["mast_size"] - 20, 46):
        f = _font(style["mast_style"], size, lang)
        if _text_size(d, mast_text, f)[0] <= W - 2 * M:
            mast_font = f
            break
    if mast_font is None:
        mast_font = _font(style["mast_style"], 46, lang)
        mast_text = _fit_text(d, mast_text, mast_font, W - 2 * M)
    _, mh = _text_size(d, mast_text, mast_font)
    top = 46
    if style["mast_fill"]:
        d.rectangle((M, top - 6, W - M, top + mh + 18), fill=style["mast_fill"])
        d.text((W // 2, top + mh // 2 + 6), mast_text, font=mast_font,
               fill=style["mast_text"], anchor="mm")
        y = top + mh + 30
    else:
        if style["neon"]:
            _glow_text(canvas, (W // 2, top), mast_text, mast_font, style["mast_color"], "mt", 7)
        else:
            d.text((W // 2, top), mast_text, font=mast_font, fill=style["mast_color"], anchor="mt")
        y = top + mh + 22
    d.line((M, y, W - M, y), fill=frame_c, width=4)
    y += 7
    d.line((M, y, W - M, y), fill=frame_c, width=1)
    y += 10

    # Dateline row: date, weather and price
    small = _font(style["body_style"], 19, lang)
    small_h = _line_h(d, small, lang)
    d.text((M, y), _fit_text(d, dateline or "", small, 300), font=small, fill=muted, anchor="la")
    d.text((W // 2, y), style["weather"], font=small, fill=muted, anchor="ma")
    d.text((W - M, y), style["price"], font=small, fill=muted, anchor="ra")
    y += small_h + 8
    d.line((M, y, W - M, y), fill=frame_c, width=1)
    y += 14

    # Headline: shrink until it fits in two lines
    head_text = (headline or "").upper()
    head_w = W - 2 * M
    head_font, head_lines = None, []
    for size in (68, 60, 52, 46, 40):
        f = _font(style["head_style"], size, lang)
        lines = _wrap_pixels(d, head_text, f, head_w)
        if len(lines) <= 2:
            head_font, head_lines = f, lines
            break
    if head_font is None:
        head_font = _font(style["head_style"], 40, lang)
        head_lines = _paragraph_lines(d, head_text, head_font, head_w, 2)
    head_step = _line_h(d, head_font, lang, 6)
    for line in head_lines:
        if style["neon"]:
            _glow_text(canvas, (W // 2, y), line, head_font, style["head_color"], "ma", 5)
        else:
            d.text((W // 2, y), line, font=head_font, fill=style["head_color"], anchor="ma")
        y += head_step
    y += 4

    # Subheadline
    if subheadline:
        sub_font = _font(style["body_style"], 25, lang)
        sub_step = _line_h(d, sub_font, lang, 6)
        for line in _paragraph_lines(d, subheadline, sub_font, head_w, 2):
            d.text((W // 2, y), line, font=sub_font, fill=ink, anchor="ma")
            y += sub_step
    y += 8
    d.line((M, y, W - M, y), fill=frame_c, width=3)
    y += 6
    d.line((M, y, W - M, y), fill=frame_c, width=1)
    y += 14
    main_top = y

    # Section positions, from the bottom up
    footer_h = 40
    footer_top = H - 48 - footer_h
    ads_h = 150
    ads_top = footer_top - 18 - ads_h
    briefs_h = 300
    briefs_top = ads_top - 18 - briefs_h
    main_bottom = briefs_top - 18
    gap = 20

    # Main story: photo on the left, article on the right
    col_w = 280
    _photo_frame(canvas, style, (M, main_top, M + col_w, main_bottom), portrait,
                 photo_caption or L["file_photo"], lang)
    d = ImageDraw.Draw(canvas)
    divider_x = M + col_w + 13
    d.line((divider_x, main_top, divider_x, main_bottom), fill=frame_c, width=1)
    text_x = M + col_w + 26
    text_w = W - M - text_x
    body_font = _font(style["body_style"], 21, lang)
    line_h = _line_h(d, body_font, lang, 8)
    max_lines = max(1, (main_bottom - main_top) // line_h)
    body_lines = _paragraph_lines(d, " ".join((body or "").split()), body_font, text_w, max_lines)
    for i, line in enumerate(body_lines):
        d.text((text_x, main_top + i * line_h), line, font=body_font, fill=ink, anchor="la")

    # Three crime and news briefs
    bw = (W - 2 * M - 2 * gap) // 3
    for i, (title, text, art) in enumerate(content["briefs"][:3]):
        x0 = M + i * (bw + gap)
        x1 = x0 + bw
        _news_box(canvas, style, (x0, briefs_top, x1, briefs_top + briefs_h), 1)
        canvas.alpha_composite(_art(art, (84, 84), style), (x0 + (bw - 84) // 2, briefs_top + 12))
        d = ImageDraw.Draw(canvas)
        ty = briefs_top + 106
        tf = _font(style["head_style"], 19, lang)
        tlh = _line_h(d, tf, lang, 3)
        for line in _paragraph_lines(d, title, tf, bw - 24, 2):
            d.text((x0 + 12, ty), line, font=tf, fill=style["accent"], anchor="la")
            ty += tlh
        ty += 4
        bf = _font(style["body_style"], 17, lang)
        blh = _line_h(d, bf, lang, 4)
        max_b = max(1, (briefs_top + briefs_h - 12 - ty) // blh)
        for line in _paragraph_lines(d, text, bf, bw - 24, max_b):
            d.text((x0 + 12, ty), line, font=bf, fill=ink, anchor="la")
            ty += blh

    # Two adverts
    aw = (W - 2 * M - gap) // 2
    for i, (title, text, art) in enumerate(content["ads"][:2]):
        x0 = M + i * (aw + gap)
        x1 = x0 + aw
        d.rectangle((x0, ads_top, x1, ads_top + ads_h), fill=box, outline=style["accent"], width=2)
        canvas.alpha_composite(_art(art, (112, 112), style), (x0 + 12, ads_top + (ads_h - 112) // 2))
        d = ImageDraw.Draw(canvas)
        tx = x0 + 12 + 112 + 14
        tw_ = x1 - tx - 12
        d.text((tx, ads_top + 10), L["advert"], font=_font("sans", 12, lang), fill=muted, anchor="la")
        af = _font(style["head_style"], 20, lang)
        ay = ads_top + 30
        alh = _line_h(d, af, lang, 2)
        for line in _paragraph_lines(d, title, af, tw_, 2):
            d.text((tx, ay), line, font=af, fill=style["accent"], anchor="la")
            ay += alh
        ay += 3
        abf = _font(style["body_style"], 16, lang)
        ablh = _line_h(d, abf, lang, 3)
        max_a = max(1, (ads_top + ads_h - 10 - ay) // ablh)
        for line in _paragraph_lines(d, text, abf, tw_, max_a):
            d.text((tx, ay), line, font=abf, fill=ink, anchor="la")
            ay += ablh

    # Footer: classifieds strip
    d = ImageDraw.Draw(canvas)
    d.line((M, footer_top - 6, W - M, footer_top - 6), fill=frame_c, width=2)
    cf = _font("mono" if style["dark"] else "serif", 17, lang)
    classified = _fit_text(d, rng.choice(content["classified"]), cf, W - 2 * M)
    d.text((W // 2, footer_top + footer_h // 2), classified, font=cf, fill=muted, anchor="mm")

    return _to_png(canvas)
