import os
import uuid
import asyncio
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

import database as db
import ai_engine as ai

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = 8616399296

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

active_interrogations = {}

LOCALES = {
    "en": {
        "welcome": "🕵️ *The Inspector's Headquarters*\nSelect your investigation style:",
        "real": "📜 Verified Real-Life Historical Case",
        "fiction": "🎲 Original Fictional Mystery",
        "pick_theme": "🎩 Select your investigation era/genre:",
        "travel_btn": "🗺️ Travel",
        "interrogate_btn": "👥 Interrogate Suspects",
        "notebook_btn": "📌 Evidence Wall & Dossier",
        "hint_btn": "🧠 Hint",
        "accuse_btn": "⚖️ Issue Arrest Warrant",
        "no_case": "No active investigation underway. Send /start to open a new case!",
        "help_text": (
            "🔍 *DETECTIVE INVESTIGATION MANUAL:*\n\n"
            "• /start - Begin or resume an investigation\n"
            "• /notebook - Check the Visual Evidence Wall, timeline & clues\n"
            "• /profile - Check your Detective Badge, rank & record\n"
            "• /hint - Intuition deduction (Costs 1 🧠)\n"
            "• /accuse - Formally accuse the culprit and present proof\n"
            "• /abandon - Abandon active case\n\n"
            "💬 *SANDBOX INVESTIGATION (Type in Chat):*\n"
            "1. In a room: Type custom actions like _'Search behind the safe'_ or _'Check floorboards'_\n"
            "2. In interrogation: Talk directly with the suspect to uncover timeline contradictions!"
        )
    },
    "hi": {
        "welcome": "🕵️ *डिटेक्टिव मुख्यालय में आपका स्वागत है!*\nअपनी केस शैली चुनें:",
        "real": "📜 वास्तविक ऐतिहासिक केस",
        "fiction": "🎲 काल्पनिक रहस्य",
        "pick_theme": "🎩 केस की थीम चुनें:",
        "travel_btn": "🗺️ यात्रा करें",
        "interrogate_btn": "👥 पूछताछ करें",
        "notebook_btn": "📌 सबूतों की दीवार और फाइल",
        "hint_btn": "🧠 संकेत",
        "accuse_btn": "⚖️ गिरफ्तारी वारंट जारी करें",
        "no_case": "कोई सक्रिय केस नहीं है। नया केस शुरू करने के लिए /start भेजें!",
        "help_text": (
            "🔍 *डिटेक्टिव गाइड और कमांड्स:*\n\n"
            "• /start - नया केस शुरू करें\n"
            "• /notebook - सबूतों की दीवार और टाइमलाइन देखें\n"
            "• /profile - अपनी रैंक और स्कोर देखें\n"
            "• /hint - संकेत लें (1 🧠)\n"
            "• /accuse - संदिग्ध पर आरोप लगाएं\n"
            "• /abandon - केस छोड़ें\n\n"
            "💬 *चैट में कुछ भी टाइप करके खोजें या संदिग्ध से सीधे बात करें!*"
        )
    },
    "ru": {
        "welcome": "🕵️ *Штаб-квартира Инспектора*\nВыберите режим расследования:",
        "real": "📜 Реальное историческое дело",
        "fiction": "🎲 Вымышленная тайна",
        "pick_theme": "🎩 Выберите тематику расследования:",
        "travel_btn": "🗺️ Переместиться",
        "interrogate_btn": "👥 Допросить",
        "notebook_btn": "📌 Доска улик и досье",
        "hint_btn": "🧠 Подсказка",
        "accuse_btn": "⚖️ Выписать ордер на арест",
        "no_case": "У вас нет активного расследования. Отправьте /start чтобы начать!",
        "help_text": (
            "🔍 *Руководство Детектива:*\n\n"
            "• /start - Начать расследование\n"
            "• /notebook - Осмотреть доску улик и таймлайн\n"
            "• /profile - Досье детектива\n"
            "• /hint - Подсказка (1 🧠)\n"
            "• /accuse - Обвинить подозреваемого\n"
            "• /abandon - Закрыть текущее дело\n\n"
            "💬 *Печатайте в чат любые действия или допрашивайте подозреваемых!*"
        )
    }
}

def get_text(lang: str, key: str) -> str:
    return LOCALES.get(lang, LOCALES["en"]).get(key, LOCALES["en"].get(key, ""))

# --- OWNER ADMIN COMMAND: /load <year/topic> ---

@dp.message(Command("load"))
async def cmd_load_cases(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("⛔ Access denied. Only the Bot Owner can load cases into the database.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("ℹ️ *Usage:* `/load <year or topic>`\n*Examples:*\n• `/load 1998`\n• `/load 1920s Chicago Mafia`\n• `/load Victorian London 1888`", parse_mode="Markdown")
        return

    query = parts[1].strip()
    status_msg = await message.answer(f"🔍 *Querying historical archives for:* `{query}`...\n_Generating deep cases with Gemini (20-30s)..._", parse_mode="Markdown")

    count = 0
    total_to_generate = 2

    for i in range(1, total_to_generate + 1):
        await status_msg.edit_text(f"⏳ *[Case {i}/{total_to_generate}]* Reconstructing real crime scene, timeline & coroner reports for: `{query}`...", parse_mode="Markdown")
        dossier = await ai.generate_deep_case("true_crime", "real_life", "en", query)
        
        if dossier and "locations" in dossier and "suspects" in dossier:
            case_id = f"real_{uuid.uuid4().hex[:8]}"
            dossier["_id"] = case_id
            dossier["mode"] = "real_life"
            dossier["theme"] = "true_crime"
            dossier["current_location_id"] = dossier["locations"][0]["id"]
            dossier["found_clues"] = []
            
            db.save_case(dossier)
            count += 1
            await message.answer(f"✅ *Added Case No.{count}:* _{dossier.get('title')}_\n📅 *Date:* {dossier.get('incident_date')}\n🏛️ *Location:* {dossier.get('locations')[0]['name']}", parse_mode="Markdown")
        else:
            await message.answer(f"⚠️ Failed to parse deep archive for case {i}. Skipping...")

    await status_msg.edit_text(f"🎉 *Batch Complete!* Successfully verified and added `{count}` real cases to MongoDB for query: `{query}`.", parse_mode="Markdown")

# --- BASIC COMMANDS ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user = db.get_or_create_user(message.from_user.id, message.from_user.full_name)
    lang = user.get("language", "en") if user else "en"

    active_case_id = user.get("current_case_id")
    if active_case_id:
        case = db.get_case(active_case_id)
        if case:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🕵️ Resume Ongoing Investigation", callback_data="action_resume")],
                [InlineKeyboardButton(text="📁 Abandon Case (/abandon)", callback_data="action_abandon_confirm")]
            ])
            await message.answer(f"💼 *Ongoing Investigation:* _{case.get('title')}_\nWhat is your directive, Inspector?", reply_markup=kb, parse_mode="Markdown")
            return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🇬🇧 English", callback_data="lang_en"),
            InlineKeyboardButton(text="🇮🇳 हिन्दी", callback_data="lang_hi"),
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang_ru")
        ]
    ])
    await message.answer("🌐 *Select Language / भाषा चुनें / Выберите язык:*", reply_markup=kb, parse_mode="Markdown")

@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    user = db.get_or_create_user(message.from_user.id)
    lang = user.get("language", "en") if user else "en"
    await message.answer(get_text(lang, "help_text"), parse_mode="Markdown")

@dp.message(Command("profile"))
async def cmd_profile(message: types.Message):
    user = db.get_or_create_user(message.from_user.id, message.from_user.full_name)
    rank = user.get("rank", {"level": 1, "title": "Rookie Gumshoe", "xp": 0})
    stats = user.get("stats", {"solved": 0, "failed": 0})
    points = user.get("deduction_points", 5)

    badge = (
        f"🎖️ *DETECTIVE BADGE & DOSSIER*\n\n"
        f"👤 *Investigator:* {user.get('username', 'Detective')}\n"
        f"⭐ *Rank:* Level {rank.get('level', 1)} — *{rank.get('title', 'Rookie')}*\n"
        f"📈 *Experience:* `{rank.get('xp', 0)} XP`\n"
        f"🧠 *Deduction Points:* `{points} 🧠`\n\n"
        f"📊 *Solved Inquiries:* `{stats.get('solved', 0)}` 🏆\n"
        f"❌ *Cold Cases:* `{stats.get('failed', 0)}`\n"
    )
    await message.answer(badge, parse_mode="Markdown")

@dp.message(Command("abandon"))
async def cmd_abandon(message: types.Message):
    db.update_user(message.from_user.id, {"$set": {"current_case_id": None}})
    active_interrogations.pop(message.from_user.id, None)
    await message.answer("📂 *Active case file archived and abandoned.* Send /start to begin a new case!", parse_mode="Markdown")

@dp.callback_query(F.data == "action_abandon_confirm")
async def callback_abandon(call: types.CallbackQuery):
    db.update_user(call.from_user.id, {"$set": {"current_case_id": None}})
    active_interrogations.pop(call.from_user.id, None)
    await call.message.edit_text("📂 *Active case closed.* Select language below to start fresh:", parse_mode="Markdown")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🇬🇧 English", callback_data="lang_en"),
            InlineKeyboardButton(text="🇮🇳 हिन्दी", callback_data="lang_hi"),
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang_ru")
        ]
    ])
    await call.message.edit_reply_markup(reply_markup=kb)

@dp.callback_query(F.data == "action_resume")
async def callback_resume(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))
    if case:
        await render_scene(call.message.chat.id, case, lang)
    else:
        await call.message.answer(get_text(lang, "no_case"))
    await call.answer()

# --- CASE SELECTION FLOW ---

@dp.callback_query(F.data.startswith("lang_"))
async def set_language(call: types.CallbackQuery):
    lang = call.data.split("_")[1]
    db.set_user_language(call.from_user.id, lang)
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=get_text(lang, "real"), callback_data="mode_real_life")],
        [InlineKeyboardButton(text=get_text(lang, "fiction"), callback_data="mode_fictional")]
    ])
    await call.message.edit_text(get_text(lang, "welcome"), reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data.startswith("mode_"))
async def choose_theme(call: types.CallbackQuery):
    mode = call.data.replace("mode_", "")
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎩 Victorian Noir (1880-1900)", callback_data=f"startcase_{mode}_victorian")],
        [InlineKeyboardButton(text="🔪 Modern True Crime (1990-Present)", callback_data=f"startcase_{mode}_true_crime")],
        [InlineKeyboardButton(text="🌆 Cyberpunk Neo-Tokyo", callback_data=f"startcase_{mode}_cyberpunk")],
        [InlineKeyboardButton(text="🏰 Medieval Dark Mystery", callback_data=f"startcase_{mode}_fantasy")],
        [InlineKeyboardButton(text="🐙 Lovecraftian Horror", callback_data=f"startcase_{mode}_horror")],
        [InlineKeyboardButton(text="🚀 Deep Space Sci-Fi", callback_data=f"startcase_{mode}_scifi")]
    ])
    await call.message.edit_text(get_text(lang, "pick_theme"), reply_markup=kb)

@dp.callback_query(F.data.startswith("startcase_"))
async def start_case(call: types.CallbackQuery):
    _, mode, theme = call.data.split("_", 2)
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en") if user else "en"

    loading_msg = await call.message.answer("⏳ *Reconstructing crime scene, autopsy reports & verified timelines...*", parse_mode="Markdown")

    try:
        dossier = db.get_unplayed_case(call.from_user.id, mode, theme)
        
        if not dossier:
            dossier = await ai.generate_deep_case(theme, mode, lang)
            case_id = str(uuid.uuid4())[:8]
            dossier["_id"] = case_id
            dossier["mode"] = mode
            dossier["theme"] = theme
            dossier["current_location_id"] = dossier["locations"][0]["id"]
            dossier["found_clues"] = []
            db.save_case(dossier)
        else:
            case_id = dossier["_id"]

        db.update_user(call.from_user.id, {
            "$set": {"current_case_id": case_id},
            "$addToSet": {"played_cases": case_id}
        })
        
        try:
            await loading_msg.delete()
        except Exception:
            pass

        intro_text = (
            f"🚨 *CASE BRIEFING: {dossier.get('title')}*\n\n"
            f"📅 *Incident Time:* {dossier.get('incident_date')}\n"
            f"📋 *Coroner's Initial Findings:* _{dossier.get('coroner_report')}_\n\n"
            f"📌 *Case Background:* {dossier.get('incident_summary')}"
        )
        await call.message.answer(intro_text, parse_mode="Markdown")
        await render_scene(call.message.chat.id, dossier, lang)
        
    except Exception as e:
        print(f"❌ Error initiating case: {e}", flush=True)
        await call.message.answer("⚠️ Could not load investigation. Please choose theme again!")

# --- SCENE RENDERING & GAME LOOP ---

async def render_scene(chat_id: int, case: dict, lang: str):
    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), case["locations"][0])
    
    total_clues = len(loc.get("clues", []))
    found_in_loc = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc_id])

    real_tag = "📜 *[Verified Historical Crime Record]*\n" if case.get("is_real_case") else ""

    caption = (
        f"{real_tag}"
        f"🏛️ *CURRENT LOCATION: {loc['name']}*\n\n"
        f"{loc['description']}\n\n"
        f"🔍 *Documented Findings:* `{found_in_loc}/{total_clues}`\n\n"
        f"💬 *Sandbox:* Type any custom action (e.g. _'Check safe'_ or _'Inspect carpet'_) in chat!"
    )

    builder = InlineKeyboardBuilder()
    
    for idx, clue_item in enumerate(loc.get("clues", [])):
        builder.button(text=f"🔎 {clue_item['target']}", callback_data=f"inspect_{idx}")
    
    builder.button(text=get_text(lang, "interrogate_btn"), callback_data="menu_interrogate")
    builder.button(text=get_text(lang, "travel_btn"), callback_data="menu_travel")
    builder.button(text=get_text(lang, "notebook_btn"), callback_data="menu_notebook")
    builder.button(text=f"{get_text(lang, 'hint_btn')} (1 🧠)", callback_data="action_hint")
    builder.button(text=get_text(lang, "accuse_btn"), callback_data="menu_accuse")
    builder.adjust(1, 2, 2, 1)

    image_url = ai.generate_image_url(loc.get("image_prompt", loc["name"]), case.get("theme", "victorian"), mode="scene")
    
    try:
        await bot.send_photo(chat_id=chat_id, photo=image_url, caption=caption, reply_markup=builder.as_markup(), parse_mode="Markdown")
    except Exception:
        await bot.send_message(chat_id=chat_id, text=caption, reply_markup=builder.as_markup(), parse_mode="Markdown")

@dp.callback_query(F.data.startswith("inspect_"))
async def inspect_object(call: types.CallbackQuery):
    idx = int(call.data.split("_")[1])
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    
    if not case:
        await call.answer("No active case.")
        return
        
    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), None)
    
    if loc and idx < len(loc.get("clues", [])):
        item = loc["clues"][idx]
        finding_text = item["finding"]
        
        is_new = not any(c.get("text") == finding_text for c in case.get("found_clues", []))
        if is_new:
            case["found_clues"].append({"loc_id": loc_id, "text": finding_text})
            db.save_case(case)
            await call.answer(f"🔎 DISCOVERY:\n{finding_text}", show_alert=True)
            await render_scene(call.message.chat.id, case, user.get("language", "en"))
        else:
            await call.answer(f"🔎 Already Documented:\n{finding_text}", show_alert=True)
    else:
        await call.answer("Nothing of note found.")

# --- SUSPECT INTERROGATION SYSTEM ---

@dp.callback_query(F.data == "menu_interrogate")
async def interrogate_menu(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    builder = InlineKeyboardBuilder()
    for s in case.get("suspects", []):
        gender_icon = "👨" if s.get("gender") == "male" else "👩"
        builder.button(text=f"{gender_icon} Interrogate {s['name']} ({s['role']})", callback_data=f"question_{s['id']}")
    builder.button(text="🔙 Return to Room", callback_data="back_to_scene")
    builder.adjust(1)
    
    await call.message.answer("👥 *Select a suspect to bring into questioning:*", reply_markup=builder.as_markup(), parse_mode="Markdown")
    await call.answer()

@dp.callback_query(F.data == "back_to_scene")
async def back_to_scene(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    active_interrogations.pop(call.from_user.id, None)
    if case:
        await render_scene(call.message.chat.id, case, user.get("language", "en"))
    await call.answer()

@dp.callback_query(F.data.startswith("question_"))
async def start_interrogation_dialogue(call: types.CallbackQuery):
    suspect_id = call.data.replace("question_", "")
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    
    if not case:
        return
        
    suspect = next((s for s in case.get("suspects", []) if s["id"] == suspect_id), None)
    if not suspect:
        return

    active_interrogations[call.from_user.id] = suspect["id"]

    gender = suspect.get("gender", "male")
    appearance = suspect.get("appearance", f"{gender} witness in period attire")
    portrait_url = ai.generate_image_url(f"{appearance}, {suspect.get('personality')}", case.get("theme", "victorian"), mode="portrait")

    caption = (
        f"👤 *INTERROGATION ROOM: {suspect['name']}*\n"
        f"🎭 *Role:* {suspect.get('role')}\n"
        f"👁️ *Appearance & Demeanor:* {suspect.get('appearance')}\n\n"
        f"💬 *Detective:* Ask this suspect *anything* by typing your message in chat!\n"
        f"_(Ask about their alibi, where they were at the time of death, or confront them with evidence.)_"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚪 Finish Questioning & Return to Room", callback_data="back_to_scene")]
    ])

    try:
        await bot.send_photo(chat_id=call.message.chat.id, photo=portrait_url, caption=caption, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        await call.message.answer(caption, reply_markup=kb, parse_mode="Markdown")
    await call.answer()

# --- TRAVEL SYSTEM ---

@dp.callback_query(F.data == "menu_travel")
async def travel_menu(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    builder = InlineKeyboardBuilder()
    for loc in case.get("locations", []):
        if loc["id"] != case.get("current_location_id"):
            builder.button(text=f"🚶 Travel to {loc['name']}", callback_data=f"goto_{loc['id']}")
    builder.adjust(1)
    
    await call.message.answer("🗺️ *Select your destination on the precinct map:*", reply_markup=builder.as_markup(), parse_mode="Markdown")
    await call.answer()

@dp.callback_query(F.data.startswith("goto_"))
async def goto_location(call: types.CallbackQuery):
    new_loc = call.data.replace("goto_", "")
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))
    active_interrogations.pop(call.from_user.id, None)
    
    if case:
        case["current_location_id"] = new_loc
        db.save_case(case)
        await render_scene(call.message.chat.id, case, lang)
    await call.answer()

# --- VISUAL EVIDENCE BOARD (CORKBOARD + RED YARN) & NOTEBOOK ---

@dp.callback_query(F.data == "menu_notebook")
@dp.message(Command("notebook"))
async def show_notebook(event: types.CallbackQuery | types.Message):
    user_id = event.from_user.id
    user = db.get_or_create_user(user_id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))

    if not case:
        msg = get_text(lang, "no_case")
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return

    clues_list = "\n".join([f"• {c['text']}" for c in case.get("found_clues", [])]) or "_No documented clues yet._"
    suspects_list = "\n".join([f"👤 *{s['name']}* ({s['role']})" for s in case.get("suspects", [])])

    caption = (
        f"📌 *EVIDENCE CORKBOARD & CASE DOSSIER: {case['title']}*\n"
        f"📅 *Incident Time:* {case.get('incident_date')}\n\n"
        f"👥 *Suspects Pinned to Board:*\n{suspects_list}\n\n"
        f"🧶 *Evidence Connected by Red String:*\n{clues_list}\n\n"
        f"🧠 *Deduction Points Remaining:* `{user.get('deduction_points', 5)}`"
    )

    # Generate dedicated Corkboard Investigation Image
    suspect_names = ", ".join([s['name'] for s in case.get('suspects', [])])
    evidence_board_url = ai.generate_image_url(f"suspects: {suspect_names}", case.get("theme", "victorian"), mode="evidence_board")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back to Room", callback_data="back_to_scene")]
    ])

    chat_id = event.message.chat.id if isinstance(event, types.CallbackQuery) else event.chat.id

    try:
        await bot.send_photo(chat_id=chat_id, photo=evidence_board_url, caption=caption, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        if isinstance(event, types.CallbackQuery):
            await event.message.answer(caption, reply_markup=kb, parse_mode="Markdown")
        else:
            await event.answer(caption, reply_markup=kb, parse_mode="Markdown")

    if isinstance(event, types.CallbackQuery):
        await event.answer()

@dp.callback_query(F.data == "action_hint")
@dp.message(Command("hint"))
async def give_hint(event: types.CallbackQuery | types.Message):
    user_id = event.from_user.id
    user = db.get_or_create_user(user_id)
    lang = user.get("language", "en")
    points = user.get("deduction_points", 0)

    if points < 1:
        msg = "❌ You don't have enough deduction points (🧠)!"
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return

    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    db.update_user(user_id, {"$inc": {"deduction_points": -1}})
    hint = await ai.get_ai_hint(case, lang)
    text = f"🧠 *Detective's Intuition:*\n_{hint}_\n\n*(Points Remaining: {points - 1} 🧠)*"
    
    if isinstance(event, types.CallbackQuery):
        await event.message.answer(text, parse_mode="Markdown")
        await event.answer()
    else:
        await event.answer(text, parse_mode="Markdown")

# --- ACCUSATION & END-OF-GAME HISTORICAL NEWSPAPER REVEAL ---

@dp.callback_query(F.data == "menu_accuse")
@dp.message(Command("accuse"))
async def accuse_menu(event: types.CallbackQuery | types.Message):
    user_id = event.from_user.id
    user = db.get_or_create_user(user_id)
    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    builder = InlineKeyboardBuilder()
    for s in case.get("suspects", []):
        builder.button(text=f"⚖️ Issue Warrant for {s['name']}", callback_data=f"finalaccuse_{s['id']}")
    builder.adjust(1)
    
    text = "⚖️ *PROSECUTOR'S DESK*\nReview the timeline, evidence corkboard, and contradictions. Who committed this murder?"
    if isinstance(event, types.CallbackQuery):
        await event.message.answer(text, reply_markup=builder.as_markup(), parse_mode="Markdown")
        await event.answer()
    else:
        await event.answer(text, reply_markup=builder.as_markup(), parse_mode="Markdown")

@dp.callback_query(F.data.startswith("finalaccuse_"))
async def evaluate_accusation(call: types.CallbackQuery):
    suspect_id = call.data.replace("finalaccuse_", "")
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    
    if not case:
        return

    is_correct = (case.get("solution", {}).get("culprit_id") == suspect_id)
    summary = case.get("solution", {}).get("summary", "Investigation concluded.")

    db.update_user(call.from_user.id, {"$set": {"current_case_id": None}})
    active_interrogations.pop(call.from_user.id, None)

    if is_correct:
        db.update_user(call.from_user.id, {
            "$inc": {"rank.xp": 75, "deduction_points": 3, "stats.solved": 1}
        })
        result_title = "🏆 *CASE CRACKED! MASTER DEDUCTION!*"
    else:
        db.update_user(call.from_user.id, {"$inc": {"stats.failed": 1}})
        result_title = "❌ *WRONGFUL ARREST! CASE COLD.*"

    await call.message.answer(f"{result_title}\n\n_{summary}_", parse_mode="Markdown")

    # Final Historical Newspaper Clipping & Proof
    if case.get("is_real_case") and case.get("historical_context"):
        hc = case["historical_context"]
        headline = hc.get("newspaper_headline", "THE MORNING POST: SPECIAL EDITION")
        year = hc.get("newspaper_year", "1998")
        real_name = hc.get("real_case_name", "Historical Crime")
        year_place = hc.get("year_and_place", "")
        synopsis = hc.get("factual_synopsis", "")

        newspaper_caption = (
            f"🗞️ *{headline}*\n\n"
            f"🏛️ *Historical Cold Case:* {real_name}\n"
            f"📅 *True Timeline & Location:* {year_place}\n\n"
            f"📜 *Archival Record & Real-Life Outcome:*\n{synopsis}\n\n"
            f"💡 *Verification:* This entire case, the physical evidence, and suspects were reconstructed from real historical archives."
        )

        newspaper_url = ai.generate_image_url(f"{year}, headline: {headline}", case.get("theme", "victorian"), mode="newspaper")

        try:
            await bot.send_photo(chat_id=call.message.chat.id, photo=newspaper_url, caption=newspaper_caption, parse_mode="Markdown")
        except Exception:
            await call.message.answer(newspaper_caption, parse_mode="Markdown")

    await call.message.answer("📁 Investigation closed. Send /start to select your next mystery!", parse_mode="Markdown")
    await call.answer()

# --- SANDBOX CHAT: CUSTOM ROOM EXPLORATION & INTERROGATION ---

@dp.message()
async def sandbox_message_handler(message: types.Message):
    if message.text.startswith("/"):
        return

    user = db.get_or_create_user(message.from_user.id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))

    if not case:
        await message.answer(get_text(lang, "no_case"))
        return

    interrogating_suspect_id = active_interrogations.get(message.from_user.id)
    
    if interrogating_suspect_id:
        suspect = next((s for s in case.get("suspects", []) if s["id"] == interrogating_suspect_id), None)
        if suspect:
            response = await ai.interrogate_suspect_ai(case, suspect, message.text, lang)
            await message.answer(f"🗣️ *{suspect['name']}:*\n{response}", parse_mode="Markdown")
            return

    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), case["locations"][0])

    finding = await ai.judge_custom_action(case, loc["name"], message.text, lang)
    await message.answer(f"🔍 *Physical Investigation:*\n{finding}", parse_mode="Markdown")

# --- HEARTBEAT WEB SERVER ---

async def handle_ping(request):
    return web.Response(text="Detective Headquarters Server Online & Running!")

async def main():
    print("🚀 Detective Headquarters Bot starting up...", flush=True)
    
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"🌐 Heartbeat server active on port {port}", flush=True)

    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram Polling active. Ready for Inspector inquiries.", flush=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
