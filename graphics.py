import io
import math
import random
import re
import asyncio

import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

import ai_engine as ai

WALL_W = 1200
PAPER_W, PAPER_H = 900, 1200
INK = (35, 25, 18)
RED = (176, 26, 26)
NAME_TITLES = {"lord", "lady", "sir", "dr", "mrs", "mr", "miss", "the", "and"}

NEWS_FALLBACK = {
    "wrong": "Scotland Yard has detained a suspect, but the evidence is thin and the city is uneasy. Investigators continue their inquiries.",
    "unsolved": "No arrest has been made. The killer remains unknown and the case stays open.",
}

_portrait_cache = {}
_font_cache = {}


def load_font(size: int):
    if size not in _font_cache:
        try:
            _font_cache[size] = ImageFont.load_default(size=size)
        except TypeError:
            _font_cache[size] = ImageFont.load_default()
    return _font_cache[size]


def fonts() -> dict:
    return {
        "tiny": load_font(15), "small": load_font(17), "head_s": load_font(22),
        "note": load_font(19), "title": load_font(28),
        "mast": load_font(84), "sub": load_font(18), "head": load_font(50),
        "cap": load_font(18), "body": load_font(22), "foot": load_font(16),
    }


def wrap(draw, text, font, max_width):
    lines, cur = [], ""
    for word in str(text or "").split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def center_text(draw, cx, y, text, font, fill):
    w = draw.textlength(text, font=font)
    draw.text((cx - w / 2, y), text, font=font, fill=fill)


def name_tokens(name: str) -> set:
    return {w.lower() for w in re.findall(r"[A-Za-z]+", name or "")
            if len(w) > 3 and w.lower() not in NAME_TITLES}


async def fetch_image_bytes(url: str):
    timeout = aiohttp.ClientTimeout(total=60)
    for attempt in (1, 2):
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 1000:
                            return data
                    print(f"⚠️ Image HTTP {resp.status} (attempt {attempt})", flush=True)
        except Exception as e:
            print(f"⚠️ Image fetch error (attempt {attempt}): {e}", flush=True)
        await asyncio.sleep(1)
    return None


async def get_portrait_bytes(case: dict, suspect: dict):
    """Cached per case + suspect, so the same face shows on the wall, in interrogation and in the paper."""
    key = (case.get("_id"), suspect.get("id"))
    if key in _portrait_cache:
        return _portrait_cache[key]
    appearance = suspect.get("appearance") or f"{suspect.get('gender', 'male')} suspect in period attire"
    url = ai.generate_image_url(f"{appearance}, {suspect.get('personality', '')}",
                                case.get("theme", "victorian"), mode="portrait")
    data = await fetch_image_bytes(url)
    if data:
        _portrait_cache[key] = data
    return data


def open_image(data: bytes):
    try:
        return Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        return None


def placeholder_portrait(size):
    img = Image.new("RGB", size, (55, 55, 62))
    d = ImageDraw.Draw(img)
    center_text(d, size[0] / 2, size[1] / 2 - 85, "?", load_font(170), (150, 150, 160))
    return img


def cork_background(w: int, h: int):
    img = Image.new("RGB", (w, h), (150, 104, 62))
    d = ImageDraw.Draw(img)
    rnd = random.Random(42)
    shades = [(118, 78, 44), (172, 126, 82), (134, 92, 54), (186, 142, 98), (160, 115, 72)]
    for _ in range(w * h // 35):
        d.point((rnd.randrange(w), rnd.randrange(h)), fill=rnd.choice(shades))
    return img.filter(ImageFilter.SMOOTH)


def clipping(kicker: str, headline: str, body: str, f: dict):
    w, h = 270, 190
    card = Image.new("RGB", (w, h), (226, 214, 184))
    d = ImageDraw.Draw(card)
    d.text((12, 10), kicker.upper()[:34], font=f["tiny"], fill=(95, 65, 40))
    y = 34
    for line in wrap(d, headline.upper(), f["head_s"], w - 24)[:2]:
        d.text((12, y), line, font=f["head_s"], fill=INK)
        y += 27
    y += 6
    for line in wrap(d, body, f["tiny"], w - 24):
        if y > h - 22:
            break
        d.text((12, y), line, font=f["tiny"], fill=(70, 50, 38))
        y += 19
    return card.convert("RGBA").rotate(random.uniform(-3, 3), resample=Image.BICUBIC,
                                       expand=True, fillcolor=(0, 0, 0, 0))


def sticky_note(location: str, finding: str, f: dict, width: int = 300):
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    head = wrap(d, location.upper(), f["tiny"], width - 24)[:1]
    body = wrap(d, finding, f["note"], width - 24)
    if len(body) > 5:
        body = body[:5]
        body[-1] = body[-1].rstrip(" ,.") + "..."
    height = max(150, 50 + len(body) * 24 + 18)

    img = Image.new("RGB", (width, height), (255, 236, 112))
    draw = ImageDraw.Draw(img)
    if head:
        draw.text((12, 26), head[0], font=f["tiny"], fill=(110, 85, 20))
    for i, line in enumerate(body):
        draw.text((12, 50 + i * 24), line, font=f["note"], fill=(25, 25, 70))
    cx = int(width / 2)
    draw.ellipse([cx - 7, 4, cx + 7, 18], fill=RED)
    return img.convert("RGBA").rotate(random.uniform(-4, 4), resample=Image.BICUBIC,
                                      expand=True, fillcolor=(0, 0, 0, 0))


def polaroid(portrait_bytes, name: str, role: str, f: dict, size=(170, 170)):
    img = open_image(portrait_bytes) if portrait_bytes else None
    img = ImageOps.fit(img, size) if img is not None else placeholder_portrait(size)
    frame = Image.new("RGB", (size[0] + 26, size[1] + 84), (246, 244, 236))
    frame.paste(img, (13, 13))
    d = ImageDraw.Draw(frame)
    cx = frame.width / 2
    center_text(d, cx, 13 + size[1] + 10, name[:22], f["small"], (30, 30, 30))
    center_text(d, cx, 13 + size[1] + 38, role[:26], f["tiny"], (90, 90, 90))
    d.ellipse([cx - 7, 2, cx + 7, 16], fill=RED)
    return frame.convert("RGBA").rotate(random.uniform(-4, 4), resample=Image.BICUBIC,
                                        expand=True, fillcolor=(0, 0, 0, 0))


def _render_wall(case: dict, portraits: list) -> bytes:
    f = fonts()
    suspects = case.get("suspects", [])
    found = case.get("found_clues", [])
    loc_names = {loc["id"]: loc["name"] for loc in case.get("locations", [])}

    rows = max(1, math.ceil(len(found) / 3))
    W, H = WALL_W, 430 + rows * 200 + 10
    canvas = cork_background(W, H)
    d = ImageDraw.Draw(canvas)

    # Title banner
    d.rectangle([30, 18, W - 30, 86], fill=(242, 234, 212), outline=(90, 60, 30), width=3)
    title = f"INVESTIGATION WALL: {case.get('title', 'Unsolved Case')}"
    if len(title) > 62:
        title = title[:59] + "..."
    center_text(d, W / 2, 34, title, f["title"], INK)

    # Case clippings (never spoil the culprit)
    c1 = clipping("The Daily Call", case.get("title", "Unsolved Case"), case.get("incident_date", ""), f)
    c2 = clipping("Scene report", "Crime scene", case.get("incident_summary", ""), f)
    canvas.paste(c1, (40, 105), c1)
    canvas.paste(c2, (330, 118), c2)

    # Suspect polaroids on the right
    n = max(1, len(suspects))
    region_x0, region_w = 640, W - 680
    slot = region_w / n
    suspect_centers = {}
    for i, s in enumerate(suspects):
        pol = polaroid(portraits[i] if i < len(portraits) else None,
                       s.get("name", "Suspect"), s.get("role", ""), f)
        cx = region_x0 + slot * (i + 0.5)
        canvas.paste(pol, (int(cx - pol.width / 2), 115), pol)
        suspect_centers[s["id"]] = (cx, 115 + pol.height / 2)

    # Sticky notes: real found evidence only
    placements = []
    for i, item in enumerate(found):
        loc_name = loc_names.get(item.get("loc_id"), "Unknown location")
        text = item.get("text", "")
        note = sticky_note(loc_name, text, f)
        x = 50 + (i % 3) * 390
        y = 430 + (i // 3) * 200
        center = (x + note.width / 2, y + note.height / 2)
        placements.append((note, (x, y), center, text))

    # Red string: link each note to the suspects it names, otherwise chain it to the previous note
    for i, (_, _, center, text) in enumerate(placements):
        words = set(re.findall(r"[a-z]+", text.lower()))
        targets = [s for s in suspects if name_tokens(s.get("name", "")) & words]
        if targets:
            for s in targets:
                d.line([center, suspect_centers[s["id"]]], fill=RED, width=4)
        elif i > 0:
            d.line([center, placements[i - 1][2]], fill=RED, width=3)

    for note, (x, y), _, _ in placements:
        canvas.paste(note, (x, y), note)

    if not found:
        center_text(d, W / 2, 500, "No evidence pinned yet. Inspect the scenes and question the suspects.",
                    f["note"], (240, 230, 205))

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


async def build_wall(case: dict) -> bytes:
    suspects = case.get("suspects", [])
    portraits = await asyncio.gather(*(get_portrait_bytes(case, s) for s in suspects))
    return await asyncio.to_thread(_render_wall, case, list(portraits))


def _sepia(img, size):
    gray = ImageOps.grayscale(ImageOps.fit(img, size))
    return ImageOps.colorize(gray, black=(40, 28, 18), white=(236, 224, 192))


def _render_newspaper(headline: str, article: str, portrait_bytes, caption: str, footer: str, f: dict) -> bytes:
    W, H = PAPER_W, PAPER_H
    paper = Image.new("RGB", (W, H), (232, 220, 188))
    d = ImageDraw.Draw(paper)
    rnd = random.Random(9)
    for _ in range(W * H // 50):
        d.point((rnd.randrange(W), rnd.randrange(H)),
                fill=rnd.choice([(218, 205, 170), (242, 233, 210)]))

    # Masthead
    center_text(d, W / 2, 26, "The Daily Call", f["mast"], INK)
    d.line([(40, 128), (W - 40, 128)], fill=INK, width=3)
    center_text(d, W / 2, 138, "SPECIAL INQUEST EDITION", f["sub"], INK)
    d.line([(40, 170), (W - 40, 170)], fill=INK, width=1)

    # Headline
    y = 186
    for line in wrap(d, headline, f["head"], W - 120)[:3]:
        center_text(d, W / 2, y, line, f["head"], INK)
        y += 58
    y += 10
    d.line([(40, y), (W - 40, y)], fill=INK, width=1)
    top = y + 16

    # Portrait with caption
    px, pw, ph = 50, 330, 360
    portrait_img = open_image(portrait_bytes) if portrait_bytes else None
    if portrait_img is None:
        portrait_img = placeholder_portrait((pw, ph))
    paper.paste(_sepia(portrait_img, (pw, ph)), (px, top))
    d.rectangle([px - 3, top - 3, px + pw + 2, top + ph + 2], outline=INK, width=2)
    cy = top + ph + 12
    for line in wrap(d, caption, f["cap"], pw)[:3]:
        d.text((px, cy), line, font=f["cap"], fill=INK)
        cy += 24

    # Article column
    ax, aw = 420, 430
    ay = top
    for line in wrap(d, article, f["body"], aw):
        if ay > H - 110:
            break
        d.text((ax, ay), line, font=f["body"], fill=INK)
        ay += 31

    # Footer
    d.line([(40, H - 70), (W - 40, H - 70)], fill=INK, width=2)
    center_text(d, W / 2, H - 54, footer, f["foot"], INK)

    buf = io.BytesIO()
    paper.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


async def build_newspaper(case: dict, outcome: str, article: str, accused: dict = None) -> bytes:
    """outcome: 'solved' | 'wrong' | 'unsolved'. The article text should already be generated."""
    title = case.get("title", "The Unsolved Case")
    solution = case.get("solution", {})

    if outcome == "solved":
        subject = next((s for s in case.get("suspects", []) if s["id"] == solution.get("culprit_id")), None)
        headline = (case.get("newspaper_headline") or "MURDERER BROUGHT TO JUSTICE").upper()
        caption = f"{subject['name']}, the killer, now in custody." if subject else "The killer is in custody."
        footer = "Case closed. Send /start for your next mystery!"
        fallback = solution.get("summary", "")
    elif outcome == "wrong":
        subject = accused
        name = accused.get("name", "a suspect") if accused else "a suspect"
        headline = f"MYSTERY DEEPENS: {name.upper()} ARRESTED, KILLER STILL AT LARGE"
        caption = f"{name}, taken into custody by Scotland Yard."
        footer = "The true killer walks free. Send /start to try again!"
        fallback = NEWS_FALLBACK["wrong"]
    else:
        subject = None
        headline = f"{title.upper()} REMAINS UNSOLVED"
        caption = "Identity of the killer unknown."
        footer = "The file stays open. Send /start for a new mystery!"
        fallback = NEWS_FALLBACK["unsolved"]

    portrait = await get_portrait_bytes(case, subject) if subject else None
    return await asyncio.to_thread(_render_newspaper, headline, article or fallback,
                                   portrait, caption, footer, fonts())
