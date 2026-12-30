import os
import re
import uuid
import asyncio
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
import database as db
import ai_engine as ai
import graphics as gfx
import strings as S

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

OWNER_ID = int(os.getenv("OWNER_ID", "8616399296"))
NEWSPAPER_MASTHEAD = "The Daily Call"   # text fallback only; pictures use the theme's masthead
PORTRAIT_CACHE_LIMIT = 100
SCENE_CACHE_LIMIT = 100
IMAGE_QUEUE_MAX_WAIT = 600              # seconds a background image may wait for the free-tier slot

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

active_interrogations = {}   # user_id -> suspect_id
interrogation_logs = {}      # (user_id, suspect_id) -> [{"q": str, "a": str}]
portrait_cache = {}          # (case_id, suspect_id) -> image bytes
scene_cache = {}             # (case_id, location_id) -> image bytes
pending_images = set()       # keys of image jobs already queued
image_queue = None           # asyncio.Queue, created in main()
_worker_task = None

# Temporary UI labels. Move into strings.py later.
UI_EXTRA = {
    "btn_language": "🌐 Language",
    "btn_start_case": "🎩 Start Case",
    "btn_new_case": "🎩 Start New Case",
    "access_denied": "⛔ Access denied. Admin command only.",
    "diag_running": "🔍 Running diagnostics on Groq, Neon DB, the image CDN and Pillow...",
    "stale_lead": "That lead is no longer in this room.",
}


def L(key: str) -> str:
    return UI_EXTRA[key]


# Words ignored when matching a player's action to a clue
STOPWORDS = {
    "inspect", "examine", "check", "search", "look", "review", "question", "study",
    "investigate", "find", "see", "read", "open", "take", "pick", "touch", "scan",
    "where", "what", "was", "were", "is", "are", "any", "some", "there", "this", "that",
    "room", "area", "here", "place", "thing", "scene", "item", "object", "again",
    "closely", "carefully", "around", "about", "into", "from", "by", "my", "me", "i",
    "it", "do", "did", "how", "who", "why", "the", "a", "an", "at", "of", "on", "in",
    "to", "under", "near", "for", "with", "and", "or", "all", "up", "out", "over",
}

# (key, icon, English name)
THEMES = [
    ("victorian", "🎩", "Victorian Noir (1888)"),
    ("true_crime", "🍸", "1930s Gangland Noir"),
    ("cyberpunk", "🌆", "Cyberpunk Neo-Tokyo"),
    ("fantasy", "🏰", "Medieval Dark Castle"),
    ("horror", "🐙", "Lovecraftian Horror"),
    ("scifi", "🚀", "Deep Space Mystery"),
]
THEME_KEYS = {key for key, _, _ in THEMES}


# ---------- keyboards ----------

def make_kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


def back_kb(ui="en"):
    return make_kb([[(S.t("back_to_room", ui), "nav_inspect")]])


def new_case_kb():
    return make_kb([[(L("btn_new_case"), "menu_theme")]])


def theme_label(key: str, lang: str = "en") -> str:
    icon, name = "🎩", key
    for k, i, n in THEMES:
        if k == key:
            icon, name = i, n
    if lang != "en":
        name = ai.theme_name(key, lang) or name
    return f"{icon} {name}"


def theme_kb(ui="en"):
    rows = [[(theme_label(key, ui), f"startcase_{key}")] for key, _, _ in THEMES]
    rows.append([(L("btn_language"), "menu_lang")])
    return make_kb(rows)


def language_menu_kb(ui="en", back_to_room=False):
    raw = list(S.language_buttons())
    if raw and isinstance(raw[0], tuple):
        rows = [raw[i:i + 2] for i in range(0, len(raw), 2)]
    else:
        rows = [list(r) for r in raw]
    if back_to_room:
        rows.append([(S.t("back_to_room", ui), "nav_inspect")])
    return make_kb(rows)


def abandon_confirm_kb(ui="en"):
    return make_kb([
        [(S.t("abandon_yes", ui), "action_abandon_yes")],
        [(S.t("back_to_room", ui), "nav_inspect")],
    ])


def room_keyboard(case: dict, loc: dict, ui: str):
    clue_buttons = []
    for idx, clue in enumerate(loc.get("clues", [])):
        prefix = "✅" if is_found(case, clue) else "🔎"
        label = f"{prefix} {clue.get('target', '')}"[:60]
        clue_buttons.append((label, f"inspect_{loc['id']}_{idx}"))
    rows = [clue_buttons[i:i + 2] for i in range(0, len(clue_buttons), 2)]
    rows.append([(S.t("interrogate", ui), "menu_interrogate"), (S.t("travel", ui), "menu_travel")])
    rows.append([(S.t("wall", ui), "menu_notebook"), (S.t("hint_button", ui), "action_hint")])
    rows.append([(S.t("accuse_button", ui), "menu_accuse"), (L("btn_language"), "menu_lang")])
    return make_kb(rows)


# ---------- language and state helpers ----------

def active_lang(user: dict) -> str:
    code = (user or {}).get("language") or "en"
    return code if S.is_active(code) else "en"


def case_lang(case: dict) -> str:
    code = (case or {}).get("language") or "en"
    return code if S.is_active(code) else "en"


def plain(text: str) -> str:
    return re.sub(r"[*_`]", "", str(text or ""))


def clear_user_state(user_id: int):
    active_interrogations.pop(user_id, None)
    for key in [k for k in interrogation_logs if k[0] == user_id]:
        interrogation_logs.pop(key, None)


async def get_user(tg_user: types.User) -> dict:
    return await db.get_or_create_user(tg_user.id, tg_user.full_name)


async def load_context(tg_user: types.User):
    user = await get_user(tg_user)
    case = await db.get_case(user.get("current_case_id"))
    return user, case


def rank_info(user: dict):
    rank = user.get("rank") or {}
    xp = rank.get("xp", user.get("rank_xp", 0)) or 0
    level = rank.get("level", user.get("rank_level"))
    title = rank.get("title", user.get("rank_title"))
    if level is None or title is None:
        derived = db.rank_for_xp(xp)
        if isinstance(derived, dict):
            level = level if level is not None else derived.get("level", 1)
            title = title if title is not None else derived.get("title", "Rookie Gumshoe")
        else:
            level = level if level is not None else derived[0]
            title = title if title is not None else derived[1]
    return level, title, xp


def current_location(case: dict) -> dict:
    loc_id = case.get("current_location_id")
    return next((l for l in case["locations"] if l["id"] == loc_id), case["locations"][0])


def find_suspect(case: dict, suspect_id: str):
    return next((s for s in case.get("suspects", []) if s.get("id") == suspect_id), None)


def md_safe(text) -> str:
    """Strip Markdown control characters from AI or player text before it goes into a Markdown message."""
    return re.sub(r"[*_`\[\]]", "", str(text or ""))


# ---------- clue matching ----------

def _norm_token(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokens(text: str) -> set:
    out = set()
    for word in re.findall(r"[a-z]+", str(text or "").lower()):
        if word in STOPWORDS:
            continue
        out.add(_norm_token(word))
    return out


def _token_match(a: str, b: str) -> bool:
    if a == b:
        return True
    return min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))


def _hits(action_words: set, target_words: set) -> int:
    return sum(1 for a in action_words if any(_token_match(a, t) for t in target_words))


def _score_clue(action_words: set, clue: dict) -> int:
    target_hits = _hits(action_words, _tokens(clue.get("target", "")))
    text_hits = _hits(action_words, _tokens(clue.get("finding", "")))
    if target_hits:
        return 2 * target_hits + text_hits
    if text_hits >= 2:
        return text_hits
    return 0


def match_clue_by_tokens(action: str, clues: list):
    action_words = _tokens(action)
    if not action_words:
        return None
    best_idx, best_score = None, 0
    for idx, clue in enumerate(clues):
        score = _score_clue(action_words, clue)
        if score > best_score:
            best_idx, best_score = idx, score
    return best_idx


async def _ai_clue_index(action: str, clues: list):
    try:
        idx = await ai.match_action_to_clue(action, clues)
    except Exception as e:
        print(f"⚠️ AI clue matching failed: {e}", flush=True)
        return None
    if isinstance(idx, int) and 0 <= idx < len(clues):
        return idx
    return None


async def locate_clue(case: dict, loc: dict, action: str):
    """Return (location, clue_index). Current room first (AI, then words), then other rooms (words)."""
    clues = loc.get("clues", [])
    if clues:
        idx = await _ai_clue_index(action, clues)
        if idx is None:
            idx = match_clue_by_tokens(action, clues)
        if idx is not None:
            return loc, idx
    for other in case.get("locations", []):
        if other["id"] == loc["id"]:
            continue
        idx = match_clue_by_tokens(action, other.get("clues", []))
        if idx is not None:
            return other, idx
    return None, None


def is_found_text(case: dict, finding: str) -> bool:
    return any(c.get("text") == finding for c in case.get("found_clues", []))


def is_found(case: dict, clue: dict) -> bool:
    return is_found_text(case, clue.get("finding", ""))


async def reveal_clue(case: dict, loc: dict, idx: int, lang: str) -> str:
    clue = loc["clues"][idx]
    finding = clue.get("finding", "")
    text = md_safe(finding)
    if is_found_text(case, finding):
        return f"{S.t('already_noted', lang)}\n{text}"
    case.setdefault("found_clues", []).append({
        "loc_id": loc["id"],
        "text": finding,
        "suspect_id": clue.get("suspect_id", ""),
    })
    await db.save_case(case)
    return f"{S.t('new_evidence', lang)}\n{text}"


# ---------- sending helpers ----------

async def send_text(chat_id: int, text: str, markup=None):
    try:
        return await bot.send_message(chat_id, text, reply_markup=markup, parse_mode="Markdown")
    except TelegramBadRequest as e:
        print(f"⚠️ Markdown send failed, retrying as plain text: {e}", flush=True)
        return await bot.send_message(chat_id, text, reply_markup=markup)


async def edit_or_send(call: types.CallbackQuery, text: str, markup=None):
    msg = call.message
    if msg.photo:
        # Photos cannot become text menus, so send a new message instead
        return await send_text(msg.chat.id, text, markup)
    try:
        await msg.edit_text(text, reply_markup=markup, parse_mode="Markdown")
    except TelegramBadRequest as e:
        if "not modified" in str(e):
            return
        await send_text(msg.chat.id, text, markup)


async def safe_delete(message):
    try:
        await message.delete()
    except TelegramBadRequest:
        pass


async def no_case(chat_id: int, ui: str = "en"):
    await send_text(chat_id, S.t("no_case", ui), make_kb([[(L("btn_start_case"), "menu_theme")]]))


async def send_image(chat_id: int, img: bytes, caption: str, markup=None):
    """Send a picture with a caption. Falls back to picture plus text if the caption is too long or fails."""
    if len(caption) <= 1000:
        for mode in ("Markdown", None):
            try:
                await bot.send_photo(chat_id, photo=BufferedInputFile(img, filename="image.png"),
                                     caption=caption, reply_markup=markup, parse_mode=mode)
                return
            except TelegramBadRequest as e:
                print(f"⚠️ send_photo failed (parse_mode={mode}): {e}", flush=True)
    try:
        await bot.send_photo(chat_id, photo=BufferedInputFile(img, filename="image.png"))
    except TelegramBadRequest as e:
        print(f"⚠️ send_photo fallback failed: {e}", flush=True)
    await send_text(chat_id, caption, markup)


# ---------- background image queue ----------

def _cache_put(cache: dict, key, img: bytes, limit: int):
    if key not in cache and len(cache) >= limit:
        cache.pop(next(iter(cache)))
    cache[key] = img


def _enqueue(job: dict):
    if job["pending_key"] in pending_images:
        return
    pending_images.add(job["pending_key"])
    image_queue.put_nowait(job)


def queue_scene(case: dict, loc: dict, chat_id=None, caption: str = ""):
    cache_key = (case.get("_id"), loc.get("id"))
    if cache_key in scene_cache:
        return
    url = ai.generate_image_url(loc.get("image_prompt", loc.get("name", "")),
                                case.get("theme", "victorian"), mode="scene")
    _enqueue({"kind": "scene", "url": url, "cache_key": cache_key,
              "pending_key": ("scene",) + cache_key, "chat_id": chat_id, "caption": caption})


def queue_portrait(case: dict, suspect: dict):
    cache_key = (case.get("_id"), suspect.get("id"))
    if cache_key in portrait_cache:
        return
    desc = f"{suspect.get('gender', 'person')} {suspect.get('role', 'suspect')}, {suspect.get('appearance', '')}"
    url = ai.generate_image_url(desc, case.get("theme", "victorian"), mode="portrait")
    _enqueue({"kind": "portrait", "url": url, "cache_key": cache_key,
              "pending_key": ("portrait",) + cache_key, "chat_id": None, "caption": ""})


def cached_portraits(case: dict, suspects: list) -> dict:
    """Portraits already generated, keyed by suspect name. Missing ones are queued in the background."""
    portraits = {}
    for s in suspects:
        img = portrait_cache.get((case.get("_id"), s.get("id")))
        if img:
            portraits[s["name"]] = img
        else:
            queue_portrait(case, s)
    return portraits


async def _run_image_job(job: dict):
    try:
        img = await gfx.fetch_portrait(job["url"], max_wait=IMAGE_QUEUE_MAX_WAIT)
    except Exception as e:
        print(f"⚠️ Background image skipped: {e}", flush=True)
        return
    if not img:
        print("⚠️ Background image skipped: no image returned", flush=True)
        return
    if job["kind"] == "scene":
        _cache_put(scene_cache, job["cache_key"], img, SCENE_CACHE_LIMIT)
    else:
        _cache_put(portrait_cache, job["cache_key"], img, PORTRAIT_CACHE_LIMIT)
    if job.get("chat_id"):
        await send_image(job["chat_id"], img, job.get("caption", ""))


async def image_worker():
    while True:
        job = await image_queue.get()
        try:
            await _run_image_job(job)
        except Exception as e:
            print(f"⚠️ Background image failed: {e}", flush=True)
        finally:
            pending_images.discard(job["pending_key"])
            image_queue.task_done()


# ---------- newspaper ----------

def _newspaper_copy(case: dict, outcome: str, accused_name: str):
    name = accused_name or "The suspect"
    if outcome == "solved":
        headline = case.get("newspaper_headline") or f"{name.upper()} CAUGHT"
        sub = f"{name} is taken into custody. The truth behind {case.get('title', 'the case')} is finally known."
    elif outcome == "wrong_arrest":
        headline = "ARREST MADE IN MURDER CASE"
        sub = f"{name} is detained, but the real killer remains at large."
    else:
        headline = "CASE REMAINS UNSOLVED"
        sub = "Scotland Yard closes the file without an arrest."
    return headline, sub


async def send_newspaper(chat_id: int, case: dict, outcome: str, accused: dict = None, markup=None):
    lang = case_lang(case)
    accused_name = accused.get("name", "") if accused else ""
    article = await ai.generate_newspaper_article(case, outcome, accused_name, lang)
    headline, subheadline = _newspaper_copy(case, outcome, accused_name)
    body = article or "Further details are withheld pending enquiries."
    # Only use a portrait that is already cached. Newspapers never trigger a new image request.
    portrait = portrait_cache.get((case.get("_id"), accused.get("id"))) if accused else None
    if portrait and accused_name:
        photo_caption = S.t("photo_pictured", lang, name=accused_name.upper())
    elif accused_name:
        photo_caption = S.t("photo_artist", lang)
    else:
        photo_caption = S.t("photo_file", lang)
    try:
        img = await asyncio.to_thread(
            gfx.build_newspaper,
            masthead=None,
            headline=headline,
            subheadline=subheadline,
            body=body,
            dateline=case.get("incident_date", ""),
            theme=case.get("theme", "victorian"),
            portrait=portrait,
            photo_caption=photo_caption,
            lang=lang,
        )
    except Exception as e:
        print(f"⚠️ Newspaper render failed: {e}", flush=True)
        img = None
    if img:
        caption = f"{S.t('newspaper_caption', lang)}\n*{md_safe(headline)}*\n{md_safe(subheadline)}"
        await send_image(chat_id, img, caption, markup)
    else:
        await send_text(chat_id, f"🗞️ *{md_safe(NEWSPAPER_MASTHEAD).upper()}*\n\n*{md_safe(headline)}*\n\n{md_safe(body)}", markup)


async def close_active_case(tg_user: types.User, chat_id: int):
    user, case = await load_context(tg_user)
    ui = active_lang(user)
    if not case:
        await send_text(chat_id, S.t("no_case_to_close", ui))
        return
    await db.update_user_record(tg_user.id, set_fields={"current_case_id": None})
    clear_user_state(tg_user.id)
    await send_newspaper(chat_id, case, "abandoned")
    await send_text(chat_id, S.t("case_closed", ui))
    await send_text(chat_id, S.t("choose_setting", ui), theme_kb(ui))


async def send_abandon_prompt(chat_id: int, ui: str):
    await send_text(chat_id, S.t("abandon_confirm", ui), abandon_confirm_kb(ui))


# ---------- room rendering ----------

async def render_scene(chat_id: int, case: dict, ui: str):
    loc = current_location(case)
    clues = loc.get("clues", [])
    found = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc["id"]])
    caption = S.t(
        "room_caption", ui,
        name=md_safe(loc.get("name", "")).upper(),
        description=md_safe(loc.get("description", "")),
        found=found,
        total=len(clues),
        type_hint=S.t("type_hint", ui),
    )
    markup = room_keyboard(case, loc, ui)
    img = scene_cache.get((case.get("_id"), loc.get("id")))
    if img:
        await send_image(chat_id, img, caption, markup)
        return
    # Room text and buttons go out immediately. The picture follows when it is ready.
    await send_text(chat_id, caption, markup)
    queue_scene(case, loc, chat_id, f"📷 {loc.get('name', '')}")


async def show_room(call: types.CallbackQuery, case: dict, ui: str):
    await safe_delete(call.message)
    await render_scene(call.message.chat.id, case, ui)


# ---------- start, help, profile, abandon ----------

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user, case = await load_context(message.from_user)
    ui = active_lang(user)
    if case:
        kb = make_kb([
            [(S.t("resume", ui), "nav_inspect")],
            [(S.t("close_case", ui), "action_abandon_ask")],
        ])
        await send_text(message.chat.id, S.t("ongoing", ui, title=md_safe(case.get("title", ""))), kb)
        return
    await send_text(message.chat.id, S.t("choose_language", "en"), language_menu_kb("en"))


@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    user = await get_user(message.from_user)
    await send_text(message.chat.id, S.t("help", active_lang(user)))


@dp.message(Command("profile"))
async def cmd_profile(message: types.Message):
    user = await get_user(message.from_user)
    ui = active_lang(user)
    level, title, xp = rank_info(user)
    stats = user.get("stats") or {}
    text = S.t(
        "profile", ui,
        name=md_safe(user.get("username") or message.from_user.full_name),
        level=level,
        title=md_safe(title),
        xp=xp,
        points=user.get("deduction_points", 0),
        solved=stats.get("solved", 0),
        failed=stats.get("failed", 0),
    )
    await send_text(message.chat.id, text)


@dp.message(Command("abandon"))
async def cmd_abandon(message: types.Message):
    user, case = await load_context(message.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(message.chat.id, ui)
        return
    await send_abandon_prompt(message.chat.id, ui)


@dp.callback_query(F.data == "action_abandon_ask")
async def callback_abandon_ask(call: types.CallbackQuery):
    await call.answer()
    user = await get_user(call.from_user)
    await send_abandon_prompt(call.message.chat.id, active_lang(user))


@dp.callback_query(F.data == "action_abandon_yes")
async def callback_abandon_yes(call: types.CallbackQuery):
    await call.answer()
    await close_active_case(call.from_user, call.message.chat.id)


# ---------- setup: language and theme ----------

@dp.callback_query(F.data == "menu_lang")
async def callback_menu_lang(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    await send_text(call.message.chat.id, S.t("choose_language", ui),
                    language_menu_kb(ui, back_to_room=bool(case)))


@dp.callback_query(F.data == "menu_theme")
async def callback_menu_theme(call: types.CallbackQuery):
    await call.answer()
    user = await get_user(call.from_user)
    ui = active_lang(user)
    await edit_or_send(call, S.t("choose_setting", ui), theme_kb(ui))


@dp.callback_query(F.data.startswith("lang_"))
async def set_language(call: types.CallbackQuery):
    code = call.data[len("lang_"):]
    valid_codes = {c for c, _ in S.LANGUAGES}
    if code not in valid_codes:
        await call.answer()
        return
    if not S.is_active(code):
        # Inactive language: show a plain alert and keep the menu open
        await call.answer(plain(S.t("coming_soon", "en")), show_alert=True)
        return
    await call.answer()
    await db.set_user_language(call.from_user.id, code)
    _, case = await load_context(call.from_user)
    if case:
        await show_room(call, case, code)
    else:
        await edit_or_send(call, S.t("choose_setting", code), theme_kb(code))


@dp.callback_query(F.data.startswith("startcase_"))
async def start_case(call: types.CallbackQuery):
    await call.answer()
    theme = call.data[len("startcase_"):]
    if theme not in THEME_KEYS:
        return
    user = await get_user(call.from_user)
    lang = active_lang(user)
    chat_id = call.message.chat.id
    loading = await send_text(chat_id, S.t("case_loading", lang))
    try:
        dossier = await ai.generate_fictional_case(theme, lang)
        case_id = uuid.uuid4().hex[:8]
        dossier.update({
            "_id": case_id,
            "theme": theme,
            "language": lang,
            "user_id": call.from_user.id,
            "current_location_id": dossier["locations"][0]["id"],
            "found_clues": [],
        })
        await db.save_case(dossier)
        await db.update_user_record(call.from_user.id,
                                    set_fields={"current_case_id": case_id},
                                    add_played_case=case_id)
        clear_user_state(call.from_user.id)
        await safe_delete(loading)
        intro = S.t(
            "case_briefing", lang,
            title=md_safe(dossier.get("title", "")),
            date=md_safe(dossier.get("incident_date", "")),
            coroner=md_safe(dossier.get("coroner_report", "")),
            summary=md_safe(dossier.get("incident_summary", "")),
        )
        await send_text(chat_id, intro)
        await render_scene(chat_id, dossier, lang)
    except Exception as e:
        print(f"❌ Error initiating case: {e}", flush=True)
        await send_text(chat_id, S.t("case_error", lang), theme_kb(lang))


# ---------- room: navigation and clues ----------

@dp.callback_query(F.data == "nav_inspect")
async def nav_inspect(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    active_interrogations.pop(call.from_user.id, None)
    if case:
        await show_room(call, case, ui)
    else:
        await no_case(call.message.chat.id, ui)


@dp.callback_query(F.data.startswith("inspect_"))
async def inspect_object(call: types.CallbackQuery):
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    if not case:
        await call.answer()
        await no_case(call.message.chat.id, ui)
        return
    rest = call.data[len("inspect_"):]
    loc_id, sep, idx_text = rest.rpartition("_")
    loc = current_location(case)
    if not sep or not idx_text.isdigit():
        await call.answer()
        return
    if loc_id != loc["id"]:
        await call.answer(L("stale_lead"), show_alert=True)
        return
    idx = int(idx_text)
    if idx >= len(loc.get("clues", [])):
        await call.answer()
        return
    await call.answer()
    active_interrogations.pop(call.from_user.id, None)
    text = await reveal_clue(case, loc, idx, case_lang(case))
    await send_text(call.message.chat.id, text, back_kb(ui))


# ---------- interrogation ----------

@dp.callback_query(F.data == "menu_interrogate")
async def interrogate_menu(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(call.message.chat.id, ui)
        return
    active_interrogations.pop(call.from_user.id, None)
    rows = []
    for s in case.get("suspects", []):
        icon = "👨" if s.get("gender") == "male" else "👩"
        rows.append([(f"{icon} {s['name']} ({s.get('role', '')})"[:60], f"question_{s['id']}")])
    rows.append([(S.t("back_to_room", ui), "nav_inspect")])
    await send_text(call.message.chat.id, S.t("pick_suspect", ui), make_kb(rows))


@dp.callback_query(F.data.startswith("question_"))
async def start_interrogation_dialogue(call: types.CallbackQuery):
    await call.answer()
    suspect_id = call.data[len("question_"):]
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    chat_id = call.message.chat.id
    if not case:
        await no_case(chat_id, ui)
        return
    suspect = find_suspect(case, suspect_id)
    if not suspect:
        return
    active_interrogations[call.from_user.id] = suspect_id
    caption = S.t(
        "interrogation_header", case_lang(case),
        name=md_safe(suspect.get("name")),
        role=md_safe(suspect.get("role")),
        appearance=md_safe(suspect.get("appearance")),
    )
    img = portrait_cache.get((case.get("_id"), suspect.get("id")))
    if img:
        await send_image(chat_id, img, caption, back_kb(ui))
    else:
        await send_text(chat_id, caption, back_kb(ui))
        queue_portrait(case, suspect)


# ---------- travel ----------

@dp.callback_query(F.data == "menu_travel")
async def travel_menu(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(call.message.chat.id, ui)
        return
    active_interrogations.pop(call.from_user.id, None)
    current = case.get("current_location_id")
    rows = [[(f"🚶 {loc['name']}"[:60], f"goto_{loc['id']}")]
            for loc in case["locations"] if loc["id"] != current]
    rows.append([(S.t("back_to_room", ui), "nav_inspect")])
    await send_text(call.message.chat.id, S.t("pick_destination", ui), make_kb(rows))


@dp.callback_query(F.data.startswith("goto_"))
async def goto_location(call: types.CallbackQuery):
    new_loc = call.data[len("goto_"):]
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    if not case:
        await call.answer()
        await no_case(call.message.chat.id, ui)
        return
    if not any(l["id"] == new_loc for l in case["locations"]):
        await call.answer()
        return
    await call.answer()
    active_interrogations.pop(call.from_user.id, None)
    case["current_location_id"] = new_loc
    await db.save_case(case)
    await show_room(call, case, ui)


# ---------- investigation wall ----------

@dp.callback_query(F.data == "menu_notebook")
@dp.message(Command("notebook"))
async def show_notebook(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    user, case = await load_context(event.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(chat_id, ui)
        return
    suspects = case.get("suspects", [])
    found = [c for c in case.get("found_clues", []) if c.get("text")]
    clue_entries = [{"text": c["text"], "suspect_id": c.get("suspect_id", "")} for c in found]
    wall_suspects = [{"id": s["id"], "name": s["name"], "role": s.get("role", "")} for s in suspects]
    suspects_list = ", ".join(md_safe(f"{s['name']} ({s.get('role', '')})") for s in suspects)
    caption = S.t("wall_caption", ui, count=len(found), suspects=suspects_list)
    portraits = cached_portraits(case, suspects)
    await bot.send_chat_action(chat_id, "upload_photo")
    try:
        wall = await asyncio.to_thread(
            gfx.build_investigation_wall,
            case.get("title", "Unsolved Case"),
            wall_suspects,
            clue_entries,
            portraits,
            lang=case_lang(case),
        )
    except Exception as e:
        print(f"⚠️ Wall render failed: {e}", flush=True)
        wall = None
    if wall:
        await send_image(chat_id, wall, caption, back_kb(ui))
    else:
        clues = "\n".join(f"• {md_safe(c['text'])}" for c in found) or "_No documented clues yet._"
        await send_text(chat_id, f"{caption}\n\n{clues}", back_kb(ui))


# ---------- hint ----------

@dp.callback_query(F.data == "action_hint")
@dp.message(Command("hint"))
async def give_hint(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    user, case = await load_context(event.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(chat_id, ui)
        return
    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    hidden = []
    for loc in case.get("locations", []):
        for clue in loc.get("clues", []):
            if clue.get("finding") not in found_texts:
                hidden.append(f"{loc['name']}: {clue.get('target', '')}")
    if not hidden:
        await send_text(chat_id, S.t("hint_nothing_left", ui), back_kb(ui))
        return
    points = int(user.get("deduction_points", 0) or 0)
    if points < 1:
        await send_text(chat_id, S.t("hint_no_points", ui), back_kb(ui))
        return
    await db.update_user_record(event.from_user.id, inc_fields={"deduction_points": -1})
    hint = await ai.get_ai_hint(case, case_lang(case), hidden)
    text = (
        f"{S.t('hint_title', ui)}\n"
        f"_{md_safe(hint)}_\n\n"
        f"{S.t('hint_points_left', ui, points=points - 1)}"
    )
    await send_text(chat_id, text, back_kb(ui))


# ---------- accusation ----------

@dp.callback_query(F.data == "menu_accuse")
@dp.message(Command("accuse"))
async def accuse_menu(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    user, case = await load_context(event.from_user)
    ui = active_lang(user)
    if not case:
        await no_case(chat_id, ui)
        return
    rows = [[(S.t("warrant", ui, name=s["name"])[:60], f"finalaccuse_{s['id']}")]
            for s in case.get("suspects", [])]
    rows.append([(S.t("back_to_room", ui), "nav_inspect")])
    await send_text(chat_id, S.t("prosecutor_desk", ui), make_kb(rows))


@dp.callback_query(F.data.startswith("finalaccuse_"))
async def evaluate_accusation(call: types.CallbackQuery):
    await call.answer()
    suspect_id = call.data[len("finalaccuse_"):]
    user, case = await load_context(call.from_user)
    ui = active_lang(user)
    chat_id = call.message.chat.id
    if not case:
        await no_case(chat_id, ui)
        return
    accused = find_suspect(case, suspect_id)
    if not accused:
        return
    lang = case_lang(case)
    solution = case.get("solution", {}) or {}
    is_correct = solution.get("culprit_id") == suspect_id
    summary = md_safe(solution.get("summary", "The investigation has concluded."))
    await db.update_user_record(call.from_user.id, set_fields={"current_case_id": None})
    clear_user_state(call.from_user.id)
    if is_correct:
        await db.update_user_record(call.from_user.id,
                                    inc_fields={"rank.xp": 75, "deduction_points": 3, "stats.solved": 1})
        await send_text(chat_id, f"{S.t('case_cracked', lang)}\n\n_{summary}_")
        await send_newspaper(chat_id, case, "solved", accused=accused, markup=new_case_kb())
    else:
        await db.update_user_record(call.from_user.id, inc_fields={"stats.failed": 1})
        await send_text(chat_id, S.t("wrongful_arrest", lang, name=md_safe(accused["name"])))
        await send_newspaper(chat_id, case, "wrong_arrest", accused=accused, markup=new_case_kb())


# ---------- owner diagnostics ----------

@dp.message(Command("testapi"))
async def cmd_test_api(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer(L("access_denied"))
        return
    status = await message.answer(L("diag_running"))
    diag = await ai.run_diagnostics(db.db_available)
    img_ok, img_reason = await gfx.check_image_service(ai.generate_image_url("test scene", mode="scene"))
    try:
        await asyncio.to_thread(gfx.build_newspaper, headline="TEST", subheadline="", body="Diagnostic render.")
        pillow_ok = True
    except Exception as e:
        print(f"⚠️ Pillow diagnostic failed: {e}", flush=True)
        pillow_ok = False

    groq = diag["groq"]
    neon_ok = diag["neon"]["ok"]
    model = getattr(ai, "ACTIVE_MODEL", None) or getattr(ai, "GROQ_MODEL", "unknown")
    groq_icon = "🟢" if groq["ok"] else "🔴"
    neon_icon = "🟢" if neon_ok else "🟡"
    if img_ok:
        img_icon = "🟢"
    elif "rate limited" in img_reason:
        img_icon = "🟡"
    else:
        img_icon = "🔴"
    pillow_icon = "🟢" if pillow_ok else "🔴"
    neon_text = "CONNECTED" if neon_ok else "IN-MEMORY FALLBACK"
    img_text = "OK" if img_ok else f"{img_reason} (the game sends text instead)"
    pillow_text = "OK" if pillow_ok else "FAILED (wall and newspaper will fall back to text)"
    overall = ("All systems operational! Ready to solve mysteries. 🚀"
               if groq["ok"] and pillow_ok else
               "⚠️ Check the Render logs for the errors above.")
    report = (
        "🛠️ SYSTEM DIAGNOSTIC REPORT\n\n"
        f"{groq_icon} Groq ({model}): {'ONLINE' if groq['ok'] else 'OFFLINE'}\n"
        f"   Latency: {groq.get('latency')}s | Reply: {groq.get('reply')}\n\n"
        f"{neon_icon} Neon PostgreSQL: {neon_text}\n\n"
        f"{img_icon} Image CDN (Pollinations): {img_text}\n\n"
        f"{pillow_icon} Graphics (Pillow): {pillow_text}\n"
        f"   Fonts: {gfx.text_layout_status()}\n\n"
        f"Status: {overall}"
    )
    await status.edit_text(report)


# ---------- sandbox: free text goes to interrogation or exploration ----------

@dp.message()
async def sandbox_message_handler(message: types.Message):
    if not message.text or message.text.startswith("/"):
        return
    user, case = await load_context(message.from_user)
    ui = active_lang(user)
    chat_id = message.chat.id
    if not case:
        await no_case(chat_id, ui)
        return
    user_id = message.from_user.id
    suspect_id = active_interrogations.get(user_id)
    if suspect_id:
        suspect = find_suspect(case, suspect_id)
        if suspect:
            clang = case_lang(case)
            log = interrogation_logs.setdefault((user_id, suspect_id), [])
            known = [c["text"] for c in case.get("found_clues", []) if c.get("text")]
            await bot.send_chat_action(chat_id, "typing")
            response = await ai.interrogate_suspect_ai(case, suspect, message.text, clang, log, known)
            response = response or "..."
            log.append({"q": message.text, "a": response})
            del log[:-10]
            await send_text(chat_id, f"🗣️ *{md_safe(suspect['name'])}:*\n{md_safe(response)}", back_kb(ui))
            return
        active_interrogations.pop(user_id, None)

    clang = case_lang(case)
    loc = current_location(case)
    found_loc, idx = await locate_clue(case, loc, message.text)
    if found_loc is None:
        no_clue = md_safe(ai.no_clue_reply(message.text, loc.get("name", "")))
        text = f"{S.t('no_clue_prefix', clang)}\n{no_clue}"
    elif found_loc["id"] == loc["id"]:
        text = await reveal_clue(case, loc, idx, clang)
    else:
        text = S.t("elsewhere", clang, place=md_safe(found_loc["name"]))
    await send_text(chat_id, text, back_kb(ui))


# ---------- heartbeat & startup ----------

async def handle_ping(request):
    return web.Response(text="Detective Headquarters Server Online & Running!")


async def main():
    global image_queue, _worker_task
    print("🚀 Detective Headquarters Bot starting up...", flush=True)
    await db.init_db()

    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"🌐 Heartbeat server active on port {port}", flush=True)

    image_queue = asyncio.Queue()
    _worker_task = asyncio.create_task(image_worker())
    print("🖼️ Background image worker started", flush=True)
    print(f"🔤 Text layout: {gfx.text_layout_status()}", flush=True)

    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram polling active. Ready for Inspector inquiries.", flush=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
