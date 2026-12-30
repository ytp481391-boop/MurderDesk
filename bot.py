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

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

OWNER_ID = int(os.getenv("OWNER_ID", "8616399296"))
NEWSPAPER_MASTHEAD = "The Daily Call"   # used only as a text fallback; pictures use the theme's masthead
PORTRAIT_CACHE_LIMIT = 100
SCENE_CACHE_LIMIT = 100

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

active_interrogations = {}   # user_id -> suspect_id
interrogation_logs = {}      # (user_id, suspect_id) -> [{"q": str, "a": str}]
portrait_cache = {}          # (case_id, suspect_id) -> image bytes
scene_cache = {}             # (case_id, location_id) -> image bytes

CLUE_STOPWORDS = {
    "inspect", "examine", "check", "search", "look", "review", "question", "study",
    "the", "a", "an", "at", "of", "on", "in", "to", "under", "near", "for", "with", "and", "is",
}

THEMES = [
    ("🎩 Victorian Noir (1888)", "victorian"),
    ("🍸 1930s Gangland Noir", "true_crime"),
    ("🌆 Cyberpunk Neo-Tokyo", "cyberpunk"),
    ("🏰 Medieval Dark Castle", "fantasy"),
    ("🐙 Lovecraftian Horror", "horror"),
    ("🚀 Deep Space Mystery", "scifi"),
]


# ---------- keyboards ----------

def make_kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


def back_kb():
    return make_kb([[("🔙 Back to Room", "nav_inspect")]])


def language_kb():
    return make_kb([[("🇬🇧 English", "lang_en"), ("🇮🇳 हिन्दी", "lang_hi"), ("🇷🇺 Русский", "lang_ru")]])


def theme_kb():
    return make_kb([[(label, f"startcase_{key}")] for label, key in THEMES])


def abandon_confirm_kb():
    return make_kb([
        [("✅ Yes, close the file", "action_abandon_yes")],
        [("🔙 Back to Room", "nav_inspect")],
    ])


# ---------- state & lookups ----------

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


def current_location(case: dict) -> dict:
    loc_id = case.get("current_location_id")
    return next((l for l in case["locations"] if l["id"] == loc_id), case["locations"][0])


def md_safe(text) -> str:
    """Strip Markdown control characters from AI or player-supplied text before it goes into a Markdown message."""
    return re.sub(r"[*_`\[\]]", "", str(text or ""))


def _tokens(text: str) -> set:
    out = set()
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in CLUE_STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        out.add(word)
    return out


def match_clue(action: str, clues: list):
    action_words = _tokens(action)
    best_idx, best_score = None, 0
    for idx, clue in enumerate(clues):
        score = len(action_words & _tokens(clue.get("target", "")))
        if score > best_score:
            best_idx, best_score = idx, score
    return best_idx


def locate_clue(case: dict, action: str, current_loc: dict):
    """Return (location, clue_index) for the best match, preferring the current room. (None, None) if nothing matches."""
    idx = match_clue(action, current_loc.get("clues", []))
    if idx is not None:
        return current_loc, idx
    for loc in case.get("locations", []):
        if loc["id"] == current_loc["id"]:
            continue
        idx = match_clue(action, loc.get("clues", []))
        if idx is not None:
            return loc, idx
    return None, None


async def reveal_clue(case: dict, loc: dict, idx: int) -> str:
    clue = loc["clues"][idx]
    finding = clue["finding"]
    text = md_safe(finding)
    if any(c.get("text") == finding for c in case.get("found_clues", [])):
        return f"📎 *Already documented:*\n{text}"
    case.setdefault("found_clues", []).append({
        "loc_id": loc["id"],
        "text": finding,
        "suspect_id": clue.get("suspect_id", ""),
    })
    await db.save_case(case)
    return f"🔎 *New evidence logged:*\n{text}"


# ---------- sending helpers ----------

async def send_text(chat_id: int, text: str, markup=None):
    try:
        return await bot.send_message(chat_id, text, reply_markup=markup, parse_mode="Markdown")
    except TelegramBadRequest as e:
        print(f"⚠️ Markdown send failed, retrying as plain text: {e}", flush=True)
        return await bot.send_message(chat_id, text, reply_markup=markup)


async def edit_or_send(call: types.CallbackQuery, text: str, markup=None):
    try:
        await call.message.edit_text(text, reply_markup=markup, parse_mode="Markdown")
    except TelegramBadRequest:
        await send_text(call.message.chat.id, text, markup)


async def no_case(chat_id: int):
    await send_text(chat_id, "No active investigation found. Send /start to begin a new case!")


async def send_image(chat_id: int, img: bytes, caption: str, markup=None):
    """Send image bytes with a caption. Falls back to picture plus text if the caption is too long or fails."""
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


async def fetch_image(url: str, max_wait: float = gfx.MAX_IMAGE_WAIT):
    try:
        return await gfx.fetch_portrait(url, max_wait=max_wait)
    except Exception as e:
        print(f"⚠️ Image fetch failed: {e}", flush=True)
        return None


async def get_suspect_portrait(case: dict, suspect: dict):
    """Portrait is generated once per suspect and cached, so the same face appears on the wall and in interrogation."""
    key = (case.get("_id"), suspect.get("id"))
    if key in portrait_cache:
        return portrait_cache[key]
    desc = f"{suspect.get('gender', 'person')} {suspect.get('role', 'suspect')}, {suspect.get('appearance', '')}"
    img = await fetch_image(ai.generate_image_url(desc, case.get("theme", "victorian"), mode="portrait"))
    if img:
        if len(portrait_cache) >= PORTRAIT_CACHE_LIMIT:
            portrait_cache.pop(next(iter(portrait_cache)))
        portrait_cache[key] = img
    return img


async def get_suspect_portraits(case: dict, suspects: list) -> dict:
    results = await asyncio.gather(
        *(get_suspect_portrait(case, s) for s in suspects), return_exceptions=True
    )
    portraits = {}
    for s, img in zip(suspects, results):
        if isinstance(img, bytes):
            portraits[s["name"]] = img
    return portraits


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


async def send_newspaper(chat_id: int, case: dict, outcome: str, lang: str, accused: dict = None):
    accused_name = accused.get("name", "") if accused else ""
    article = await ai.generate_newspaper_article(case, outcome, accused_name, lang)
    headline, subheadline = _newspaper_copy(case, outcome, accused_name)
    body = article or "Further details are withheld pending enquiries."

    # Use the accused's portrait only if it is already cached. Newspapers never trigger a new image request.
    portrait = portrait_cache.get((case.get("_id"), accused.get("id"))) if accused else None
    if portrait and accused_name:
        caption = f"PICTURED: {accused_name.upper()}"
    elif accused_name:
        caption = "ARTIST'S IMPRESSION"
    else:
        caption = "FILE PHOTO"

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
            photo_caption=caption,
        )
    except Exception as e:
        print(f"⚠️ Newspaper render failed: {e}", flush=True)
        img = None

    if img:
        await send_image(chat_id, img, "🗞️ *Special edition*")
    else:
        await send_text(chat_id, f"🗞️ *{md_safe(NEWSPAPER_MASTHEAD).upper()}*\n\n*{md_safe(headline)}*\n\n{md_safe(body)}")


async def close_active_case(tg_user: types.User, chat_id: int):
    user, case = await load_context(tg_user)
    if not case:
        await send_text(chat_id, "No active case to close. Send /start to begin one!")
        return
    await db.update_user_record(tg_user.id, set_fields={"current_case_id": None})
    clear_user_state(tg_user.id)
    await send_newspaper(chat_id, case, "abandoned", user.get("language", "en"))
    await send_text(chat_id, "📂 *Case closed.* The file goes to the archives.\n\n"
                             "Choose your next investigation setting:", theme_kb())


async def send_abandon_prompt(chat_id: int):
    await send_text(chat_id, "📁 *Close this case?* It will be filed as unsolved.", abandon_confirm_kb())


# ---------- scene rendering ----------

async def render_scene(chat_id: int, case: dict, lang: str):
    loc = current_location(case)
    clues = loc.get("clues", [])
    found = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc["id"]])
    caption = (
        f"🏛️ *CURRENT LOCATION: {md_safe(loc['name']).upper()}*\n\n"
        f"{md_safe(loc.get('description'))}\n\n"
        f"🔍 *Documented Findings:* `{found}/{len(clues)}`\n\n"
        f"💬 Type any action (e.g. _check the safe_) to investigate this room."
    )

    rows = []
    clue_buttons = [(f"🔎 {c['target']}"[:60], f"inspect_{idx}") for idx, c in enumerate(clues)]
    for i in range(0, len(clue_buttons), 2):
        rows.append(clue_buttons[i:i + 2])
    rows.append([("👥 Interrogate", "menu_interrogate"), ("🗺️ Travel", "menu_travel")])
    rows.append([("🧶 Investigation Wall", "menu_notebook"), ("🧠 Hint (1 🧠)", "action_hint")])
    rows.append([("⚖️ Accuse", "menu_accuse")])
    markup = make_kb(rows)

    # Reuse the room's picture once it has been generated, so revisiting a room costs no image request.
    key = (case.get("_id"), loc.get("id"))
    img = scene_cache.get(key)
    if img is None:
        url = ai.generate_image_url(loc.get("image_prompt", loc["name"]), case.get("theme", "victorian"), mode="scene")
        img = await fetch_image(url)
        if img:
            if len(scene_cache) >= SCENE_CACHE_LIMIT:
                scene_cache.pop(next(iter(scene_cache)))
            scene_cache[key] = img

    if img:
        await send_image(chat_id, img, caption, markup)
    else:
        await send_text(chat_id, caption, markup)


# ---------- start, help, profile, abandon ----------

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    _, case = await load_context(message.from_user)
    if case:
        kb = make_kb([
            [("🕵️ Resume Investigation", "nav_inspect")],
            [("📁 Close This Case", "action_abandon_ask")],
        ])
        await send_text(message.chat.id,
                        f"💼 *Ongoing Investigation:* _{md_safe(case.get('title'))}_\nWhat is your directive, Inspector?",
                        kb)
        return
    await send_text(message.chat.id, "🌐 *Select Language / भाषा चुनें / Выберите язык:*", language_kb())


@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    await send_text(
        message.chat.id,
        "🔍 *DETECTIVE INVESTIGATION MANUAL:*\n\n"
        "• /start - Begin or resume an inquiry\n"
        "• /notebook - Open the Investigation Wall\n"
        "• /profile - Check rank & record\n"
        "• /hint - Spend 1 deduction point for a hint\n"
        "• /accuse - Open the prosecutor's desk\n"
        "• /abandon - Close current case\n\n"
        "💬 *SANDBOX INVESTIGATION:*\n"
        "Type any action in the room, or talk to a suspect once you are in the interrogation room."
    )


@dp.message(Command("profile"))
async def cmd_profile(message: types.Message):
    user = await get_user(message.from_user)
    rank = user.get("rank", {})
    stats = user.get("stats", {})
    text = (
        f"🎖️ *DETECTIVE BADGE & DOSSIER*\n\n"
        f"👤 *Investigator:* {md_safe(user.get('username', 'Detective'))}\n"
        f"⭐ *Rank:* Level {rank.get('level', 1)} — *{rank.get('title', 'Rookie Gumshoe')}*\n"
        f"📈 *Experience:* `{rank.get('xp', 0)} XP`\n"
        f"🧠 *Deduction Points:* `{user.get('deduction_points', 0)}`\n\n"
        f"📊 *Solved Inquiries:* `{stats.get('solved', 0)}`\n"
        f"❌ *Cold Cases:* `{stats.get('failed', 0)}`\n"
    )
    await send_text(message.chat.id, text)


@dp.message(Command("abandon"))
async def cmd_abandon(message: types.Message):
    _, case = await load_context(message.from_user)
    if not case:
        await no_case(message.chat.id)
        return
    await send_abandon_prompt(message.chat.id)


@dp.callback_query(F.data == "action_abandon_ask")
async def callback_abandon_ask(call: types.CallbackQuery):
    await call.answer()
    await send_abandon_prompt(call.message.chat.id)


@dp.callback_query(F.data == "action_abandon_yes")
async def callback_abandon_yes(call: types.CallbackQuery):
    await call.answer()
    await close_active_case(call.from_user, call.message.chat.id)


# ---------- setup: language and theme ----------

@dp.callback_query(F.data.startswith("lang_"))
async def set_language(call: types.CallbackQuery):
    await call.answer()
    lang = call.data.split("_", 1)[1]
    await db.set_user_language(call.from_user.id, lang)
    await edit_or_send(call, "🎩 *Select your investigation setting:*", theme_kb())


@dp.callback_query(F.data.startswith("startcase_"))
async def start_case(call: types.CallbackQuery):
    await call.answer()
    theme = call.data[len("startcase_"):]
    user = await get_user(call.from_user)
    lang = user.get("language", "en")
    chat_id = call.message.chat.id

    loading = await send_text(chat_id, "⏳ *Constructing crime scene, autopsy reports & forensic timelines...*")
    try:
        dossier = await ai.generate_fictional_case(theme, lang)
        case_id = uuid.uuid4().hex[:8]
        dossier.update({
            "_id": case_id,
            "theme": theme,
            "user_id": call.from_user.id,
            "current_location_id": dossier["locations"][0]["id"],
            "found_clues": [],
        })
        await db.save_case(dossier)
        await db.update_user_record(call.from_user.id,
                                    set_fields={"current_case_id": case_id},
                                    add_played_case=case_id)
        clear_user_state(call.from_user.id)

        try:
            await loading.delete()
        except TelegramBadRequest:
            pass

        intro = (
            f"🚨 *CASE BRIEFING: {md_safe(dossier.get('title'))}*\n\n"
            f"📅 *Incident Time:* {md_safe(dossier.get('incident_date'))}\n"
            f"📋 *Coroner's Findings:* {md_safe(dossier.get('coroner_report'))}\n\n"
            f"📌 *Case Background:* {md_safe(dossier.get('incident_summary'))}"
        )
        await send_text(chat_id, intro)
        await render_scene(chat_id, dossier, lang)
    except Exception as e:
        print(f"❌ Error initiating case: {e}", flush=True)
        await send_text(chat_id, "⚠️ Could not load the investigation. Please choose a theme again!", theme_kb())


# ---------- room: navigation and clues ----------

@dp.callback_query(F.data == "nav_inspect")
async def nav_inspect(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    active_interrogations.pop(call.from_user.id, None)
    if case:
        await render_scene(call.message.chat.id, case, user.get("language", "en"))
    else:
        await no_case(call.message.chat.id)


@dp.callback_query(F.data.startswith("inspect_"))
async def inspect_object(call: types.CallbackQuery):
    await call.answer()
    _, case = await load_context(call.from_user)
    if not case:
        await no_case(call.message.chat.id)
        return
    try:
        idx = int(call.data.split("_", 1)[1])
    except ValueError:
        return
    active_interrogations.pop(call.from_user.id, None)
    loc = current_location(case)
    if idx >= len(loc.get("clues", [])):
        return
    text = await reveal_clue(case, loc, idx)
    await send_text(call.message.chat.id, text, back_kb())


# ---------- interrogation ----------

@dp.callback_query(F.data == "menu_interrogate")
async def interrogate_menu(call: types.CallbackQuery):
    await call.answer()
    _, case = await load_context(call.from_user)
    if not case:
        await no_case(call.message.chat.id)
        return
    active_interrogations.pop(call.from_user.id, None)
    rows = []
    for s in case.get("suspects", []):
        icon = "👨" if s.get("gender") == "male" else "👩"
        rows.append([(f"{icon} {s['name']} ({s.get('role', '')})"[:60], f"question_{s['id']}")])
    rows.append([("🔙 Back to Room", "nav_inspect")])
    await send_text(call.message.chat.id, "👥 *Select a suspect to question:*", make_kb(rows))


@dp.callback_query(F.data.startswith("question_"))
async def start_interrogation_dialogue(call: types.CallbackQuery):
    await call.answer()
    suspect_id = call.data[len("question_"):]
    _, case = await load_context(call.from_user)
    if not case:
        await no_case(call.message.chat.id)
        return
    suspect = next((s for s in case.get("suspects", []) if s["id"] == suspect_id), None)
    if not suspect:
        return
    active_interrogations[call.from_user.id] = suspect_id
    caption = (
        f"👤 *INTERROGATION ROOM: {md_safe(suspect['name'])}*\n"
        f"🎭 *Role:* {md_safe(suspect.get('role'))}\n"
        f"👁️ *Appearance:* {md_safe(suspect.get('appearance'))}\n\n"
        f"💬 Type your questions in chat. Confront them with evidence you have found."
    )
    portrait = await get_suspect_portrait(case, suspect)
    if portrait:
        await send_image(call.message.chat.id, portrait, caption, back_kb())
    else:
        await send_text(call.message.chat.id, caption, back_kb())


# ---------- travel ----------

@dp.callback_query(F.data == "menu_travel")
async def travel_menu(call: types.CallbackQuery):
    await call.answer()
    _, case = await load_context(call.from_user)
    if not case:
        await no_case(call.message.chat.id)
        return
    active_interrogations.pop(call.from_user.id, None)
    current = case.get("current_location_id")
    rows = [[(f"🚶 {loc['name']}"[:60], f"goto_{loc['id']}")]
            for loc in case["locations"] if loc["id"] != current]
    rows.append([("🔙 Back to Room", "nav_inspect")])
    await send_text(call.message.chat.id, "🗺️ *Select your destination on the precinct map:*", make_kb(rows))


@dp.callback_query(F.data.startswith("goto_"))
async def goto_location(call: types.CallbackQuery):
    await call.answer()
    new_loc = call.data[len("goto_"):]
    user, case = await load_context(call.from_user)
    if not case:
        await no_case(call.message.chat.id)
        return
    if not any(l["id"] == new_loc for l in case["locations"]):
        return
    active_interrogations.pop(call.from_user.id, None)
    case["current_location_id"] = new_loc
    await db.save_case(case)
    await render_scene(call.message.chat.id, case, user.get("language", "en"))


# ---------- investigation wall ----------

@dp.callback_query(F.data == "menu_notebook")
@dp.message(Command("notebook"))
async def show_notebook(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    _, case = await load_context(event.from_user)
    if not case:
        await no_case(chat_id)
        return

    suspects = case.get("suspects", [])
    found = [c for c in case.get("found_clues", []) if c.get("text")]
    clue_entries = [{"text": c["text"], "suspect_id": c.get("suspect_id", "")} for c in found]
    wall_suspects = [
        {"id": s["id"], "name": s["name"], "role": s.get("role", "")} for s in suspects
    ]
    suspects_list = ", ".join(md_safe(f"{s['name']} ({s.get('role', '')})") for s in suspects)
    caption = (
        f"📌 *INVESTIGATION WALL*\n"
        f"🧶 Evidence pinned: `{len(found)}`\n"
        f"👥 Suspects: {suspects_list}"
    )

    await bot.send_chat_action(chat_id, "upload_photo")
    portraits = await get_suspect_portraits(case, suspects)
    try:
        wall = await asyncio.to_thread(
            gfx.build_investigation_wall,
            case.get("title", "Unsolved Case"),
            wall_suspects,
            clue_entries,
            portraits,
        )
    except Exception as e:
        print(f"⚠️ Wall render failed: {e}", flush=True)
        wall = None

    if wall:
        await send_image(chat_id, wall, caption, back_kb())
    else:
        clues = "\n".join(f"• {md_safe(c['text'])}" for c in found) or "_No documented clues yet._"
        await send_text(chat_id, f"{caption}\n\n{clues}", back_kb())


# ---------- hint ----------

@dp.callback_query(F.data == "action_hint")
@dp.message(Command("hint"))
async def give_hint(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    user, case = await load_context(event.from_user)
    if not case:
        await no_case(chat_id)
        return

    found_texts = {c.get("text") for c in case.get("found_clues", [])}
    hidden = []
    for loc in case.get("locations", []):
        for clue in loc.get("clues", []):
            if clue["finding"] not in found_texts:
                hidden.append(f"{loc['name']}: {clue['target']}")
    if not hidden:
        await send_text(chat_id, "🧠 *Nothing left to suggest.* Every documented lead is already on your wall.", back_kb())
        return

    points = user.get("deduction_points", 0)
    if points < 1:
        await send_text(chat_id, "❌ You don't have enough deduction points (🧠)!", back_kb())
        return

    await db.update_user_record(event.from_user.id, inc_fields={"deduction_points": -1})
    hint = await ai.get_ai_hint(case, user.get("language", "en"), hidden)
    await send_text(
        chat_id,
        f"🧠 *Detective's Intuition:*\n_{md_safe(hint)}_\n\n*(Points Remaining: {points - 1} 🧠)*",
        back_kb(),
    )


# ---------- accusation ----------

@dp.callback_query(F.data == "menu_accuse")
@dp.message(Command("accuse"))
async def accuse_menu(event: types.CallbackQuery | types.Message):
    is_cb = isinstance(event, types.CallbackQuery)
    chat_id = event.message.chat.id if is_cb else event.chat.id
    if is_cb:
        await event.answer()
    _, case = await load_context(event.from_user)
    if not case:
        await no_case(chat_id)
        return
    rows = [[(f"⚖️ Issue Warrant for {s['name']}"[:60], f"finalaccuse_{s['id']}")]
            for s in case.get("suspects", [])]
    rows.append([("🔙 Back to Room", "nav_inspect")])
    text = ("⚖️ *PROSECUTOR'S DESK*\n"
            "Review the timeline, the wall and the contradictions. Who committed this murder?")
    await send_text(chat_id, text, make_kb(rows))


@dp.callback_query(F.data.startswith("finalaccuse_"))
async def evaluate_accusation(call: types.CallbackQuery):
    await call.answer()
    suspect_id = call.data[len("finalaccuse_"):]
    user, case = await load_context(call.from_user)
    chat_id = call.message.chat.id
    if not case:
        await no_case(chat_id)
        return
    accused = next((s for s in case.get("suspects", []) if s["id"] == suspect_id), None)
    if not accused:
        return

    lang = user.get("language", "en")
    solution = case.get("solution", {})
    is_correct = solution.get("culprit_id") == suspect_id
    summary = md_safe(solution.get("summary", "The investigation has concluded."))

    await db.update_user_record(call.from_user.id, set_fields={"current_case_id": None})
    clear_user_state(call.from_user.id)

    if is_correct:
        await db.update_user_record(call.from_user.id,
                                    inc_fields={"rank.xp": 75, "deduction_points": 3, "stats.solved": 1})
        await send_text(chat_id, f"🏆 *CASE CRACKED! MASTER DEDUCTION!*\n\n_{summary}_")
        await send_newspaper(chat_id, case, "solved", lang, accused=accused)
    else:
        await db.update_user_record(call.from_user.id, inc_fields={"stats.failed": 1})
        await send_text(
            chat_id,
            f"❌ *WRONGFUL ARREST!*\n\n"
            f"{md_safe(accused['name'])} is taken into custody, but the real killer is still at large. "
            f"The case is cold. Check the Investigation Wall, then /start to open a new case."
        )
        await send_newspaper(chat_id, case, "wrong_arrest", lang, accused=accused)


# ---------- owner diagnostics ----------

@dp.message(Command("testapi"))
async def cmd_test_api(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("⛔ Access denied. Admin command only.")
        return

    status = await message.answer("🔍 Running diagnostics on Groq, Neon DB, the image CDN and Pillow...")
    diag = await ai.run_diagnostics(db.db_available)
    img_ok, img_reason = await gfx.check_image_service(ai.generate_image_url("test scene", mode="scene"))

    try:
        await asyncio.to_thread(gfx.build_newspaper, NEWSPAPER_MASTHEAD, "TEST", "", "Diagnostic render.")
        pillow_ok = True
    except Exception as e:
        print(f"⚠️ Pillow diagnostic failed: {e}", flush=True)
        pillow_ok = False

    groq = diag["groq"]
    neon_ok = diag["neon"]["ok"]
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
        f"{groq_icon} Groq ({ai.ACTIVE_MODEL}): {'ONLINE' if groq['ok'] else 'OFFLINE'}\n"
        f"   Latency: {groq['latency']}s | Reply: {groq['reply']}\n\n"
        f"{neon_icon} Neon PostgreSQL: {neon_text}\n\n"
        f"{img_icon} Image CDN (Pollinations): {img_text}\n\n"
        f"{pillow_icon} Graphics (Pillow): {pillow_text}\n\n"
        f"Status: {overall}"
    )
    await status.edit_text(report)


# ---------- sandbox: free text goes to interrogation or exploration ----------

@dp.message()
async def sandbox_message_handler(message: types.Message):
    if not message.text or message.text.startswith("/"):
        return
    user, case = await load_context(message.from_user)
    chat_id = message.chat.id
    if not case:
        await no_case(chat_id)
        return

    lang = user.get("language", "en")
    user_id = message.from_user.id

    suspect_id = active_interrogations.get(user_id)
    if suspect_id:
        suspect = next((s for s in case.get("suspects", []) if s["id"] == suspect_id), None)
        if suspect:
            log = interrogation_logs.setdefault((user_id, suspect_id), [])
            known = [c["text"] for c in case.get("found_clues", [])]
            await bot.send_chat_action(chat_id, "typing")
            response = await ai.interrogate_suspect_ai(case, suspect, message.text, lang, log, known)
            log.append({"q": message.text, "a": response})
            del log[:-10]
            await send_text(chat_id, f"🗣️ *{md_safe(suspect['name'])}:*\n{response}", back_kb())
            return
        active_interrogations.pop(user_id, None)

    loc = current_location(case)
    found_loc, idx = locate_clue(case, message.text, loc)
    if found_loc is None:
        text = f"🔍 *Physical Investigation:*\n{ai.no_clue_reply(message.text, loc['name'])}"
    elif found_loc["id"] == loc["id"]:
        text = await reveal_clue(case, loc, idx)
    else:
        text = (f"🧭 *That lead belongs elsewhere.* "
                f"Travel to *{md_safe(found_loc['name'])}* to pursue it.")
    await send_text(chat_id, text, back_kb())


# ---------- heartbeat & startup ----------

async def handle_ping(request):
    return web.Response(text="Detective Headquarters Server Online & Running!")


async def main():
    print("🚀 Detective Headquarters Bot starting up...", flush=True)
    await db.init_db()

    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"🌐 Heartbeat server active on port {port}", flush=True)

    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram polling active. Ready for Inspector inquiries.", flush=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
