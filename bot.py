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
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

LOCALES = {
    "en": {
        "welcome": "🕵️ *The Inspector's Guild*\nWelcome, Detective. Choose your mystery mode:",
        "real": "📜 Real-Life Historical Case",
        "fiction": "🎲 Original Fictional Mystery",
        "pick_theme": "🎩 Select your investigation theme:",
        "notebook_btn": "📓 Notebook",
        "hint_btn": "🧠 Deduction Hint",
        "accuse_btn": "⚖️ Accuse Suspect",
        "travel_btn": "🗺️ Travel",
        "newspaper_btn": "🗞️ Case Newspaper & Archive",
        "clues_label": "Key clues found",
        "no_case": "You do not have an active investigation. Send /start to begin a new mystery!",
        "help_text": (
            "🔍 *Detective Handbook & Commands:*\n\n"
            "• /start - Begin or choose a mystery case\n"
            "• /notebook - Check gathered clues & suspects\n"
            "• /profile - Check your Detective Badge, rank & stats\n"
            "• /hint - Get a deduction hint (Costs 1 🧠)\n"
            "• /accuse - Line up suspects and make an arrest\n"
            "• /abandon - Abandon active case to choose another\n\n"
            "💬 *Tip:* You can type anything directly in the chat to question suspects in the room!"
        )
    },
    "hi": {
        "welcome": "🕵️ *डिटेक्टिव गिल्ड में आपका स्वागत है!*\nकृपया अपनी केस शैली चुनें:",
        "real": "📜 वास्तविक ऐतिहासिक केस",
        "fiction": "🎲 काल्पनिक रहस्य",
        "pick_theme": "🎩 केस की थीम चुनें:",
        "notebook_btn": "📓 नोटबुक",
        "hint_btn": "🧠 संकेत लें",
        "accuse_btn": "⚖️ आरोप लगाएं",
        "travel_btn": "🗺️ यात्रा करें",
        "newspaper_btn": "🗞️ वास्तविक अखबार और दस्तावेज",
        "clues_label": "मिले सुराग",
        "no_case": "कोई सक्रिय केस नहीं है। नया केस शुरू करने के लिए /start भेजें!",
        "help_text": (
            "🔍 *डिटेक्टिव गाइड और कमांड्स:*\n\n"
            "• /start - नया केस शुरू करें\n"
            "• /notebook - मिले सुराग और संदिग्ध देखें\n"
            "• /profile - अपनी रैंक और स्कोर देखें\n"
            "• /hint - संकेत प्राप्त करें (लागत 1 🧠)\n"
            "• /accuse - अपराधी पर आरोप लगाएं\n"
            "• /abandon - मौजूदा केस छोड़कर नया शुरू करें\n\n"
            "💬 *सलाह:* आप कमरे में मौजूद किसी भी संदिग्ध से सीधे चैट करके पूछताछ कर सकते हैं!"
        )
    },
    "ru": {
        "welcome": "🕵️ *Гильдия Детективов*\nДобро пожаловать, следователь. Выберите режим расследования:",
        "real": "📜 Историческое реальное дело",
        "fiction": "🎲 Вымышленная тайна",
        "pick_theme": "🎩 Выберите тематику расследования:",
        "notebook_btn": "📓 Записная книжка",
        "hint_btn": "🧠 Подсказка",
        "accuse_btn": "⚖️ Выдвинуть обвинение",
        "travel_btn": "🗺️ Переместиться",
        "newspaper_btn": "🗞️ Газета и архив дела",
        "clues_label": "Найдено улик",
        "no_case": "У вас нет активного расследования. Отправьте /start чтобы начать!",
        "help_text": (
            "🔍 *Руководство Детектива:*\n\n"
            "• /start - Начать новое дело\n"
            "• /notebook - Осмотреть блокнот с уликами\n"
            "• /profile - Профиль и ранг детектива\n"
            "• /hint - Получить подсказку (1 🧠)\n"
            "• /accuse - Обвинить подозреваемого\n"
            "• /abandon - Закрыть текущее дело\n\n"
            "💬 *Совет:* Вы можете писать сообщения прямо в чат, чтобы допрашивать свидетелей!"
        )
    }
}

def get_text(lang: str, key: str) -> str:
    return LOCALES.get(lang, LOCALES["en"]).get(key, LOCALES["en"].get(key, ""))

# --- BASIC COMMANDS ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user = db.get_or_create_user(message.from_user.id, message.from_user.full_name)
    lang = user.get("language", "en") if user else "en"

    # If already in a case, offer resume or new
    active_case_id = user.get("current_case_id")
    if active_case_id:
        case = db.get_case(active_case_id)
        if case:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🕵️ Resume Current Investigation", callback_data="action_resume")],
                [InlineKeyboardButton(text="📁 Start New Case (/abandon)", callback_data="action_abandon_confirm")]
            ])
            await message.answer(f"💼 *You have an ongoing case:* _{case.get('title')}_\nWhat would you like to do?", reply_markup=kb, parse_mode="Markdown")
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
    points = user.get("deduction_points", 3)

    badge = (
        f"🎖️ *DETECTIVE BADGE & RECORD*\n\n"
        f"👤 *Investigator:* {user.get('username', 'Detective')}\n"
        f"⭐ *Rank:* Level {rank.get('level', 1)} — *{rank.get('title', 'Rookie')}*\n"
        f"📈 *Experience (XP):* `{rank.get('xp', 0)} XP`\n"
        f"🧠 *Deduction Points:* `{points} 🧠`\n\n"
        f"📊 *Solved Cases:* `{stats.get('solved', 0)}` 🏆\n"
        f"❌ *Cold/Failed Cases:* `{stats.get('failed', 0)}`\n"
    )
    await message.answer(badge, parse_mode="Markdown")

@dp.message(Command("abandon"))
async def cmd_abandon(message: types.Message):
    db.update_user(message.from_user.id, {"$set": {"current_case_id": None}})
    await message.answer("📂 *Active case abandoned.* Send /start to begin a brand new investigation!", parse_mode="Markdown")

@dp.callback_query(F.data == "action_abandon_confirm")
async def callback_abandon(call: types.CallbackQuery):
    db.update_user(call.from_user.id, {"$set": {"current_case_id": None}})
    await call.message.edit_text("📂 *Active case abandoned.* Choose language below to begin fresh:", parse_mode="Markdown")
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
        [InlineKeyboardButton(text="🎩 Victorian Noir", callback_data=f"startcase_{mode}_victorian")],
        [InlineKeyboardButton(text="🌆 Cyberpunk 2099", callback_data=f"startcase_{mode}_cyberpunk")],
        [InlineKeyboardButton(text="🔪 Modern True Crime", callback_data=f"startcase_{mode}_true_crime")],
        [InlineKeyboardButton(text="🏰 Dark Fantasy", callback_data=f"startcase_{mode}_fantasy")],
        [InlineKeyboardButton(text="🐙 Cosmic Horror", callback_data=f"startcase_{mode}_horror")],
        [InlineKeyboardButton(text="🚀 Deep Space Sci-Fi", callback_data=f"startcase_{mode}_scifi")]
    ])
    await call.message.edit_text(get_text(lang, "pick_theme"), reply_markup=kb)

@dp.callback_query(F.data.startswith("startcase_"))
async def start_case(call: types.CallbackQuery):
    _, mode, theme = call.data.split("_", 2)
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en") if user else "en"
    rank_level = user.get("rank", {}).get("level", 1) if user else 1

    loading_msg = await call.message.answer("⏳ *Consulting archives & setting up crime scene...*", parse_mode="Markdown")

    try:
        dossier = await ai.generate_case_dossier(theme, mode, lang, rank_level)
        case_id = str(uuid.uuid4())[:8]

        dossier["_id"] = case_id
        dossier["user_id"] = call.from_user.id
        dossier["theme"] = theme
        dossier["mode"] = mode
        dossier["current_location_id"] = dossier["locations"][0]["id"]
        dossier["found_clues"] = []
        
        db.save_case(dossier)
        db.update_user(call.from_user.id, {"$set": {"current_case_id": case_id}})
        
        try:
            await loading_msg.delete()
        except Exception:
            pass
            
        await render_scene(call.message.chat.id, dossier, lang)
    except Exception as e:
        print(f"❌ Error starting case: {e}", flush=True)
        await call.message.answer("⚠️ Could not generate case. Please tap theme again!")

# --- SCENE RENDERING & GAME LOOP ---

async def render_scene(chat_id: int, case: dict, lang: str):
    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), case["locations"][0])
    
    total_inspections = len(loc.get("inspections", []))
    found_in_loc = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc_id])

    real_tag = "📜 *[Historical Cold Case]*\n" if case.get("is_real_case") else ""

    caption = (
        f"{real_tag}"
        f"🏛️ *{loc['name']}*\n\n"
        f"{loc['description']}\n\n"
        f"🔍 *{get_text(lang, 'clues_label')}:* `{found_in_loc}/{total_inspections}`\n"
    )

    builder = InlineKeyboardBuilder()
    
    # 1. Inspection buttons for this scene
    for idx, insp in enumerate(loc.get("inspections", [])):
        builder.button(text=f"🔎 {insp['button_text']}", callback_data=f"inspect_{idx}")
    
    # 2. Historical newspaper button if real case
    if case.get("is_real_case") and case.get("historical_context"):
        builder.button(text=get_text(lang, "newspaper_btn"), callback_data="view_newspaper")

    # 3. Exploration & Action buttons
    builder.button(text=get_text(lang, "travel_btn"), callback_data="menu_travel")
    builder.button(text=get_text(lang, "notebook_btn"), callback_data="menu_notebook")
    builder.button(text=f"{get_text(lang, 'hint_btn')} (1 🧠)", callback_data="action_hint")
    builder.button(text=get_text(lang, "accuse_btn"), callback_data="menu_accuse")
    builder.adjust(1, 1, 2, 2)

    image_url = ai.generate_image_url(loc.get("image_prompt", loc["name"]), case.get("theme", "victorian"))
    
    try:
        await bot.send_photo(chat_id=chat_id, photo=image_url, caption=caption, reply_markup=builder.as_markup(), parse_mode="Markdown")
    except Exception:
        await bot.send_message(chat_id=chat_id, text=caption, reply_markup=builder.as_markup(), parse_mode="Markdown")

@dp.callback_query(F.data == "view_newspaper")
async def show_newspaper(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    
    if not case or not case.get("historical_context"):
        await call.answer("No historical newspaper found for this case.", show_alert=True)
        return
        
    hist = case["historical_context"]
    headline = hist.get("newspaper_headline", "THE HISTORICAL GAZETTE")
    synopsis = hist.get("factual_synopsis", "Archival cold case.")
    year_place = hist.get("year_and_place", "Historical Record")
    real_name = hist.get("real_name", "True Crime Archive")

    caption = (
        f"🗞️ *{headline}*\n\n"
        f"📅 *True Historical Event:* {real_name} ({year_place})\n\n"
        f"📜 *Factual Background:* \n_{synopsis}_\n\n"
        f"💡 *Verification:* This investigation is based on this authentic real-life mystery!"
    )

    image_prompt = hist.get("newspaper_image_prompt", f"Front page newspaper about {real_name}")
    image_url = ai.generate_image_url(image_prompt, is_newspaper=True)

    try:
        await bot.send_photo(chat_id=call.message.chat.id, photo=image_url, caption=caption, parse_mode="Markdown")
    except Exception:
        await call.message.answer(caption, parse_mode="Markdown")
    await call.answer()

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
    
    if loc and idx < len(loc.get("inspections", [])):
        item = loc["inspections"][idx]
        clue_text = item["clue"]
        
        is_new = not any(c.get("text") == clue_text for c in case.get("found_clues", []))
        if is_new:
            case["found_clues"].append({"loc_id": loc_id, "text": clue_text})
            db.save_case(case)
            await call.answer(f"🔎 DISCOVERY: {clue_text}", show_alert=True)
            await render_scene(call.message.chat.id, case, user.get("language", "en"))
        else:
            await call.answer(f"🔎 You re-examined it: {clue_text}", show_alert=True)
    else:
        await call.answer("Nothing noteworthy found here.")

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
    text = f"🧠 *Intuition / Deduction Hint:*\n_{hint}_\n\n*(Remaining Deduction Points: {points - 1} 🧠)*"
    
    if isinstance(event, types.CallbackQuery):
        await event.message.answer(text, parse_mode="Markdown")
        await event.answer()
    else:
        await event.answer(text, parse_mode="Markdown")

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

    clues_list = "\n".join([f"• {c['text']}" for c in case.get("found_clues", [])]) or "_No clues discovered yet._"
    suspects_list = "\n".join([f"👤 *{s['name']}* ({s['role']}) — _{s['alibi']}_" for s in case.get("suspects", [])])

    hist_banner = ""
    if case.get("is_real_case") and case.get("historical_context"):
        hc = case["historical_context"]
        hist_banner = f"🏛️ *Historical Fact File:* {hc.get('real_name')} ({hc.get('year_and_place')})\n\n"

    text = (
        f"📕 *CASE DOSSIER: {case['title']}*\n\n"
        f"{hist_banner}"
        f"👥 *Suspects Questioned:*\n{suspects_list}\n\n"
        f"🔎 *Gathered Clues:*\n{clues_list}\n\n"
        f"🧠 *Deduction Points Remaining:* `{user.get('deduction_points', 3)}`"
    )

    if isinstance(event, types.CallbackQuery):
        await event.message.answer(text, parse_mode="Markdown")
        await event.answer()
    else:
        await event.answer(text, parse_mode="Markdown")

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
    
    await call.message.answer("🗺️ *Select your destination:*", reply_markup=builder.as_markup(), parse_mode="Markdown")
    await call.answer()

@dp.callback_query(F.data.startswith("goto_"))
async def goto_location(call: types.CallbackQuery):
    new_loc = call.data.replace("goto_", "")
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))
    
    if case:
        case["current_location_id"] = new_loc
        db.save_case(case)
        await render_scene(call.message.chat.id, case, lang)
    await call.answer()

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
        builder.button(text=f"⚖️ Accuse {s['name']}", callback_data=f"finalaccuse_{s['id']}")
    builder.adjust(1)
    
    text = "⚖️ *SUSPECT LINEUP*\nReview your clues carefully. Who is the true culprit?"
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
    summary = case.get("solution", {}).get("summary", "Mystery concluded.")

    if is_correct:
        db.update_user(call.from_user.id, {
            "$inc": {"rank.xp": 60, "deduction_points": 2, "stats.solved": 1},
            "$set": {"current_case_id": None}
        })
        result_text = (
            f"🏆 *CASE SOLVED! MASTER DEDUCTION!*\n\n"
            f"You cracked the case and trapped the true culprit!\n\n"
            f"_{summary}_\n\n"
            f"🎖️ *Rewards:* `+60 XP`, `+2 Deduction Points (🧠)`\n\n"
            f"Send /start to claim your next investigation file!"
        )
    else:
        db.update_user(call.from_user.id, {
            "$inc": {"stats.failed": 1},
            "$set": {"current_case_id": None}
        })
        result_text = (
            f"❌ *WRONGFUL ACCUSATION! CASE COLD.*\n\n"
            f"The real culprit slipped through the net and escaped!\n\n"
            f"_{summary}_\n\n"
            f"Send /start to open another investigation."
        )

    await call.message.answer(result_text, parse_mode="Markdown")
    await call.answer()

# --- FREEFORM AI INTERROGATION / EXPLORATION ---
@dp.message()
async def freeform_chat(message: types.Message):
    if message.text.startswith("/"):
        return

    user = db.get_or_create_user(message.from_user.id)
    lang = user.get("language", "en")
    case = db.get_case(user.get("current_case_id"))

    if not case:
        await message.answer(get_text(lang, "no_case"))
        return

    suspects = case.get("suspects", [])
    matched_suspect = next((s for s in suspects if s["name"].lower() in message.text.lower()), None)
    target_npc = matched_suspect["name"] if matched_suspect else suspects[0]["name"]

    response = await ai.npc_dialogue_response(case, target_npc, message.text, lang)
    await message.answer(f"🗣️ *{target_npc}:*\n{response}", parse_mode="Markdown")

# --- HEARTBEAT WEB SERVER ---
async def handle_ping(request):
    return web.Response(text="Detective Bot is Online & Running!")

async def main():
    print("🚀 Detective Bot is starting up...", flush=True)
    
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"🌐 Heartbeat server listening on port {port}", flush=True)

    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram Polling started! Ready for investigators.", flush=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
