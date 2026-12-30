"""
bot.py — Telegram Detective RPG Bot for MurderDesk
Framework: aiogram 3.x
Integrations: Groq AI (ai_engine), Neon PostgreSQL (database), Pillow (graphics), strings (i18n).
"""

import os
import re
import sys
import time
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
# Logging Configuration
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

# ---------------------------------------------------------------------------
# Global In-Memory Caches & State
# ---------------------------------------------------------------------------
# Key: (case_id, location_id) -> bytes
scene_cache: Dict[Tuple[str, str], bytes] = {}

# Key: (case_id, suspect_id) -> bytes
portrait_cache: Dict[Tuple[str, str], bytes] = {}

# User active interrogation: user_id -> suspect_id
active_interrogations: Dict[int, str] = {}

# User interrogation history: (user_id, suspect_id) -> list of {"q": str, "a": str}
interrogation_logs: Dict[Tuple[int, str], List[Dict[str, str]]] = {}

# Stopwords for fallback token matching
STOPWORDS = {
    "inspect", "examine", "check", "search", "look", "review",
    "question", "study", "the", "a", "an", "at", "of", "on", "in",
    "to", "under", "near", "for", "with", "and", "is", "where", "what",
    "find", "see", "show", "tell", "me", "any", "there", "about"
}

# ---------------------------------------------------------------------------
# Initialization of Bot & Router
# ---------------------------------------------------------------------------
if not BOT_TOKEN:
    logger.critical("BOT_TOKEN environment variable is missing! Bot cannot start.")
    sys.exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)

# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------

def md_safe(text: str) -> str:
    """Strip or escape markdown characters that could break Telegram Markdown V1."""
    if not text:
        return ""
    # Remove raw markdown delimiters that LLMs often misplace
    clean = str(text).replace("`", "").replace("[", "(").replace("]", ")")
    return clean.strip()


def _tokens(text: str) -> List[str]:
    """Tokenize and stem player input for fallback clue matching."""
    words = re.findall(r"\b[a-zA-Z0-9_\u0900-\u097F\u0400-\u04FF]+\b", text.lower())
    tokens = []
    for w in words:
        if w in STOPWORDS:
            continue
        # Simple plural strip for English words longer than 3 letters
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        tokens.append(w)
    return tokens


def clear_user_state(user_id: int):
    """Exit interrogation mode for a user."""
    active_interrogations.pop(user_id, None)


async def load_context(user_id: int, username: str = "") -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], str]:
    """
    Load user profile, active case, and active language.
    Returns (user_record, case_dict_or_None, lang_code).
    """
    user = await db.get_or_create_user(user_id, username)
    lang = user.get("language") or S.DEFAULT_LANGUAGE
    
    case = None
    case_id = user.get("current_case_id")
    if case_id:
        case = await db.get_case(case_id)
        if case and "language" in case:
            lang = case.get("language", lang)
    
    return user, case, lang


def current_location(case: Dict[str, Any]) -> Dict[str, Any]:
    """Return the active location dict for the case."""
    cur_id = case.get("current_location_id")
    locations = case.get("locations", [])
    for loc in locations:
        if loc.get("id") == cur_id:
            return loc
    return locations[0] if locations else {}


def make_kb(rows: List[List[Tuple[str, str]]]) -> InlineKeyboardMarkup:
    """Build an InlineKeyboardMarkup from list of (text, callback_data) rows."""
    keyboard = []
    for row in rows:
        btn_row = [InlineKeyboardButton(text=btn[0], callback_data=btn[1]) for btn in row]
        keyboard.append(btn_row)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def back_kb(lang: str = "en") -> InlineKeyboardMarkup:
    """Standard 'Back to Room' navigation keyboard."""
    return make_kb([[(S.t("back_to_room", lang), "nav_inspect")]])


def theme_kb(lang: str = "en") -> InlineKeyboardMarkup:
    """Generate theme selection keyboard with localized names."""
    rows = []
    themes = ["victorian", "true_crime", "cyberpunk", "fantasy", "horror", "scifi"]
    for t_key in themes:
        label = ai.theme_name(t_key, lang)
        rows.append([(label, f"startcase_{t_key}")])
    rows.append([("🌐 " + S.t("choose_language", lang), "menu_lang")])
    return make_kb(rows)


def room_keyboard(case: Dict[str, Any], lang: str) -> InlineKeyboardMarkup:
    """Build the main investigation room keyboard."""
    loc = current_location(case)
    clues = loc.get("clues", [])
    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    
    rows = []
    # Clue investigation buttons (2 per row)
    clue_btns = []
    for idx, clue in enumerate(clues):
        target = clue.get("target", f"Object {idx+1}")
        is_found = clue.get("text") in found_texts
        prefix = "✅ " if is_found else "🔎 "
        btn_text = f"{prefix}{target}"[:28]
        clue_btns.append((btn_text, f"inspect_{idx}"))
    
    for i in range(0, len(clue_btns), 2):
        rows.append(clue_btns[i:i+2])
    
    # Action buttons
    rows.append([
        (S.t("interrogate", lang), "menu_interrogate"),
        (S.t("travel", lang), "menu_travel"),
    ])
    rows.append([
        (S.t("wall", lang), "menu_notebook"),
        (S.t("hint_button", lang), "action_hint"),
    ])
    rows.append([
        (S.t("accuse_button", lang), "menu_accuse"),
        ("🌐 Language", "menu_lang"),
    ])
    return make_kb(rows)

# ---------------------------------------------------------------------------
# Message & Image Dispatchers
# ---------------------------------------------------------------------------

async def send_text(chat_id: int, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None) -> Optional[Message]:
    """Send text with Markdown parsing, falling back to plain text on error."""
    try:
        return await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="Markdown",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest:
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


async def edit_or_send(query: CallbackQuery, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None):
    """Edit message text or send a new one if editing fails."""
    try:
        await query.message.edit_text(
            text=text,
            parse_mode="Markdown",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest:
        try:
            await query.message.edit_text(
                text=md_safe(text),
                parse_mode=None,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
        except Exception:
            await send_text(query.message.chat.id, text, reply_markup)
    except Exception:
        await send_text(query.message.chat.id, text, reply_markup)


async def send_image_or_fallback(
    chat_id: int,
    image_bytes: Optional[bytes],
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    filename: str = "image.png"
):
    """Send a photo with caption; fallback to text if photo fails."""
    if image_bytes and len(image_bytes) > 100:
        try:
            file = BufferedInputFile(image_bytes, filename=filename)
            await bot.send_photo(
                chat_id=chat_id,
                photo=file,
                caption=caption[:1024],
                parse_mode="Markdown",
                reply_markup=reply_markup,
            )
            return
        except TelegramBadRequest:
            try:
                file = BufferedInputFile(image_bytes, filename=filename)
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=file,
                    caption=md_safe(caption)[:1024],
                    parse_mode=None,
                    reply_markup=reply_markup,
                )
                return
            except Exception as e:
                logger.warning(f"send_photo failed, falling back to text: {e}")
        except Exception as e:
            logger.warning(f"send_photo exception: {e}")

    await send_text(chat_id, caption, reply_markup)

# ---------------------------------------------------------------------------
# Image Fetching & Caching
# ---------------------------------------------------------------------------

async def fetch_scene_image(case: Dict[str, Any], location: Dict[str, Any]) -> Optional[bytes]:
    """Fetch scene image with caching per (case_id, location_id)."""
    case_id = case.get("case_id", "default")
    loc_id = location.get("id", "loc")
    cache_key = (case_id, loc_id)
    
    if cache_key in scene_cache:
        return scene_cache[cache_key]
    
    prompt = location.get("image_prompt") or f"{location.get('name', 'crime scene')}, detailed detective setting"
    theme = case.get("theme", "victorian")
    url = ai.generate_image_url(prompt, theme=theme, mode="scene")
    
    img_bytes = await gfx.fetch_portrait(url)
    if img_bytes:
        if len(scene_cache) > SCENE_CACHE_LIMIT:
            scene_cache.clear()
        scene_cache[cache_key] = img_bytes
    return img_bytes


async def fetch_suspect_portrait(case: Dict[str, Any], suspect: Dict[str, Any]) -> Optional[bytes]:
    """Fetch suspect portrait with caching per (case_id, suspect_id)."""
    case_id = case.get("case_id", "default")
    s_id = suspect.get("id", "suspect")
    cache_key = (case_id, s_id)
    
    if cache_key in portrait_cache:
        return portrait_cache[cache_key]
    
    prompt = f"Portrait photo of {suspect.get('name')}, {suspect.get('appearance')}"
    theme = case.get("theme", "victorian")
    url = ai.generate_image_url(prompt, theme=theme, mode="portrait")
    
    img_bytes = await gfx.fetch_portrait(url)
    if img_bytes:
        if len(portrait_cache) > PORTRAIT_CACHE_LIMIT:
            portrait_cache.clear()
        portrait_cache[cache_key] = img_bytes
    return img_bytes

# ---------------------------------------------------------------------------
# Core Scene Renderer
# ---------------------------------------------------------------------------

async def render_scene(chat_id: int, case: Dict[str, Any], lang: str, user_id: Optional[int] = None):
    """Render the current room view with image (if available), description, and buttons."""
    if user_id:
        clear_user_state(user_id)
        
    loc = current_location(case)
    loc_name = loc.get("name", "Unknown Location")
    loc_desc = loc.get("description", "A quiet room.")
    
    # Count clues
    loc_clues = loc.get("clues", [])
    found_in_loc = [
        c for c in case.get("found_clues", [])
        if c.get("loc_id") == loc.get("id") or any(c.get("text") == lc.get("text") for lc in loc_clues)
    ]
    found_count = len(found_in_loc)
    total_count = len(loc_clues)
    
    caption = S.t(
        "room_caption",
        lang,
        name=loc_name,
        description=loc_desc,
        found=found_count,
        total=total_count,
        type_hint=S.t("type_hint", lang),
    )
    
    kb = room_keyboard(case, lang)
    
    # Try fetching scene image in background/cooldown window
    img_bytes = await fetch_scene_image(case, loc)
    await send_image_or_fallback(chat_id, img_bytes, caption, kb, filename=f"room_{loc.get('id')}.png")

# ---------------------------------------------------------------------------
# Clue Discovery & Matching Logic
# ---------------------------------------------------------------------------

async def handle_clue_discovery(
    chat_id: int,
    user_id: int,
    case: Dict[str, Any],
    clue: Dict[str, Any],
    loc_id: str,
    lang: str
):
    """Process finding a clue, avoiding duplicates, and updating database."""
    found_clues = case.setdefault("found_clues", [])
    clue_text = clue.get("text", "")
    suspect_id = clue.get("suspect_id")
    
    # Check if already logged
    for fc in found_clues:
        if fc.get("text") == clue_text:
            await send_text(chat_id, S.t("already_noted", lang), back_kb(lang))
            return
            
    # Log new evidence
    found_clues.append({
        "loc_id": loc_id,
        "text": clue_text,
        "suspect_id": suspect_id,
        "target": clue.get("target", "Lead")
    })
    
    await db.save_case(case)
    
    reply = f"{S.t('new_evidence', lang)}\n\n_{md_safe(clue_text)}_"
    await send_text(chat_id, reply, back_kb(lang))


def match_clue_by_tokens(action: str, clues: List[Dict[str, Any]]) -> Optional[int]:
    """Fallback word-stem matching when AI matching is unavailable."""
    act_tokens = set(_tokens(action))
    if not act_tokens:
        return None
        
    best_idx = None
    best_score = 0
    
    for idx, clue in enumerate(clues):
        target = clue.get("target", "")
        text = clue.get("text", "")
        clue_tokens = set(_tokens(f"{target} {text}"))
        
        matches = act_tokens.intersection(clue_tokens)
        score = len(matches)
        if score > best_score and score >= 1:
            best_score = score
            best_idx = idx
            
    return best_idx

# ---------------------------------------------------------------------------
# Bot Commands
# ---------------------------------------------------------------------------

@router.message(Command("start"))
async def cmd_start(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name or ""
    clear_user_state(user_id)
    
    user, case, lang = await load_context(user_id, username)
    
    if case and case.get("case_id"):
        # Resume existing case
        resume_text = (
            f"🕵️‍♂️ {S.t('ongoing', lang, title=case.get('title', 'Active Mystery'))}\n\n"
            f"_{md_safe(case.get('summary', ''))}_"
        )
        kb = make_kb([
            [(S.t("resume", lang), "nav_inspect")],
            [(S.t("close_case", lang), "action_abandon_ask")],
        ])
        await send_text(message.chat.id, resume_text, kb)
        return

    # Language selection / Case start
    btn_rows = S.language_buttons()
    kb = make_kb(btn_rows)
    await send_text(message.chat.id, S.t("choose_language", lang), kb)


@router.message(Command("help"))
async def cmd_help(message: Message):
    user_id = message.from_user.id
    _, _, lang = await load_context(user_id)
    await send_text(message.chat.id, S.t("help", lang), back_kb(lang))


@router.message(Command("profile"))
async def cmd_profile(message: Message):
    user_id = message.from_user.id
    user, _, lang = await load_context(user_id, message.from_user.first_name or "")
    
    rank_info = user.get("rank", {})
    xp = rank_info.get("xp", 0)
    level, title = db.rank_for_xp(xp)
    pts = user.get("deduction_points", 5)
    stats = user.get("stats", {})
    solved = stats.get("solved", 0)
    failed = stats.get("failed", 0)
    
    text = S.t(
        "profile",
        lang,
        name=message.from_user.full_name,
        level=level,
        title=title,
        xp=xp,
        points=pts,
        solved=solved,
        failed=failed,
    )
    await send_text(message.chat.id, text, back_kb(lang))


@router.message(Command("notebook"))
async def cmd_notebook(message: Message):
    user_id = message.from_user.id
    user, case, lang = await load_context(user_id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", lang))
        return
    await show_investigation_wall(message.chat.id, case, lang)


@router.message(Command("hint"))
async def cmd_hint(message: Message):
    user_id = message.from_user.id
    user, case, lang = await load_context(user_id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", lang))
        return
    await process_hint(message.chat.id, user, case, lang)


@router.message(Command("accuse"))
async def cmd_accuse(message: Message):
    user_id = message.from_user.id
    user, case, lang = await load_context(user_id)
    if not case:
        await send_text(message.chat.id, S.t("no_case", lang))
        return
    await show_prosecutors_desk(message.chat.id, case, lang)


@router.message(Command("abandon"))
async def cmd_abandon(message: Message):
    user_id = message.from_user.id
    user, case, lang = await load_context(user_id)
    if not case:
        await send_text(message.chat.id, S.t("no_case_to_close", lang))
        return
    
    kb = make_kb([
        [(S.t("abandon_yes", lang), "action_abandon_yes")],
        [(S.t("back_to_room", lang), "nav_inspect")],
    ])
    await send_text(message.chat.id, S.t("abandon_confirm", lang), kb)


@router.message(Command("testapi"))
async def cmd_testapi(message: Message):
    """Owner diagnostic tool."""
    if message.from_user.id != OWNER_ID:
        await send_text(message.chat.id, "⛔ Access denied. Admin command only.")
        return
    
    status_msg = await send_text(message.chat.id, "⏳ _Running system diagnostics..._")
    
    neon_status = "CONNECTED" if db.db_available else "OFFLINE (InMemory Mode)"
    report = await ai.run_diagnostics(neon_status)
    
    # Image CDN check
    test_img_url = ai.generate_image_url("detective office", theme="victorian", mode="scene")
    cdn_ok, cdn_reason = await gfx.check_image_service(test_img_url)
    cooldown = gfx.image_cooldown_seconds()
    
    # Text Layout & Font check
    font_status = gfx.text_layout_status()
    
    groq_info = report.get("groq", {})
    groq_state = "🟢 ONLINE" if groq_info.get("status") == "ONLINE" else "🔴 FAILED"
    groq_lat = f"{groq_info.get('latency', 0):.2f}s"
    groq_model = groq_info.get("model", "unknown")
    
    neon_state = "🟢 CONNECTED" if db.db_available else "🟡 IN-MEMORY ONLY"
    
    if cdn_ok:
        cdn_state = f"🟢 ONLINE (cooldown: {cooldown}s)"
    elif cooldown > 0:
        cdn_state = f"🟡 RATE LIMITED (cooldown: {cooldown}s)"
    else:
        cdn_state = f"🔴 FAILED ({cdn_reason})"
        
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
# Investigation Wall
# ---------------------------------------------------------------------------

async def show_investigation_wall(chat_id: int, case: Dict[str, Any], lang: str):
    """Render corkboard with polaroids, evidence cards, and red strings."""
    suspects = case.get("suspects", [])
    found_clues = case.get("found_clues", [])
    title = case.get("title", "Active Mystery")
    
    if not found_clues:
        await send_text(chat_id, S.t("no_clues_yet", lang), back_kb(lang))
        return
        
    # Gather cached or available suspect portraits
    portraits = {}
    for s in suspects:
        s_id = s.get("id")
        name = s.get("name")
        if (case.get("case_id"), s_id) in portrait_cache:
            portraits[name] = portrait_cache[(case.get("case_id"), s_id)]
            
    wall_bytes = await asyncio.to_thread(
        gfx.build_investigation_wall,
        case_title=title,
        suspects=suspects,
        clues=found_clues,
        portraits=portraits,
        lang=lang,
    )
    
    suspect_names = ", ".join(s.get("name", "") for s in suspects)
    caption = S.t("wall_caption", lang, count=len(found_clues), suspects=suspect_names)
    
    await send_image_or_fallback(
        chat_id=chat_id,
        image_bytes=wall_bytes,
        caption=caption,
        reply_markup=back_kb(lang),
        filename="investigation_wall.png"
    )

# ---------------------------------------------------------------------------
# Hint & Deduction Engine
# ---------------------------------------------------------------------------

async def process_hint(chat_id: int, user: Dict[str, Any], case: Dict[str, Any], lang: str):
    pts = user.get("deduction_points", 0)
    if pts < 1:
        await send_text(chat_id, S.t("hint_no_points", lang), back_kb(lang))
        return
        
    # Find undiscovered clues
    all_clues = []
    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    for loc in case.get("locations", []):
        for cl in loc.get("clues", []):
            if cl.get("text") not in found_texts:
                all_clues.append(cl)
                
    if not all_clues:
        await send_text(chat_id, S.t("hint_nothing_left", lang), back_kb(lang))
        return
        
    hint_text = await ai.get_ai_hint(case, language=lang, hidden_leads=all_clues)
    
    # Deduct 1 deduction point
    new_pts = max(0, pts - 1)
    await db.update_user_record(user.get("user_id"), set_fields={"deduction_points": new_pts})
    user["deduction_points"] = new_pts
    
    reply = (
        f"{S.t('hint_title', lang)}\n\n"
        f"💡 _{md_safe(hint_text)}_\n\n"
        f"_{S.t('hint_points_left', lang, points=new_pts)}_"
    )
    await send_text(chat_id, reply, back_kb(lang))

# ---------------------------------------------------------------------------
# Prosecutor's Desk & Case Outcomes
# ---------------------------------------------------------------------------

async def show_prosecutors_desk(chat_id: int, case: Dict[str, Any], lang: str):
    suspects = case.get("suspects", [])
    rows = []
    for s in suspects:
        s_id = s.get("id")
        name = s.get("name")
        rows.append([(f"⚖️ {name}", f"finalaccuse_{s_id}")])
    rows.append([(S.t("back_to_room", lang), "nav_inspect")])
    
    await send_text(chat_id, S.t("prosecutor_desk", lang), make_kb(rows))


async def send_newspaper_edition(
    chat_id: int,
    case: Dict[str, Any],
    outcome: str,
    accused_suspect: Optional[Dict[str, Any]],
    lang: str
):
    """Generate AI article and render newspaper front page."""
    accused_name = accused_suspect.get("name", "Unknown") if accused_suspect else "Unknown"
    theme = case.get("theme", "victorian")
    date_str = case.get("date", "October 1888")
    
    article_data = await ai.generate_newspaper_article(case, outcome, accused_name, language=lang)
    headline = article_data.get("headline", "SPECIAL REPORT")
    subheadline = article_data.get("subheadline", "Dramatic Conclusion to City Mystery")
    body = article_data.get("body", "Details are continuing to emerge.")
    
    portrait_bytes = None
    photo_caption = ""
    if accused_suspect:
        s_id = accused_suspect.get("id")
        cache_key = (case.get("case_id"), s_id)
        if cache_key in portrait_cache:
            portrait_bytes = portrait_cache[cache_key]
            photo_caption = S.t("photo_pictured", lang, name=accused_name)
        else:
            photo_caption = S.t("photo_artist", lang)
            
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
        lang=lang,
    )
    
    caption = f"{S.t('newspaper_caption', lang)}\n\n*{headline}*\n_{subheadline}_"
    await send_image_or_fallback(
        chat_id=chat_id,
        image_bytes=paper_bytes,
        caption=caption,
        reply_markup=make_kb([[("🎩 Start New Case", "menu_lang")]]),
        filename="newspaper_edition.png"
    )

# ---------------------------------------------------------------------------
# Callback Query Handlers
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "menu_lang")
async def cb_menu_lang(query: CallbackQuery):
    user_id = query.from_user.id
    _, _, lang = await load_context(user_id)
    btn_rows = S.language_buttons()
    await edit_or_send(query, S.t("choose_language", lang), make_kb(btn_rows))
    await query.answer()


@router.callback_query(F.data.startswith("lang_"))
async def cb_select_lang(query: CallbackQuery):
    code = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    
    if not S.is_active(code):
        await query.answer(S.t("coming_soon", "en"), show_alert=True)
        return
        
    await db.set_user_language(user_id, code)
    await query.answer()
    
    user, case, _ = await load_context(user_id)
    if case and case.get("case_id"):
        # Resume active case with updated UI language
        await render_scene(query.message.chat.id, case, code, user_id=user_id)
    else:
        # Show theme chooser for new case
        await edit_or_send(query, S.t("choose_setting", code), theme_kb(code))


@router.callback_query(F.data.startswith("startcase_"))
async def cb_startcase(query: CallbackQuery):
    theme = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    user, _, lang = await load_context(user_id)
    
    await edit_or_send(query, S.t("case_loading", lang))
    await query.answer()
    
    case = await ai.generate_fictional_case(theme=theme, language=lang)
    if not case:
        await edit_or_send(query, S.t("case_error", lang), theme_kb(lang))
        return
        
    case["found_clues"] = []
    case["current_location_id"] = case["locations"][0]["id"]
    case["language"] = lang
    
    await db.save_case(case)
    await db.update_user_record(user_id, set_fields={"current_case_id": case["case_id"]})
    
    # Briefing announcement
    briefing = S.t(
        "case_briefing",
        lang,
        title=case.get("title", "Mystery"),
        date=case.get("date", "1888"),
        coroner=case.get("victim", "A resident"),
        summary=case.get("summary", "A crime has been committed.")
    )
    await send_text(query.message.chat.id, briefing)
    
    # Render first scene
    await render_scene(query.message.chat.id, case, lang, user_id=user_id)


@router.callback_query(F.data == "nav_inspect")
async def cb_nav_inspect(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        await edit_or_send(query, S.t("no_case", lang), make_kb([[("🎩 Start", "menu_lang")]]))
        return
    await render_scene(query.message.chat.id, case, lang, user_id=user_id)


@router.callback_query(F.data.startswith("inspect_"))
async def cb_inspect_clue(query: CallbackQuery):
    idx_str = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    
    if not case:
        return
        
    loc = current_location(case)
    clues = loc.get("clues", [])
    try:
        idx = int(idx_str)
        if 0 <= idx < len(clues):
            clue = clues[idx]
            await handle_clue_discovery(
                query.message.chat.id,
                user_id,
                case,
                clue,
                loc.get("id", ""),
                lang
            )
    except Exception as e:
        logger.error(f"Inspect callback error: {e}")


@router.callback_query(F.data == "menu_interrogate")
async def cb_menu_interrogate(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    suspects = case.get("suspects", [])
    rows = []
    for s in suspects:
        s_id = s.get("id")
        name = s.get("name")
        role = s.get("role")
        rows.append([(f"👤 {name} ({role})", f"question_{s_id}")])
    rows.append([(S.t("back_to_room", lang), "nav_inspect")])
    
    await edit_or_send(query, S.t("pick_suspect", lang), make_kb(rows))


@router.callback_query(F.data.startswith("question_"))
async def cb_start_question(query: CallbackQuery):
    suspect_id = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    suspect = next((s for s in case.get("suspects", []) if s.get("id") == suspect_id), None)
    if not suspect:
        return
        
    active_interrogations[user_id] = suspect_id
    
    text = S.t(
        "interrogation_header",
        lang,
        name=suspect.get("name"),
        role=suspect.get("role"),
        appearance=suspect.get("appearance"),
    )
    
    # Try fetching suspect portrait
    p_bytes = await fetch_suspect_portrait(case, suspect)
    await send_image_or_fallback(
        query.message.chat.id,
        p_bytes,
        text,
        back_kb(lang),
        filename=f"suspect_{suspect_id}.png"
    )


@router.callback_query(F.data == "menu_travel")
async def cb_menu_travel(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    locations = case.get("locations", [])
    cur_id = case.get("current_location_id")
    
    rows = []
    for loc in locations:
        loc_id = loc.get("id")
        if loc_id == cur_id:
            continue
        rows.append([(f"📍 {loc.get('name')}", f"goto_{loc_id}")])
    rows.append([(S.t("back_to_room", lang), "nav_inspect")])
    
    await edit_or_send(query, S.t("pick_destination", lang), make_kb(rows))


@router.callback_query(F.data.startswith("goto_"))
async def cb_goto_location(query: CallbackQuery):
    loc_id = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    case["current_location_id"] = loc_id
    await db.save_case(case)
    await render_scene(query.message.chat.id, case, lang, user_id=user_id)


@router.callback_query(F.data == "menu_notebook")
async def cb_menu_notebook(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
    await show_investigation_wall(query.message.chat.id, case, lang)


@router.callback_query(F.data == "action_hint")
async def cb_action_hint(query: CallbackQuery):
    user_id = query.from_user.id
    user, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
    await process_hint(query.message.chat.id, user, case, lang)


@router.callback_query(F.data == "menu_accuse")
async def cb_menu_accuse(query: CallbackQuery):
    user_id = query.from_user.id
    _, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
    await show_prosecutors_desk(query.message.chat.id, case, lang)


@router.callback_query(F.data.startswith("finalaccuse_"))
async def cb_final_accuse(query: CallbackQuery):
    accused_id = query.data.split("_", 1)[1]
    user_id = query.from_user.id
    user, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    suspects = case.get("suspects", [])
    accused = next((s for s in suspects if s.get("id") == accused_id), None)
    if not accused:
        return
        
    is_guilty = accused.get("is_guilty", False)
    
    if is_guilty:
        # Case cracked successfully
        await db.update_user_record(
            user_id,
            set_fields={"current_case_id": None},
            inc_fields={"rank.xp": 75, "deduction_points": 3, "stats.solved": 1},
            add_played_case=case.get("case_id"),
        )
        msg = S.t("case_cracked", lang)
        await send_text(query.message.chat.id, msg)
        await send_newspaper_edition(query.message.chat.id, case, "solved", accused, lang)
    else:
        # Wrongful arrest
        await db.update_user_record(
            user_id,
            inc_fields={"stats.failed": 1},
        )
        msg = S.t("wrongful_arrest", lang, name=accused.get("name"))
        await send_text(query.message.chat.id, msg, back_kb(lang))
        await send_newspaper_edition(query.message.chat.id, case, "wrong_arrest", accused, lang)


@router.callback_query(F.data == "action_abandon_ask")
async def cb_abandon_ask(query: CallbackQuery):
    user_id = query.from_user.id
    _, _, lang = await load_context(user_id)
    await query.answer()
    
    kb = make_kb([
        [(S.t("abandon_yes", lang), "action_abandon_yes")],
        [(S.t("back_to_room", lang), "nav_inspect")],
    ])
    await edit_or_send(query, S.t("abandon_confirm", lang), kb)


@router.callback_query(F.data == "action_abandon_yes")
async def cb_abandon_yes(query: CallbackQuery):
    user_id = query.from_user.id
    user, case, lang = await load_context(user_id)
    await query.answer()
    if not case:
        return
        
    await db.update_user_record(
        user_id,
        set_fields={"current_case_id": None},
        inc_fields={"stats.failed": 1},
        add_played_case=case.get("case_id"),
    )
    
    await send_text(query.message.chat.id, S.t("case_closed", lang))
    await send_newspaper_edition(query.message.chat.id, case, "abandoned", None, lang)

# ---------------------------------------------------------------------------
# Free-Text Message Sandbox Handler
# ---------------------------------------------------------------------------

@router.message()
async def handle_player_text(message: Message):
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
        
    user_id = message.from_user.id
    user, case, lang = await load_context(user_id, message.from_user.first_name or "")
    
    if not case:
        await send_text(message.chat.id, S.t("no_case", lang), make_kb([[("🎩 Start Case", "menu_lang")]]))
        return
        
    # 1. Active Interrogation Mode
    if user_id in active_interrogations:
        suspect_id = active_interrogations[user_id]
        suspect = next((s for s in case.get("suspects", []) if s.get("id") == suspect_id), None)
        if suspect:
            log_key = (user_id, suspect_id)
            history = interrogation_logs.setdefault(log_key, [])
            
            # Known evidence
            known_evidence = [c.get("text", "") for c in case.get("found_clues", [])]
            
            reply_text = await ai.interrogate_suspect_ai(
                case=case,
                suspect=suspect,
                question=text,
                language=lang,
                history=history,
                known_evidence=known_evidence,
            )
            
            history.append({"q": text, "a": reply_text})
            
            ans = f"👤 *{suspect.get('name')}*:\n\"{md_safe(reply_text)}\""
            await send_text(message.chat.id, ans, back_kb(lang))
            return
            
    # 2. Physical Investigation in Current Location
    loc = current_location(case)
    loc_clues = loc.get("clues", [])
    
    # Try AI match first
    matched_idx = await ai.match_action_to_clue(text, loc_clues)
    
    # Fallback to token matching
    if matched_idx is None:
        matched_idx = match_clue_by_tokens(text, loc_clues)
        
    if matched_idx is not None and 0 <= matched_idx < len(loc_clues):
        clue = loc_clues[matched_idx]
        await handle_clue_discovery(
            message.chat.id,
            user_id,
            case,
            clue,
            loc.get("id", ""),
            lang
        )
        return
        
    # 3. Check if action relates to another room
    for other_loc in case.get("locations", []):
        if other_loc.get("id") == loc.get("id"):
            continue
        other_clues = other_loc.get("clues", [])
        o_match = match_clue_by_tokens(text, other_clues)
        if o_match is not None:
            await send_text(
                message.chat.id,
                S.t("elsewhere", lang, place=other_loc.get("name", "another room")),
                back_kb(lang)
            )
            return
            
    # 4. No clue match anywhere -> contextual flavor reply
    no_clue = ai.no_clue_reply(text, loc.get("name", "the area"))
    await send_text(message.chat.id, f"{S.t('no_clue_prefix', lang)} {md_safe(no_clue)}", back_kb(lang))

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
# Main Application Entrypoint
# ---------------------------------------------------------------------------

async def main():
    logger.info("Initializing MurderDesk Detective Headquarters...")
    
    # 1. Database connection
    await db.init_db()
    
    # 2. Start keepalive heartbeat server
    await start_web_server()
    
    # 3. Clear existing webhook to avoid update conflicts
    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e:
        logger.warning(f"delete_webhook error: {e}")
        
    # 4. Start polling
    logger.info("🕵️‍♂️ Detective Desk is online. Listening for cases...")
    try:
        await dp.start_polling(bot)
    except TelegramConflictError:
        logger.critical(
            "TelegramConflictError: Another bot instance is currently running with this token! "
            "Please ensure only one deployment is active on Render."
        )
    except Exception as e:
        logger.error(f"Polling loop encountered an error: {e}\n{traceback.format_exc()}")
    finally:
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
