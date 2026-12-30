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

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

active_interrogations = {}   # user_id -> suspect_id
interrogation_logs = {}      # (user_id, suspect_id) -> [{"q": str, "a": str}]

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


async def reveal_clue(case: dict, loc: dict, idx: int) -> str:
    finding = loc["clues"][idx]["finding"]
    if any(c.get("text") == finding for c in case.get("found_clues", [])):
        return f"📎 *Already documented:*\n{finding}"
    case.setdefault("found_clues", []).append({"loc_id": loc["id"], "text": finding})
    await db.save_case(case)
    return f"🔎 *New evidence logged:*\n{finding}"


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
    """Send image bytes with caption. Falls back to picture + text if the caption is too long or fails."""
    if len(caption) <= 1000:
        for mode in ("Markdown", None):
            try:
                await bot.send_photo(chat_id, photo=BufferedInputFile(img, filename="scene.jpg"),
                                     caption=caption, reply_markup=markup, parse_mode=mode)
                return
            except TelegramBadRequest as e:
                print(f"⚠️ send_photo failed (parse_mode={mode}): {e}", flush=True)
    try:
        await bot.send_photo(chat_id, photo=BufferedInputFile(img, filename="scene.jpg"))
    except TelegramBadRequest as e:
        print(f"⚠️ send_photo fallback failed: {e}", flush=True)
    await send_text(chat_id, caption, markup)


async def send_photo_or_text(chat_id: int, image_url: str, caption: str, markup=None):
    img = await gfx.fetch_image_bytes(image_url)
    if img is None:
        await send_text(chat_id, caption, markup)
        return
    await send_image(chat_id, img, caption, markup)


async def send_newspaper(chat_id: int, case: dict, outcome: str, lang: str, accused: dict = None):
    accused_name = accused.get("name", "") if accused else ""
    article = await ai.generate_newspaper_article(case, outcome, accused_name, lang)
    try:
        img = await gfx.build_newspaper(case, outcome, article, accused)
    except Exception as e:
        print(f"⚠️ Newspaper render failed: {e}", flush=True)
        img = None
    if img:
        await send_image(chat_id, img, "🗞️ *The Daily Call* — special edition")
    else:
        await send_text(chat_id, f"🗞️ *THE DAILY CALL*\n\n{article or 'The case remains a mystery.'}")


async def abandon_active_case(tg_user: types.User, chat_id: int):
    user, case = await load_context(tg_user)
    await db.update_user_record(tg_user.id, set_fields={"current_case_id": None})
    clear_user_state(tg_user.id)
    if not case:
        await send_text(chat_id, "No active case to close. Send /start to begin one!")
        return
    await send_newspaper(chat_id, case, "unsolved", user.get("language", "en"))
    await send_text(chat_id, "📂 *Case closed.* The file stays open in the archives. "
                             "Send /start to begin a new investigation!")


# ---------- scene rendering ----------

async def render_scene(chat_id: int, case: dict, lang: str):
    loc = current_location(case)
    total = len(loc.get("clues", []))
    found = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc["id"]])
    caption = (
        f"🏛️ *CURRENT LOCATION: {loc['name']}*\n\n"
        f"{loc['description']}\n\n"
        f"🔍 *Documented Findings:* `{found}/{total}`\n\n"
        f"💬 *Sandbox:* Type any action (e.g. _'Check safe'_ or _'Inspect carpet'_) in chat!"
    )
    rows = []
    clue_buttons = [(f"🔎 {c['target']}"[:60], f"inspect_{idx}")
                    for idx, c in enumerate(loc.get("clues", []))]
    for i in range(0, len(clue_buttons), 2):
        rows.append(clue_buttons[i:i + 2])
    rows.append([("👥 Interrogate", "menu_interrogate"), ("🗺️ Travel", "menu_travel")])
    rows.append([("🧶 Investigation Wall", "menu_notebook"), ("🧠 Hint (1 🧠)", "action_hint")])
    rows.append([("⚖️ Accuse", "menu_accuse")])

    image_url = ai.generate_image_url(loc.get("image_prompt", loc["name"]),
                                      case.get("theme", "victorian"), mode="scene")
    await send_photo_or_text(chat_id, image_url, caption, make_kb(rows))


# ---------- start, help, profile, abandon ----------

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user, case = await load_context(message.from_user)
    if case:
        kb = make_kb([
            [("🕵️ Resume Ongoing Investigation", "action_resume")],
            [("📁 Abandon Case", "action_abandon_confirm")],
        ])
        await send_text(message.chat.id,
                        f"💼 *Ongoing Investigation:* _{case.get('title')}_\nWhat is your directive, Inspector?",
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
        f"👤 *Investigator:* {user.get('username', 'Detective')}\n"
        f"⭐ *Rank:* Level {rank.get('level', 1)} — *{rank.get('title', 'Rookie Gumshoe')}*\n"
        f"📈 *Experience:* `{rank.get('xp', 0)} XP`\n"
        f"🧠 *Deduction Points:* `{user.get('deduction_points', 0)}`\n\n"
        f"📊 *Solved Inquiries:* `{stats.get('solved', 0)}`\n"
        f"❌ *Cold Cases:* `{stats.get('failed', 0)}`\n"
    )
    await send_text(message.chat.id, text)


@dp.message(Command("abandon"))
async def cmd_abandon(message: types.Message):
    await abandon_active_case(message.from_user, message.chat.id)


@dp.callback_query(F.data == "action_abandon_confirm")
async def callback_abandon(call: types.CallbackQuery):
    await call.answer()
    await abandon_active_case(call.from_user, call.message.chat.id)
    await send_text(call.message.chat.id,
                    "🌐 *Select Language / भाषा चुनें / Выберите язык:*", language_kb())


@dp.callback_query(F.data == "action_resume")
async def callback_resume(call: types.CallbackQuery):
    await call.answer()
    user, case = await load_context(call.from_user)
    if case:
        await render_scene(call.message.chat.id, case, user.get("language", "en"))
    else:
        await no_case(call.message.chat.id)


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
            f"🚨 *CASE BRIEFING: {dossier.get('title')}*\n\n"
            f"📅 *Incident Time:* {dossier.get('incident_date')}\n"
            f"📋 *Coroner's Findings:* {dossier.get('coroner_report')}\n\n"
            f"📌 *Case Background:* {dossier.get('incident_summary')}"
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
    rows = []
    for s in case.get("suspects", []):
        icon = "👨" if s.get("gender") == "male" else "👩"
        rows.append([(f"{icon} {s['name']} ({s['role']})"[:60], f"question_{s['id']}")])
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
        f"👤 *INTERROGATION ROOM: {suspect['name']}*\n"
        f"🎭 *Role:* {suspect.get('role')}\n"
        f"👁️ *Appearance:* {suspect.get('appearance')}\n\n"
        f"💬 Type your questions in chat. Confront them with evidence you have found."
    )
    portrait = await gfx.get_portrait_bytes(case, suspect)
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

    suspects_list = ", ".join(f"{s['name']} ({s['role']})" for s in case.get("suspects", []))
    caption = (
        f"📌 *INVESTIGATION WALL*\n"
        f"🧶 Evidence pinned: `{len(case.get('found_clues', []))}`\n"
        f"👥 Suspects: {suspects_list}"
    )
    try:
        wall = await gfx.build_wall(case)
    except Exception as e:
        print(f"⚠️ Wall render failed: {e}", flush=True)
        wall = None

    if wall:
        await send_image(chat_id, wall, caption, back_kb())
    else:
        clues = "\n".join(f"• {c['text']}" for c in case.get("found_clues", [])) or "_No documented clues yet._"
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

    points = user.get("deduction_points", 0)
    if points < 1:
        await send_text(chat_id, "❌ You don't have enough deduction points (🧠)!", back_kb())
        return

    await db.update_user_record(event.from_user.id, inc_fields={"deduction_points": -1})

    hidden = []
    for loc in case.get("locations", []):
        for clue in loc.get("clues", []):
            if not any(f.get("text") == clue["finding"] for f in case.get("found_clues", [])):
                hidden.append(f"{loc['name']}: {clue['target']}")

    hint = await ai.get_ai_hint(case, user.get("language", "en"), hidden)
    await send_text(
        chat_id,
        f"🧠 *Detective's Intuition:*\n_{hint}_\n\n*(Points Remaining: {points - 1} 🧠)*",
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
    if not case:
        await no_case(call.message.chat.id)
        return

    chat_id = call.message.chat.id
    lang = user.get("language", "en")
    solution = case.get("solution", {})
    is_correct = solution.get("culprit_id") == suspect_id
    summary = solution.get("summary", "The investigation has concluded.")
    accused = next((s for s in case.get("suspects", []) if s["id"] == suspect_id), None)

    await db.update_user_record(call.from_user.id, set_fields={"current_case_id": None})
    clear_user_state(call.from_user.id)

    if is_correct:
        await db.update_user_record(call.from_user.id,
                                    inc_fields={"rank.xp": 75, "deduction_points": 3, "stats.solved": 1})
        await send_text(chat_id, f"🏆 *CASE CRACKED! MASTER DEDUCTION!*\n\n_{summary}_")
        await send_newspaper(chat_id, case, "solved", lang)
    else:
        await db.update_user_record(call.from_user.id, inc_fields={"stats.failed": 1})
        await send_text(chat_id,
                        "❌ *WRONGFUL ARREST! CASE COLD.*\n\n"
                        "The real killer is still at large. Check the Investigation Wall, then /start to try again.")
        await send_newspaper(chat_id, case, "wrong", lang, accused=accused)


# ---------- owner diagnostics ----------

@dp.message(Command("testapi"))
async def cmd_test_api(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("⛔ Access denied. Admin command only.")
        return

    status = await message.answer("🔍 Running diagnostics on Groq, Neon DB and the image CDN...")
    diag = await ai.run_diagnostics(db.db_available)
    img_ok = (await gfx.fetch_image_bytes(ai.generate_image_url("test scene", mode="scene"))) is not None

    groq = diag["groq"]
    neon_ok = diag["neon"]["ok"]
    groq_icon = "🟢" if groq["ok"] else "🔴"
    neon_icon = "🟢" if neon_ok else "🟡"
    img_icon = "🟢" if img_ok else "🔴"
    neon_text = "CONNECTED" if neon_ok else "IN-MEMORY FALLBACK"
    img_text = "OK" if img_ok else "FAILED (images will fall back to text)"
    overall = ("All systems operational! Ready to solve mysteries. 🚀"
               if groq["ok"] and img_ok else
               "⚠️ Check the Render logs for the errors above.")

    report = (
        "🛠️ SYSTEM DIAGNOSTIC REPORT\n\n"
        f"{groq_icon} Groq ({ai.GROQ_MODEL}): {'ONLINE' if groq['ok'] else 'OFFLINE'}\n"
        f"   Latency: {groq['latency']}s | Reply: {groq['reply']}\n\n"
        f"{neon_icon} Neon PostgreSQL: {neon_text}\n\n"
        f"{img_icon} Image CDN (Pollinations): {img_text}\n\n"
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
            if response is None:
                await send_text(
                    chat_id,
                    f"🗣️ *{suspect['name']}* hesitates and says nothing for a moment.\n"
                    f"_(The reply didn't come through. Ask again.)_",
                    back_kb(),
                )
                return
            log.append({"q": message.text, "a": response})
            del log[:-10]
            await send_text(chat_id, f"🗣️ *{suspect['name']}:*\n{response}", back_kb())
            return

    loc = current_location(case)
    idx = match_clue(message.text, loc.get("clues", []))
    if idx is not None:
        text = await reveal_clue(case, loc, idx)
    else:
        text = f"🔍 *Physical Investigation:*\n{ai.no_clue_reply(message.text)}"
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
