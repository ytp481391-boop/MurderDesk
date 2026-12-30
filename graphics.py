"""
graphics.py - Pillow rendering for MurderDesk.

Public API (matches bot.py):
    await fetch_portrait(url, max_wait=...)                               -> bytes | None
    await check_image_service(url)                                        -> (bool, str)
    image_cooldown_seconds()                                              -> int
    build_investigation_wall(case_title, suspects, clues, portraits=None) -> bytes (PNG)
    build_newspaper(masthead, headline, subheadline, body, dateline="")   -> bytes (PNG)

suspects:  list of dicts with "name" and "role" keys
clues:     list of strings (only evidence the player has discovered)
portraits: dict mapping suspect name -> image bytes (or None)

build_investigation_wall and build_newspaper are synchronous. Call them with
asyncio.to_thread() from async code.
"""

import asyncio
import io
import random
import re
import time

import aiohttp
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WALL_SIZE = (1280, 900)
PAPER_SIZE = (900, 1200)
MAX_CACHED_PORTRAITS = 64
MAX_WALL_SUSPECTS = 5
MAX_WALL_CLUES = 6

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

_portrait_cache: dict = {}
_font_cache: dict = {}
_next_image_slot = 0.0   # monotonic time when the next image request may start

_FONT_CANDIDATES = {
    "serif_bold": ["DejaVuSerif-Bold.ttf", "timesbd.ttf", "LiberationSerif-Bold.ttf", "georgiab.ttf"],
    "serif": ["DejaVuSerif.ttf", "times.ttf", "LiberationSerif-Regular.ttf", "georgia.ttf"],
}


# ---------------------------------------------------------------------------
# Fonts and text helpers
# ---------------------------------------------------------------------------

def _font(style: str, size: int):
    key = (style, size)
    if key in _font_cache:
        return _font_cache[key]

    font = None
    for name in _FONT_CANDIDATES.get(style, []):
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


def _text_size(draw, text, font):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left, bottom - top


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
    """Return image bytes, or None if the image is cached-missing, rate limited or failed."""
    if not url:
        return None

    cached = _portrait_cache.get(url)
    if cached:
        return cached

    wait = _reserve_image_slot(max_wait)
    if wait is None:
        print(f"⚠️ Image skipped: provider cooldown ({image_cooldown_seconds()}s left)", flush=True)
        return None
    if wait > 0:
        await asyncio.sleep(wait)

    data, reason = await _download(url, timeout)
    if data:
        if len(_portrait_cache) >= MAX_CACHED_PORTRAITS:
            _portrait_cache.pop(next(iter(_portrait_cache)))
        _portrait_cache[url] = data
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


def _polaroid(name, role, portrait_bytes, photo):
    card_w = photo + 28
    card_h = photo + 28 + 74
    card = Image.new("RGBA", (card_w, card_h), (246, 243, 232, 255))
    card.paste(_load_portrait(portrait_bytes, (photo, photo)), (14, 14))

    d = ImageDraw.Draw(card)
    name_font = _font("serif_bold", 21)
    role_font = _font("serif", 16)
    name = _fit_text(d, name or "Unknown", name_font, card_w - 16)
    role = _fit_text(d, role or "", role_font, card_w - 16)

    base_y = photo + 14
    d.text((card_w // 2, base_y + 24), name, font=name_font, fill=(30, 25, 20, 255), anchor="mm")
    d.text((card_w // 2, base_y + 50), role, font=role_font, fill=(80, 70, 60, 255), anchor="mm")
    d.ellipse((card_w // 2 - 7, 3, card_w // 2 + 7, 17), fill=PIN_RED)
    return card


def _note_image(text, size, font):
    img = Image.new("RGBA", size, (250, 246, 222, 255))
    d = ImageDraw.Draw(img)
    pad_x = 16
    top = 28
    bottom_pad = 14
    width = size[0] - 2 * pad_x

    line_h = _text_size(d, "Ag", font)[1] + 5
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


def build_investigation_wall(case_title, suspects, clues, portraits=None):
    portraits = portraits or {}
    W, H = WALL_SIZE
    canvas = _cork_background(WALL_SIZE).convert("RGBA")

    # Title plate
    d = ImageDraw.Draw(canvas)
    title_font = _font("serif_bold", 42)
    title = _fit_text(d, (case_title or "Unsolved Case").upper(), title_font, W - 140)
    tw, th = _text_size(d, title, title_font)
    plate_h = th + 26
    plate = (W // 2 - tw // 2 - 36, 22, W // 2 + tw // 2 + 36, 22 + plate_h)
    d.rectangle(plate, fill=(236, 228, 205, 255), outline=(60, 40, 25, 255), width=3)
    d.text((W // 2, 22 + plate_h // 2), title, font=title_font, fill=(40, 25, 15, 255), anchor="mm")

    suspects = list(suspects or [])[:MAX_WALL_SUSPECTS]
    clues = [c for c in (clues or []) if c][:MAX_WALL_CLUES]
    n = len(suspects)
    photo = 200 if n <= 3 else 170

    # Layout
    card_pos = [(int(W * (i + 1) / (n + 1)), 250) for i in range(n)]

    note_w, note_h = 290, 150
    cols = 3
    note_pos = []
    for j in range(len(clues)):
        row, col = divmod(j, cols)
        note_pos.append((int(W * (col + 1) / (cols + 1)), 560 + row * 170))

    # Red string: suspects linked in a chain, and each clue tied to a suspect
    d = ImageDraw.Draw(canvas)
    for i in range(n - 1):
        d.line([card_pos[i], card_pos[i + 1]], fill=STRING_RED, width=4)
    if n:
        for j, (nx, ny) in enumerate(note_pos):
            sx, sy = card_pos[j % n]
            d.line([(sx, sy), (nx, ny - note_h // 2 + 12)], fill=STRING_RED, width=4)

    if not clues:
        d.text((W // 2, 650), "No evidence logged yet.", font=_font("serif", 28),
               fill=(235, 225, 200, 255), anchor="mm")

    # Evidence notes
    note_font = _font("serif", 19)
    for j, (text, (nx, ny)) in enumerate(zip(clues, note_pos)):
        note = _note_image(text, (note_w, note_h), note_font)
        angle = random.Random(j * 7 + 3).uniform(-3, 3)
        _paste_rotated(canvas, note, (nx, ny), angle)

    # Suspect cards
    for i, suspect in enumerate(suspects):
        name = suspect.get("name", "Unknown")
        role = suspect.get("role", "")
        card = _polaroid(name, role, portraits.get(name), photo)
        angle = random.Random(i * 31 + 7).uniform(-4, 4)
        _paste_rotated(canvas, card, card_pos[i], angle)

    return _to_png(canvas)


# ---------------------------------------------------------------------------
# Newspaper
# ---------------------------------------------------------------------------

def build_newspaper(masthead, headline, subheadline, body, dateline=""):
    W, H = PAPER_SIZE
    margin = 56

    # Aged paper: noise, slight blur, darkened edges
    base = Image.new("RGB", PAPER_SIZE, (234, 222, 190))
    noise = Image.effect_noise(PAPER_SIZE, 28).convert("RGB")
    paper = Image.blend(base, noise, 0.10).filter(ImageFilter.GaussianBlur(0.5))
    stain = Image.new("RGB", PAPER_SIZE, (128, 92, 48))
    vignette = Image.new("L", PAPER_SIZE, 0)
    ImageDraw.Draw(vignette).rectangle((50, 50, W - 50, H - 50), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(70))
    paper = Image.composite(paper, Image.blend(paper, stain, 0.45), vignette)

    img = paper.convert("RGBA")
    d = ImageDraw.Draw(img)

    d.rectangle((24, 24, W - 24, H - 24), outline=INK, width=2)

    # Masthead
    mast_font = _font("serif_bold", 66)
    mast = _fit_text(d, (masthead or "The Gazette").upper(), mast_font, W - 2 * margin)
    d.text((W // 2, 52), mast, font=mast_font, fill=INK, anchor="mt")
    _, mh = _text_size(d, mast, mast_font)
    y = 52 + mh + 14
    d.line((margin, y, W - margin, y), fill=INK, width=4)
    y += 8
    d.line((margin, y, W - margin, y), fill=INK, width=1)
    y += 10

    # Dateline row
    small_font = _font("serif", 18)
    if dateline:
        d.text((margin, y), dateline, font=small_font, fill=INK, anchor="la")
    d.text((W - margin, y), "PRICE: 2 PENCE", font=small_font, fill=INK, anchor="ra")
    y += _text_size(d, "Ag", small_font)[1] + 10
    d.line((margin, y, W - margin, y), fill=INK, width=1)
    y += 14

    # Headline
    head_font = _font("serif_bold", 54)
    head_lines = _wrap_pixels(d, (headline or "").upper(), head_font, W - 2 * margin)[:3]
    head_step = _text_size(d, "Ag", head_font)[1] + 8
    for line in head_lines:
        d.text((W // 2, y), line, font=head_font, fill=INK, anchor="ma")
        y += head_step
    y += 6

    # Subheadline
    if subheadline:
        sub_font = _font("serif", 26)
        sub_step = _text_size(d, "Ag", sub_font)[1] + 6
        for line in _wrap_pixels(d, subheadline, sub_font, W - 2 * margin)[:2]:
            d.text((W // 2, y), line, font=sub_font, fill=INK, anchor="ma")
            y += sub_step

    y += 10
    d.line((margin, y, W - margin, y), fill=INK, width=2)
    y += 16

    # Two-column body
    body_font = _font("serif", 21)
    line_h = _text_size(d, "Ag", body_font)[1] + 7
    col_gap = 30
    col_w = (W - 2 * margin - col_gap) // 2
    bottom = H - margin - 30
    per_col = max(1, (bottom - y) // line_h)
    capacity = per_col * 2

    lines = []
    for para in (body or "").split("\n"):
        if para.strip():
            lines.extend(_wrap_pixels(d, para.strip(), body_font, col_w))
            lines.append("")

    if len(lines) > capacity:
        lines = lines[:capacity]
        for k in range(len(lines) - 1, -1, -1):
            if lines[k]:
                lines[k] = _truncate(d, lines[k], body_font, col_w)
                break

    for col in range(2):
        x = margin + col * (col_w + col_gap)
        column_lines = lines[col * per_col:(col + 1) * per_col]
        for i, line in enumerate(column_lines):
            if line:
                d.text((x, y + i * line_h), line, font=body_font, fill=INK, anchor="la")

    mid = margin + col_w + col_gap // 2
    d.line((mid, y, mid, bottom), fill=INK, width=1)

    return _to_png(img)
