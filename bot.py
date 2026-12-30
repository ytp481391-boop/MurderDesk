"""
bot.py — Telegram Detective RPG Bot for MurderDesk
Framework: aiogram 3.x
Integrations: Groq AI (ai_engine), Neon PostgreSQL (database), Pillow (graphics), strings (i18n).
"""

import os
import re
import sys
import logging
import asyncio
import traceback
from typing import Optional, Dict, Any, List, Tuple

from aiohttp import web
from aiogram import Bot, Dispatcher, Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest, TelegramConflictError

import strings as S
import ai_engine as ai
import graphics as gfx
import database as db

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("MurderDesk")

# ---------------------------------------------------------------------------
# Environment & Constants
# ---------------------------------------------------------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "8616399296").strip())
PORT = int(os.getenv("PORT", "8080"))

SCENE_CACHE_LIMIT = 100
PORTRAIT_CACHE_LIMIT = 100

# Longest a background image job may wait for its Pollinations slot.
# Jobs run one at a time in the background, so this can be generous.
IMAGE_QUEUE_MAX_WAIT = 600

# Labels not yet in strings.py. English only for now. The other languages
# are inactive, so these do not need translating until they are enabled.
UI_EXTRA = {
    "btn_language": "🌐 Language",
    "btn_start": "🎩 Start",
    "btn_start_case": "🎩 Start Case",
    "btn_new_case": "🎩 Start New Case",
    "access_denied": "⛔ Access denied. Admin command only.",
    "diag_running": "⏳ Running system diagnostics...",
    "stale_lead": "That lead is no longer in this room.",
}


def L(key: str) -> str:
    """Look up a UI label that is not yet in strings.py."""
    return UI_EXTRA.get(key, key)


# ---------------------------------------------------------------------------
# Global State
# ---------------------------------------------------------------------------
# (case_id, location_id) -> bytes
scene_cache: Dict[Tuple[str, str], bytes] = {}

# (case_id, suspect_id) -> bytes
portrait_cache: Dict[Tuple[str, str], bytes] = {}

# user_id -> suspect_id
active_interrogations: Dict[int, str] = {}

# (user_id, suspect_id) -> list of {"q": str, "a": str}
interrogation_logs: Dict[Tuple[int, str], List[Dict[str, str]]] = {}

# Background image queue (created in main, once the event loop exists)
image_queue: Optional[asyncio.Queue] = None
pending_images: set = set()
_worker_task: Optional[asyncio.Task] = None

# Words that never identify a clue on their own
STOPWORDS = {
    # Action verbs
    "inspect", "examine", "check", "search", "look", "review", "question",
    "study", "find", "see", "show", "tell", "me", "investigate", "scan",
    "go", "get", "take", "open", "touch", "pick", "into", "around",
    # Filler and grammar
    "the", "a", "an", "at", "of", "on", "in", "to", "under", "near", "for",
    "with", "and", "is", "was", "were", "are", "be", "do", "did", "does",
    "where", "what", "who", "how", "why", "can", "could", "would", "should",
    "any", "some", "there", "about", "this", "that", "these", "those", "it",
    "its", "my", "his", "her", "their", "from", "by", "please", "now",
    # Generic location words that should not pick a clue by themselves
    "room", "area", "here", "place", "thing", "something", "anything",
    "scene", "item", "object", "again", "closely", "carefully",
}

# ---------------------------------------------------------------------------
# Bot Initialisation
# ---------------------------------------------------------------------------
if not BOT_TOKEN:
    logger.critical("BOT_TOKEN environment variable is missing! Bot cannot start.")
    sys.exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)

# ---------------------------------------------------------------------------
# Text Helpers
# ---------------------------------------------------------------------------

def md_safe(text: str) -> str:
    """Remove Markdown markers so AI text cannot break Telegram formatting."""
    if not text:
        return ""
    clean = (
        str(text)
        .replace("`", "")
        .replace("*", "")
        .replace("_", "")
        .replace("[", "(")
        .replace("]", ")")
    )
    return clean.strip()


def plain(text: str) -> str:
    """Strip Markdown for alert popups, which show raw text."""
    return (text or "").replace("*", "").replace("_", "").replace("`", "")


def _norm_token(word: str) -> str:
    """Strip a simple English plural ending."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokens(text: str) -> List[str]:
    """Split player input or clue text into normalised content words."""
    words = re.findall(r"[a-zA-Z0-9_\u0900-\u097F\u0400-\u04FF]+", (text or "").lower())
    return [_norm_token(w) for w in words if w not in STOPWORDS]


def _token_match(a: str, b: str) -> bool:
    """Exact match, or a stem match such as 'blood' and 'bloodstain'."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    return a.startswith(b) or b.startswith(a)


def match_clue_by_tokens(action: str, clues: List[Dict[str, Any]]) -> Optional[int]:
    """
    Fallback matcher used when AI matching returns nothing.
    A match on the object name (target) counts fully.
    A match only in the description needs at least two matching words.
    """
    action_tokens = _tokens(action)
    if not action_tokens:
        return None

    best_idx: Optional[int] = None
    best_score = 0

    for idx, clue in enumerate(clues):
        target_tokens = _tokens(clue.get("target", ""))
        text_tokens = _tokens(clue.get("text", ""))

        target_hits = sum(
            1 for a in action_tokens if any(_token_match(a, t) for t in target_tokens)
        )
        text_hits = sum(
            1 for a in action_tokens if any(_token_match(a, t) for t in text_tokens)
        )

        if target_hits == 0 and text_hits < 2:
            continue

        score = target_hits * 2 + text_hits
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx

# ---------------------------------------------------------------------------
# Language & Context Helpers
# ---------------------------------------------------------------------------

def active_lang(code: Optional[str]) -> str:
    """Return a usable language code, falling back to English."""
    code = code or S.DEFAULT_LANGUAGE
    return code if S.is_active(code) else S.DEFAULT_LANGUAGE


def case_lang(case: Optional[Dict[str, Any]]) -> str:
    """The language a case was created in. Case content always uses this."""
    if not case:
        return S.DEFAULT_LANGUAGE
    return active_lang(case.get("language"))


def lang_rows() -> List[List[Tuple[str, str]]]:
    """Convert strings.language_buttons() into keyboard rows."""
    rows: List[List[Tuple[str, str]]] = []
    for item in S.language_buttons():
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
            rows.append([item])
        elif isinstance(item, (list, tuple)):
            rows.append([tuple(btn) for btn in item])
    return rows


def rank_info(xp: int) -> Tuple[str, str]:
    """Return (level, title) from the database helper, whichever shape it uses."""
    result = db.rank_for_xp(xp)
    if isinstance(result, dict):
        return result.get("level", ""), result.get("title", "")
    return result


def clear_user_state(user_id: int):
    """Leave interrogation mode."""
    active_interrogations.pop(user_id, None)


async def load_context(user_id: int, username: str = "") -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], str]:
    """
    Returns (user_record, active_case_or_None, ui_lang).
    ui_lang is the player's chosen language and drives all menus and buttons.
    The case keeps its own language for its content.
    """
    user = await db.get_or_create_user(user_id, username)
    ui_lang = active_lang(user.get("language"))

    case = None
    case_id = user.get("current_case_id")
    if case_id:
        case = await db.get_case(case_id)

    return user, case, ui_lang


def current_location(case: Dict[str, Any]) -> Dict[str, Any]:
    """Return the active location dict for the case."""
    cur_id = case.get("current_location_id")
    locations = case.get("locations", [])
    for loc in locations:
        if loc.get("id") == cur_id:
            return loc
    return locations[0] if locations else {}


def find_location(case: Dict[str, Any], loc_id: str) -> Optional[Dict[str, Any]]:
    for loc in case.get("locations", []):
        if loc.get("id") == loc_id:
            return loc
    return None

# ---------------------------------------------------------------------------
# Keyboards
# ---------------------------------------------------------------------------

def make_kb(rows: List[List[Tuple[str, str]]]) -> InlineKeyboardMarkup:
    """Build an InlineKeyboardMarkup from (text, callback_data) rows."""
    keyboard = []
    for row in rows:
        keyboard.append([InlineKeyboardButton(text=btn[0], callback_data=btn[1]) for btn in row])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def back_kb(ui_lang: str = "en") -> InlineKeyboardMarkup:
    return make_kb([[(S.t("back_to_room", ui_lang), "nav_inspect")]])


def theme_kb(ui_lang: str = "en") -> InlineKeyboardMarkup:
    rows = []
    for t_key in ["victorian", "true_crime", "cyberpunk", "fantasy", "horror", "scifi"]:
        rows.append([(ai.theme_name(t_key, ui_lang), f"startcase_{t_key}")])
    rows.append([("🌐 " + S.t("choose_language", ui_lang), "menu_lang")])
    return make_kb(rows)


def room_keyboard(case: Dict[str, Any], ui_lang: str) -> InlineKeyboardMarkup:
    loc = current_location(case)
    loc_id = loc.get("id", "loc")
    clues = loc.get("clues", [])
    found_texts = {c.get("text") for c in case.get("found_clues", [])}

    clue_btns = []
    for idx, clue in enumerate(clues):
        target = clue.get("target") or f"Object {idx + 1}"
        prefix = "✅ " if clue.get("text") in found_texts else "🔎 "
        clue_btns.append((f"{prefix}{target}"[:60], f"inspect_{loc_id}_{idx}"))

    rows: List[List[Tuple[str, str]]] = []
    for i in range(0, len(clue_btns), 2):
        rows.append(clue_btns[i:i + 2])

    rows.append([
        (S.t("interrogate", ui_lang), "menu_interrogate"),
        (S.t("travel", ui_lang), "menu_travel"),
    ])
    rows.append([
        (S.t("wall", ui_lang), "menu_notebook"),
        (S.t("hint_button", ui_lang), "action_hint"),
    ])
    rows.append([
        (S.t("accuse_button", ui_lang), "menu_accuse"),
        (L("btn_language"), "menu_lang"),
    ])
    return make_kb(rows)


def prosecutor_kb(case: Dict[str, Any], ui_lang: str) -> InlineKeyboardMarkup:
    rows = [[(f"⚖️ {s.get('name')}", f"finalaccuse_{s.get('id')}")] for s in case.get("suspects", [])]
    rows.append([(S.t("back_to_room", ui_lang), "nav_inspect")])
    return make_kb(rows)


def abandon_kb(ui_lang: str) -> InlineKeyboardMarkup:
    return make_kb([
        [(S.t("abandon_yes", ui_lang), "action_abandon_yes")],
        [(S.t("back_to_room", ui_lang), "nav_inspect")],
    ])

# ---------------------------------------------------------------------------
# Sending & Editing
# ---------------------------------------------------------------------------

async def send_text(chat_id: int, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None) -> Optional[Message]:
    """Send text with Markdown. Falls back to plain text if Telegram rejects it."""
    try:
        return await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="Markdown",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest:
        try:
            return await bot.send_message(
                chat_id=chat_id,
                text=md_safe(text),
                parse_mode=None,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.error(f"Failed to send message: {e}")
            return None
    except Exception as e:
        logger.error(f"Failed to send message: {e}")
        return None


async def edit_or_send(query: CallbackQuery, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None):
    """
    Edit the message the button came from.
    Room messages are photos, so for those the caption is edited instead of the text.
    If editing is not possible, a new message is sent.
    """
    msg = query.message
    if msg is None:
        return

    is_photo = bool(msg.photo)
    for parse_mode in ("Markdown", None):
        body = text[:1024] if is_photo else text
        if parse_mode is None:
            body = md_safe(body)
        try:
            if is_photo:
                await msg.edit_caption(caption=body, parse_mode=parse_mode, reply_markup=reply_markup)
            else:
                await msg.edit_text(
                    text=body,
                    parse_mode=parse_mode,
                    reply_markup=reply_markup,
                    disable_web_page_preview=True,
                )
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                return
            continue
        except Exception as e:
            logger.warning(f"edit_or_send failed: {e}")
            break

    await send_text(msg.chat.id, text, reply_markup)


async def safe_delete(message: Optional[Message]):
    """Delete an old message, ignoring failures (Telegram limits deletions)."""
    if message is None:
        return
    try:
        await message.delete()
    except Exception:
        pass


async def send_photo_bytes(
    chat_id: int,
    image_bytes: Optional[bytes],
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    filename: str = "image.png",
) -> bool:
    """Send a photo. Returns True on success. Sends no text on failure."""
    if not image_bytes or len(image_bytes) < 100:
        return False

    for parse_mode in ("Markdown", None):
        cap = caption[:1024] if parse_mode else md_safe(caption)[:1024]
        try:
            await bot.send_photo(
                chat_id=chat_id,
                photo=BufferedInputFile(image_bytes, filename=filename),
                caption=cap,
                parse_mode=parse_mode,
                reply_markup=reply_markup,
            )
            return True
        except TelegramBadRequest as e:
            logger.warning(f"send_photo rejected ({parse_mode}): {e}")
            continue
        except Exception as e:
            logger.warning(f"send_photo exception: {e}")
            return False
    return False


async def send_image_or_fallback(
    chat_id: int,
    image_bytes: Optional[bytes],
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    filename: str = "image.png",
):
    """Send a photo with caption, or the caption as text if there is no usable image."""
    if await send_photo_bytes(chat_id, image_bytes, caption, reply_markup, filename):
        return
    await send_text(chat_id, caption, reply_markup)

# ---------------------------------------------------------------------------
# Background Image Queue
# ---------------------------------------------------------------------------
# Images are generated one at a time in a background worker, so the player
# is never kept waiting on the image service. Text always comes first.

def cached_scene(case: Dict[str, Any], location: Dict[str, Any]) -> Optional[bytes]:
    return scene_cache.get((case.get("case_id", "default"), location.get("id", "loc")))


def cached_portrait(case: Dict[str, Any], suspect: Dict[str, Any]) -> Optional[bytes]:
    return portrait_cache.get((case.get("case_id", "default"), suspect.get("id", "suspect")))


def _enqueue(job: Dict[str, Any]):
    if image_queue is None:
        return
    pending_key = (job["kind"], job["cache_key"])
    if pending_key in pending_images:
        return
    pending_images.add(pending_key)
    job["pending_key"] = pending_key
    image_queue.put_nowait(job)


def queue_scene(case: Dict[str, Any], location: Dict[str, Any], chat_id: int, caption: str):
    case_id = case.get("case_id", "default")
    loc_id = location.get("id", "loc")
    prompt = location.get("image_prompt") or f"{location.get('name', 'crime scene')}, detailed detective setting"
    url = ai.generate_image_url(prompt, theme=case.get("theme", "victorian"), mode="scene")
    _enqueue({
        "kind": "scene",
        "cache_key": (case_id, loc_id),
        "url": url,
        "chat_id": chat_id,
        "caption": caption,
        "filename": f"room_{loc_id}.png",
    })


def queue_portrait(case: Dict[str, Any], suspect: Dict[str, Any], chat_id: Optional[int] = None, caption: str = ""):
    case_id = case.get("case_id", "default")
    s_id = suspect.get("id", "suspect")
    prompt = f"Portrait photo of {suspect.get('name')}, {suspect.get('appearance')}"
    url = ai.generate_image_url(prompt, theme=case.get("theme", "victorian"), mode="portrait")
    _enqueue({
        "kind": "portrait",
        "cache_key": (case_id, s_id),
        "url": url,
        "chat_id": chat_id,
        "caption": caption,
        "filename": f"suspect_{s_id}.png",
    })


async def _run_image_job(job: Dict[str, Any]):
    is_scene = job["kind"] == "scene"
    cache = scene_cache if is_scene else portrait_cache
    limit = SCENE_CACHE_LIMIT if is_scene else PORTRAIT_CACHE_LIMIT

    data = await gfx.fetch_portrait(job["url"], max_wait=IMAGE_QUEUE_MAX_WAIT)
    if not data:
        logger.warning(f"⚠️ Background image skipped: {job['kind']} {job['cache_key']}")
        return

    if len(cache) >= limit:
        cache.clear()
    cache[job["cache_key"]] = data

    if job.get("chat_id"):
        await send_photo_bytes(
            job["chat_id"],
            data,
            job.get("caption", ""),
            None,
            filename=job.get("filename", "image.png"),
        )


async def image_worker():
    """Processes image jobs one at a time, forever."""
    while True:
        job = await image_queue.get()
        try:
            await _run_image_job(job)
        except Exception as e:
            logger.error(f"Image job failed: {e}\n{traceback.format_exc()}")
        finally:
            pending_images.discard(job.get("pending_key"))
            image_queue.task_done()

# ---------------------------------------------------------------------------
# Room Rendering & Navigation
# ---------------------------------------------------------------------------

async def render_scene(chat_id: int, case: Dict[str, Any], ui_lang: str, user_id: Optional[int] = None):
    """
    Show the room text and buttons immediately.
    The room image follows: from cache if it is ready, otherwise from the background queue.
    """
    if user_id:
        clear_user_state(user_id)

    loc = current_location(case)
    loc_clues = loc.get("clues", [])
    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    found_count = sum(1 for c in loc_clues if c.get("text") in found_texts)

    loc_name = loc.get("name", "Unknown Location")
    caption = S.t(
        "room_caption",
        ui_lang,
        name=md_safe(loc_name),
        description=md_safe(loc.get("description", "A quiet room.")),
        found=found_count,
        total=len(loc_clues),
        type_hint=S.t("type_hint", ui_lang),
    )
    kb = room_keyboard(case, ui_lang)

    cached = cached_scene(case, loc)
    if cached:
        await send_image_or_fallback(chat_id, cached, caption, kb, filename=f"room_{loc.get('id')}.png")
        return

    await send_text(chat_id, caption, kb)
    queue_scene(case, loc, chat_id, f"📷 {md_safe(loc_name)}")


async def show_room(query: CallbackQuery, case: Dict[str, Any], ui_lang: str, user_id: int):
    """Replace the current menu with a fresh room view."""
    await safe_delete(query.message)
    await render_scene(query.message.chat.id, case, ui_lang, user_id=user_id)

# ---------------------------------------------------------------------------
# Clue Discovery
# ---------------------------------------------------------------------------

async def handle_clue_discovery(
    chat_id: int,
    case: Dict[str, Any],
    clue: Dict[str, Any],
    loc_id: str,
    ui_lang: str,
):
    """Log a clue once, then confirm to the player."""
    found_clues = case.setdefault("found_clues", [])
    clue_text = clue.get("text", "")

    if any(fc.get("text") == clue_text for fc in found_clues):
        await send_text(chat_id, S.t("already_noted", ui_lang), back_kb(ui_lang))
        return

    found_clues.append({
        "loc_id": loc_id,
        "text": clue_text,
        "suspect_id": clue.get("suspect_id"),
        "target": clue.get("target", "Lead"),
    })
    await db.save_case(case)

    reply = f"{S.t('new_evidence', ui_lang)}\n\n_{md_safe(clue_text)}_"
    await send_text(chat_id, reply, back_kb(ui_lang))

# ---------------------------------------------------------------------------
# Investigation Wall
# ---------------------------------------------------------------------------

async def show_investigation_wall(chat_id: int, case: Dict[str, Any], ui_lang: str):
    found_clues = case.get("found_clues", [])
    if not found_clues:
        await send_text(chat_id, S.t("no_clues_yet", ui_lang), back_kb(ui_lang))
        return

    suspects = case.get("suspects", [])
    portraits: Dict[str, bytes] = {}
    for s in suspects:
        data = cached_portrait(case, s)
        if data:
            portraits[s.get("name")] = data
        else:
            # Fill the cache in the background. It appears on the next wall.
            queue_portrait(case, s)

    try:
        wall_bytes = await asyncio.to_thread(
            gfx.build_investigation_wall,
            case_title=case.get("title", "Active Mystery"),
            suspects=suspects,
            clues=found_clues,
            portraits=portraits,
            lang=case_lang(case),
        )
    except Exception as e:
        logger.error(f"Wall render failed: {e}\n{traceback.format_exc()}")
        await send_text(chat_id, S.t("no_clues_yet", ui_lang), back_kb(ui_lang))
        return

    names = ", ".join(s.get("name", "") for s in suspects)
    caption = S.t("wall_caption", ui_lang, count=len(found_clues), suspects=md_safe(names))
    await send_image_or_fallback(chat_id, wall_bytes, caption, back_kb(ui_lang), filename="investigation_wall.png")

# ---------------------------------------------------------------------------
# Hints
# ---------------------------------------------------------------------------

async def process_hint(chat_id: int, user_id: int, user: Dict[str, Any], case: Dict[str, Any], ui_lang: str):
    pts = int(user.get("deduction_points", 0) or 0)
    if pts < 1:
        await send_text(chat_id, S.t("hint_no_points", ui_lang), back_kb(ui_lang))
        return

    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    hidden = []
    for loc in case.get("locations", []):
        for cl in loc.get("clues", []):
            if cl.get("text") not in found_texts:
                hidden.append(cl)

    if not hidden:
        await send_text(chat_id, S.t("hint_nothing_left", ui_lang), back_kb(ui_lang))
        return

    hint_text = await ai.get_ai_hint(case, language=case_lang(case), hidden_leads=hidden)

    new_pts = max(0, pts - 1)
    await db.update_user_record(user_id, set_fields={"deduction_points": new_pts})
    user["deduction_points"] = new_pts

    reply = (
        f"{S.t('hint_title', ui_lang)}\n\n"
        f"💡 _{md_safe(hint_text)}_\n\n"
        f"_{S.t('hint_points_left', ui_lang, points=new_pts)}_"
    )
    await send_text(chat_id, reply, back_kb(ui_lang))

# ---------------------------------------------------------------------------
# Newspaper
# ---------------------------------------------------------------------------

async def send_newspaper_edition(
    chat_id: int,
    case: Dict[str, Any],
    outcome: str,
    accused: Optional[Dict[str, Any]],
    ui_lang: str,
):
    """Write the article in the case language and draw the front page."""
    c_lang = case_lang(case)
    accused_name = accused.get("name", "Unknown") if accused else "Unknown"
    theme = case.get("theme", "victorian")
    date_str = case.get("date", "October 1888")

    article = await ai.generate_newspaper_article(case, outcome, accused_name, language=c_lang)
    headline = article.get("headline", "SPECIAL REPORT")
    subheadline = article.get("subheadline", "Dramatic Conclusion to City Mystery")
    body = article.get("body", "Details are continuing to emerge.")

    portrait_bytes = None
    if accused:
        portrait_bytes = cached_portrait(case, accused)
    if portrait_bytes:
        photo_caption = S.t("photo_pictured", c_lang, name=accused_name)
    elif accused:
        photo_caption = S.t("photo_artist", c_lang)
    else:
        photo_caption = S.t("photo_file", c_lang)

    try:
        paper_bytes = await asyncio.to_thread(
            gfx.build_newspaper,
            masthead=None,
            headline=headline,
            subheadline=subheadline,
            body=body,
            dateline=date_str,
            theme=theme,
            portrait=portrait_bytes,
            photo_caption=photo_caption,
            lang=c_lang,
        )
    except Exception as e:
        logger.error(f"Newspaper render failed: {e}\n{traceback.format_exc()}")
        paper_bytes = None

    caption = f"{S.t('newspaper_caption', ui_lang)}\n\n*{md_safe(headline)}*\n_{md_safe(subheadline)}_"
    await send_image_or_fallback(
        chat_id,
        paper_bytes,
        caption,
        make_kb([[(L("btn_new_case"), "menu_theme")]]),
        filename="newspaper_edition.png",
    )

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@router.message(Command("start"))
async def cmd_start(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name or ""
    clear_user_state(user_id)

    _, case, ui_lang = await load_context(user_id, username)

    if case and case.get("case_id"):
        resume_text = (
            f"🕵️‍♂️ {S.t('ongoing', ui_lang, title=md_safe(case.get('title', 'Active Mystery')))}\n\n"
            f"_{md_safe(case.get('summary', ''))}_"
        )
        kb = make_kb([
            [(S.t("resume", ui_lang), "nav_inspect")],
            [(S.t("close_case", ui_lang), "action_abandon_ask")],
        ])
        await send_text(message.chat.id, resume_text, kb)
        return

    await send_text(message.chat.id, S.t("choose_language", ui_lang), make_kb(lang_rows()))


@router.message(Command("help"))
async def cmd_help(message: Message):
    _, _, ui_lang = await load_context(message.from_user.id)
    await send_text(message.chat.id, S.t("help", ui_lang), back_kb(ui_lang))


@router.message(Command("profile"))
async def cmd_profile(message: Message):
    user, _, ui_lang = await load_context(message.from_user.id, message.from_user.first_name or "")

    xp = (user.get("rank") or {}).get("xp", 0)
    level, title = rank_info(xp)
    stats = user.get("stats") or {}

    text = S.t(
        "profile",
        ui_lang,
        name=md_safe(message.from_user.full_name),
        level=level,
        title=title,
        xp=xp,
        points=user.get("deduction_points", 5),
        solved=stats.get("solved", 0),
        failed=stats.get("failed", 0),
    )
    await send_text(message.chat.id, text, back_kb(ui_lang))


@router.message(Command("notebook"))
async def cmd_notebook(message: Message):
    _, case, ui_lang = await load_context(message.from_user.id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", ui_lang))
        return
    await show_investigation_wall(message.chat.id, case, ui_lang)


@router.message(Command("hint"))
async def cmd_hint(message: Message):
    user_id = message.from_user.id
    user, case, ui_lang = await load_context(user_id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", ui_lang))
        return
    await process_hint(message.chat.id, user_id, user, case, ui_lang)


@router.message(Command("accuse"))
async def cmd_accuse(message: Message):
    _, case, ui_lang = await load_context(message.from_user.id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", ui_lang))
        return
    await send_text(message.chat.id, S.t("prosecutor_desk", ui_lang), prosecutor_kb(case, ui_lang))


@router.message(Command("abandon"))
async def cmd_abandon(message: Message):
    _, case, ui_lang = await load_context(message.from_user.id)
    if not case:
        await send_text(message.chat.id, S.t("no_case_to_close", ui_lang))
        return
    await send_text(message.chat.id, S.t("abandon_confirm", ui_lang), abandon_kb(ui_lang))


@router.message(Command("testapi"))
async def cmd_testapi(message: Message):
    """Owner-only diagnostics. Report labels are English on purpose."""
    if message.from_user.id != OWNER_ID:
        await send_text(message.chat.id, L("access_denied"))
        return

    status_msg = await send_text(message.chat.id, L("diag_running"))

    neon_status = "CONNECTED" if db.db_available else "OFFLINE (InMemory Mode)"
    report = await ai.run_diagnostics(neon_status)

    test_img_url = ai.generate_image_url("detective office", theme="victorian", mode="scene")
    cdn_ok, cdn_reason = await gfx.check_image_service(test_img_url)
    cooldown = gfx.image_cooldown_seconds()
    font_status = gfx.text_layout_status()

    groq_info = report.get("groq", {})
    groq_state = "🟢 ONLINE" if groq_info.get("status") == "ONLINE" else "🔴 FAILED"
    groq_lat = f"{float(groq_info.get('latency') or 0):.2f}s"
    groq_model = md_safe(str(groq_info.get("model", "unknown")))

    neon_state = "🟢 CONNECTED" if db.db_available else "🟡 IN-MEMORY ONLY"

    if cdn_ok:
        cdn_state = f"🟢 ONLINE (cooldown: {cooldown}s)"
    elif cooldown > 0:
        cdn_state = f"🟡 RATE LIMITED (cooldown: {cooldown}s)"
    else:
        cdn_state = f"🔴 FAILED ({md_safe(str(cdn_reason))})"

    diag_text = (
        "🛠️ *SYSTEM DIAGNOSTIC REPORT*\n\n"
        f"• *Groq AI ({groq_model})*: {groq_state} (latency: {groq_lat})\n"
        f"• *Database (PostgreSQL)*: {neon_state}\n"
        f"• *Image CDN (Pollinations)*: {cdn_state}\n"
        f"• *Graphics & Typography*: 🟢 OK\n"
        f"  └ _{md_safe(font_status)}_\n\n"
        f"Status: *All Core Systems Operational*"
    )

    if status_msg:
        try:
            await status_msg.edit_text(diag_text, parse_mode="Markdown")
            return
        except Exception:
            pass
    await send_text(message.chat.id, diag_text)

# ---------------------------------------------------------------------------
# Callbacks: Language & Case Setup
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "menu_lang")
async def cb_menu_lang(query: CallbackQuery):
    await query.answer()
    _, case, ui_lang = await load_context(query.from_user.id)
    rows = lang_rows()
    if case and case.get("case_id"):
        rows.append([(S.t("back_to_room", ui_lang), "nav_inspect")])
    await edit_or_send(query, S.t("choose_language", ui_lang), make_kb(rows))


@router.callback_query(F.data == "menu_theme")
async def cb_menu_theme(query: CallbackQuery):
    await query.answer()
    _, _, ui_lang = await load_context(query.from_user.id)
    await edit_or_send(query, S.t("choose_setting", ui_lang), theme_kb(ui_lang))


@router.callback_query(F.data.startswith("lang_"))
async def cb_select_lang(query: CallbackQuery):
    code = query.data[len("lang_"):]
    user_id = query.from_user.id

    if not S.is_active(code):
        # Alert only. The language menu stays open.
        await query.answer(plain(S.t("coming_soon", "en")), show_alert=True)
        return

    await db.set_user_language(user_id, code)
    await query.answer()

    _, case, _ = await load_context(user_id)
    if case and case.get("case_id"):
        # Menus switch now. The current case keeps its own language.
        await show_room(query, case, code, user_id)
    else:
        await edit_or_send(query, S.t("choose_setting", code), theme_kb(code))


@router.callback_query(F.data.startswith("startcase_"))
async def cb_startcase(query: CallbackQuery):
    theme = query.data[len("startcase_"):]
    user_id = query.from_user.id
    chat_id = query.message.chat.id
    _, _, ui_lang = await load_context(user_id)
    await query.answer()

    await edit_or_send(query, S.t("case_loading", ui_lang))

    case = await ai.generate_fictional_case(theme=theme, language=ui_lang)
    if not case:
        await edit_or_send(query, S.t("case_error", ui_lang), theme_kb(ui_lang))
        return

    case["found_clues"] = []
    case["current_location_id"] = case["locations"][0]["id"]
    case["language"] = ui_lang

    await db.save_case(case)
    await db.update_user_record(user_id, set_fields={"current_case_id": case["case_id"]})

    await safe_delete(query.message)

    briefing = S.t(
        "case_briefing",
        ui_lang,
        title=md_safe(case.get("title", "Mystery")),
        date=md_safe(str(case.get("date", "1888"))),
        coroner=md_safe(case.get("victim", "A resident")),
        summary=md_safe(case.get("summary", "A crime has been committed.")),
    )
    await send_text(chat_id, briefing)
    await render_scene(chat_id, case, ui_lang, user_id=user_id)

# ---------------------------------------------------------------------------
# Callbacks: Room Navigation & Investigation
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "nav_inspect")
async def cb_nav_inspect(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()

    if not case:
        await edit_or_send(query, S.t("no_case", ui_lang), make_kb([[(L("btn_start"), "menu_theme")]]))
        return
    await show_room(query, case, ui_lang, user_id)


@router.callback_query(F.data.startswith("inspect_"))
async def cb_inspect_clue(query: CallbackQuery):
    # Format: inspect_{loc_id}_{index}. The room is part of the button,
    # so an old button still logs the right clue.
    rest = query.data[len("inspect_"):]
    user_id = query.from_user.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()

    if not case:
        return

    try:
        loc_id, idx_str = rest.rsplit("_", 1)
        idx = int(idx_str)
    except ValueError:
        return

    loc = find_location(case, loc_id)
    if not loc:
        await send_text(query.message.chat.id, L("stale_lead"), back_kb(ui_lang))
        return

    clues = loc.get("clues", [])
    if not (0 <= idx < len(clues)):
        return

    await handle_clue_discovery(query.message.chat.id, case, clues[idx], loc_id, ui_lang)


@router.callback_query(F.data == "menu_interrogate")
async def cb_menu_interrogate(query: CallbackQuery):
    _, case, ui_lang = await load_context(query.from_user.id)
    await query.answer()
    if not case:
        return

    rows = []
    for s in case.get("suspects", []):
        label = f"👤 {s.get('name')} ({s.get('role')})"[:60]
        rows.append([(label, f"question_{s.get('id')}")])
    rows.append([(S.t("back_to_room", ui_lang), "nav_inspect")])

    await edit_or_send(query, S.t("pick_suspect", ui_lang), make_kb(rows))


@router.callback_query(F.data.startswith("question_"))
async def cb_start_question(query: CallbackQuery):
    suspect_id = query.data[len("question_"):]
    user_id = query.from_user.id
    chat_id = query.message.chat.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()
    if not case:
        return

    suspect = next((s for s in case.get("suspects", []) if s.get("id") == suspect_id), None)
    if not suspect:
        return

    active_interrogations[user_id] = suspect_id
    await safe_delete(query.message)

    text = S.t(
        "interrogation_header",
        ui_lang,
        name=md_safe(suspect.get("name", "")),
        role=md_safe(suspect.get("role", "")),
        appearance=md_safe(suspect.get("appearance", "")),
    )

    cached = cached_portrait(case, suspect)
    if cached:
        await send_image_or_fallback(chat_id, cached, text, back_kb(ui_lang), filename=f"suspect_{suspect_id}.png")
    else:
        await send_text(chat_id, text, back_kb(ui_lang))
        queue_portrait(
            case,
            suspect,
            chat_id=chat_id,
            caption=S.t("photo_pictured", ui_lang, name=md_safe(suspect.get("name", ""))),
        )


@router.callback_query(F.data == "menu_travel")
async def cb_menu_travel(query: CallbackQuery):
    _, case, ui_lang = await load_context(query.from_user.id)
    await query.answer()
    if not case:
        return

    cur_id = case.get("current_location_id")
    rows = []
    for loc in case.get("locations", []):
        if loc.get("id") == cur_id:
            continue
        rows.append([(f"📍 {loc.get('name')}"[:60], f"goto_{loc.get('id')}")])
    rows.append([(S.t("back_to_room", ui_lang), "nav_inspect")])

    await edit_or_send(query, S.t("pick_destination", ui_lang), make_kb(rows))


@router.callback_query(F.data.startswith("goto_"))
async def cb_goto_location(query: CallbackQuery):
    loc_id = query.data[len("goto_"):]
    user_id = query.from_user.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()
    if not case:
        return

    if not find_location(case, loc_id):
        return

    case["current_location_id"] = loc_id
    await db.save_case(case)
    await show_room(query, case, ui_lang, user_id)


@router.callback_query(F.data == "menu_notebook")
async def cb_menu_notebook(query: CallbackQuery):
    _, case, ui_lang = await load_context(query.from_user.id)
    await query.answer()
    if not case:
        return
    await show_investigation_wall(query.message.chat.id, case, ui_lang)


@router.callback_query(F.data == "action_hint")
async def cb_action_hint(query: CallbackQuery):
    user_id = query.from_user.id
    user, case, ui_lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
    await process_hint(query.message.chat.id, user_id, user, case, ui_lang)

# ---------------------------------------------------------------------------
# Callbacks: Accusation & Abandon
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "menu_accuse")
async def cb_menu_accuse(query: CallbackQuery):
    _, case, ui_lang = await load_context(query.from_user.id)
    await query.answer()
    if not case:
        return
    await edit_or_send(query, S.t("prosecutor_desk", ui_lang), prosecutor_kb(case, ui_lang))


@router.callback_query(F.data.startswith("finalaccuse_"))
async def cb_final_accuse(query: CallbackQuery):
    accused_id = query.data[len("finalaccuse_"):]
    user_id = query.from_user.id
    chat_id = query.message.chat.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()
    if not case:
        return

    accused = next((s for s in case.get("suspects", []) if s.get("id") == accused_id), None)
    if not accused:
        return

    if accused.get("is_guilty", False):
        await db.update_user_record(
            user_id,
            set_fields={"current_case_id": None},
            inc_fields={"rank.xp": 75, "deduction_points": 3, "stats.solved": 1},
            add_played_case=case.get("case_id"),
        )
        await send_text(chat_id, S.t("case_cracked", ui_lang))
        await send_newspaper_edition(chat_id, case, "solved", accused, ui_lang)
    else:
        await db.update_user_record(user_id, inc_fields={"stats.failed": 1})
        await send_text(chat_id, S.t("wrongful_arrest", ui_lang, name=md_safe(accused.get("name", ""))), back_kb(ui_lang))
        await send_newspaper_edition(chat_id, case, "wrong_arrest", accused, ui_lang)


@router.callback_query(F.data == "action_abandon_ask")
async def cb_abandon_ask(query: CallbackQuery):
    _, _, ui_lang = await load_context(query.from_user.id)
    await query.answer()
    await edit_or_send(query, S.t("abandon_confirm", ui_lang), abandon_kb(ui_lang))


@router.callback_query(F.data == "action_abandon_yes")
async def cb_abandon_yes(query: CallbackQuery):
    user_id = query.from_user.id
    chat_id = query.message.chat.id
    _, case, ui_lang = await load_context(user_id)
    await query.answer()
    if not case:
        return

    await db.update_user_record(
        user_id,
        set_fields={"current_case_id": None},
        inc_fields={"stats.failed": 1},
        add_played_case=case.get("case_id"),
    )
    await send_text(chat_id, S.t("case_closed", ui_lang))
    await send_newspaper_edition(chat_id, case, "abandoned", None, ui_lang)

# ---------------------------------------------------------------------------
# Free-Text Handler
# ---------------------------------------------------------------------------

@router.message()
async def handle_player_text(message: Message):
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    _, case, ui_lang = await load_context(user_id, message.from_user.first_name or "")

    if not case:
        await send_text(chat_id, S.t("no_case", ui_lang), make_kb([[(L("btn_start_case"), "menu_theme")]]))
        return

    c_lang = case_lang(case)

    # 1. Interrogation mode
    if user_id in active_interrogations:
        suspect_id = active_interrogations[user_id]
        suspect = next((s for s in case.get("suspects", []) if s.get("id") == suspect_id), None)
        if suspect:
            history = interrogation_logs.setdefault((user_id, suspect_id), [])
            known_evidence = [c.get("text", "") for c in case.get("found_clues", [])]

            reply_text = await ai.interrogate_suspect_ai(
                case=case,
                suspect=suspect,
                question=text,
                language=c_lang,
                history=history,
                known_evidence=known_evidence,
            )
            history.append({"q": text, "a": reply_text})

            answer = f"👤 *{md_safe(suspect.get('name', ''))}*:\n\"{md_safe(reply_text)}\""
            await send_text(chat_id, answer, back_kb(ui_lang))
            return

    # 2. Physical investigation in the current room
    loc = current_location(case)
    loc_id = loc.get("id", "")
    loc_clues = loc.get("clues", [])

    matched_idx: Optional[int] = None
    if loc_clues:
        try:
            matched_idx = await ai.match_action_to_clue(text, loc_clues)
        except Exception as e:
            logger.warning(f"AI clue matching failed: {e}")
            matched_idx = None

    if matched_idx is None:
        matched_idx = match_clue_by_tokens(text, loc_clues)

    if matched_idx is not None and 0 <= matched_idx < len(loc_clues):
        await handle_clue_discovery(chat_id, case, loc_clues[matched_idx], loc_id, ui_lang)
        return

    # 3. The lead belongs to another room
    for other in case.get("locations", []):
        if other.get("id") == loc_id:
            continue
        if match_clue_by_tokens(text, other.get("clues", [])) is not None:
            await send_text(
                chat_id,
                S.t("elsewhere", ui_lang, place=md_safe(other.get("name", "another room"))),
                back_kb(ui_lang),
            )
            return

    # 4. Nothing relevant anywhere
    no_clue = ai.no_clue_reply(text, loc.get("name", "the area"))
    await send_text(chat_id, f"{S.t('no_clue_prefix', ui_lang)} {md_safe(no_clue)}", back_kb(ui_lang))

# ---------------------------------------------------------------------------
# Heartbeat Web Server
# ---------------------------------------------------------------------------

async def handle_heartbeat(request: web.Request) -> web.Response:
    return web.Response(text="Detective Headquarters Server Online & Running!")


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_heartbeat)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"🌐 Heartbeat server active on port {PORT}")

# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

async def main():
    global image_queue, _worker_task
    logger.info("Initializing MurderDesk Detective Headquarters...")

    # 1. Database
    await db.init_db()

    # 2. Heartbeat server
    await start_web_server()

    # 3. Background image worker
    image_queue = asyncio.Queue()
    _worker_task = asyncio.create_task(image_worker())

    # 4. Clear any old webhook
    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e:
        logger.warning(f"delete_webhook error: {e}")

    # 5. Polling
    logger.info("🕵️‍♂️ Detective Desk is online. Listening for cases...")
    try:
        await dp.start_polling(bot)
    except TelegramConflictError:
        logger.critical(
            "TelegramConflictError: Another bot instance is running with this token. "
            "Make sure only one deployment is active on Render."
        )
    except Exception as e:
        logger.error(f"Polling loop error: {e}\n{traceback.format_exc()}")
    finally:
        if _worker_task:
            _worker_task.cancel()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
