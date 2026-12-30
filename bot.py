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
        "welcome": "🕵️ *The Detective's Guild*\nWelcome, Investigator. Choose mystery mode:",
        "real": "📜 Historical / Real Case",
        "fiction": "🎲 Fictional Mystery",
        "pick_theme": "🎩 Select your case theme:",
        "notebook_btn": "📓 Notebook",
        "hint_btn": "🧠 Deduction Hint",
        "accuse_btn": "⚖️ Accuse Suspect",
        "travel_btn": "🗺️ Travel",
        "inspect_btn": "🔍 Inspect",
        "clues_label": "Key clues found",
        "no_case": "You do not have an active investigation. Send /start to begin a new case!"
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
        "inspect_btn": "🔍 जांच करें",
        "clues_label": "मिले सुराग",
        "no_case": "कोई सक्रिय केस नहीं है। नया केस शुरू करने के लिए /start भेजें!"
    },
    "ru": {
        "welcome": "🕵️ *Гильдия Детективов*\nДобро пожаловать, следователь. Выберите режим:",
        "real": "📜 Историческое дело",
        "fiction": "🎲 Вымышленная тайна",
        "pick_theme": "🎩 Выберите тематику дела:",
        "notebook_btn": "📓 Записная книжка",
        "hint_btn": "🧠 Подсказка",
        "accuse_btn": "⚖️ Выдвинуть обвинение",
        "travel_btn": "🗺️ Переместиться",
        "inspect_btn": "🔍 Осмотреть",
        "clues_label": "Найдено улик",
        "no_case": "У вас нет активного расследования. Отправьте /start чтобы начать!"
    }
}

def get_text(lang: str, key: str) -> str:
    return LOCALES.get(lang, LOCALES["en"]).get(key, LOCALES["en"].get(key, ""))

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user = db.get_or_create_user(message.from_user.id, message.from_user.full_name)
    lang = user.get("language", "en") if user else "en"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🇬🇧 English", callback_data="lang_en"),
            InlineKeyboardButton(text="🇮🇳 हिन्दी", callback_data="lang_hi"),
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang_ru")
        ]
    ])
    await message.answer("🌐 Choose your preferred language / भाषा चुनें / Выберите язык:", reply_markup=kb)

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
    lang = user.get("language", "en")
    rank_level = user.get("rank", {}).get("level", 1)

    loading_msg = await call.message.answer("⏳ *Generating investigation files & crime scene...*", parse_mode="Markdown")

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
    
    await loading_msg.delete()
    await render_scene(call.message.chat.id, dossier, lang)

async def render_scene(chat_id: int, case: dict, lang: str):
    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), case["locations"][0])
    
    total_clues = len(loc.get("key_clues", [])) + len(loc.get("inspections", []))
    found_in_loc = len([c for c in case.get("found_clues", []) if c.get("loc_id") == loc_id])

    caption = (
        f"🏛️ *{loc['name']}*\n\n"
        f"{loc['description']}\n\n"
        f"🔍 *{get_text(lang, 'clues_label')}:* `{found_in_loc}/{total_clues}`\n"
    )

    builder = InlineKeyboardBuilder()
    
    for idx, insp in enumerate(loc.get("inspections", [])):
        builder.button(text=f"🔎 {insp['button_text']}", callback_data=f"inspect_{idx}")
    
    builder.button(text=get_text(lang, "travel_btn"), callback_data="menu_travel")
    builder.button(text=get_text(lang, "notebook_btn"), callback_data="menu_notebook")
    builder.button(text=f"{get_text(lang, 'hint_btn')} (1 🧠)", callback_data="action_hint")
    builder.button(text=get_text(lang, "accuse_btn"), callback_data="menu_accuse")
    builder.adjust(1, 2, 2)

    image_url = ai.generate_image_url(loc.get("image_prompt", loc["name"]), case.get("theme", "victorian"))
    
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
        return
        
    loc_id = case.get("current_location_id")
    loc = next((l for l in case.get("locations", []) if l["id"] == loc_id), None)
    
    if loc and idx < len(loc.get("inspections", [])):
        item = loc["inspections"][idx]
        clue_text = item["clue"]
        
        if not any(c.get("text") == clue_text for c in case.get("found_clues", [])):
            case["found_clues"].append({"loc_id": loc_id, "text": clue_text})
            db.save_case(case)
            
        await call.answer(f"🔎 Found: {clue_text}", show_alert=True)
    else:
        await call.answer("Nothing of note found.")

@dp.callback_query(F.data == "action_hint")
async def give_hint(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    lang = user.get("language", "en")
    points = user.get("deduction_points", 0)

    if points < 1:
        await call.answer("❌ You don't have enough deduction points (🧠)!", show_alert=True)
        return

    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    db.update_user(call.from_user.id, {"$inc": {"deduction_points": -1}})
    hint = await ai.get_ai_hint(case, lang)
    await call.message.answer(f"🧠 *Intuition / Hint:*\n_{hint}_", parse_mode="Markdown")
    await call.answer()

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
    suspects_list = "\n".join([f"👤 *{s['name']}* ({s['role']})" for s in case.get("suspects", [])])

    text = (
        f"📕 *Case Notebook: {case['title']}*\n\n"
        f"📌 *Suspects:*\n{suspects_list}\n\n"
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
            builder.button(text=f"🚶 Head to {loc['name']}", callback_data=f"goto_{loc['id']}")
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
async def accuse_menu(call: types.CallbackQuery):
    user = db.get_or_create_user(call.from_user.id)
    case = db.get_case(user.get("current_case_id"))
    if not case:
        return

    builder = InlineKeyboardBuilder()
    for s in case.get("suspects", []):
        builder.button(text=f"⚖️ Accuse {s['name']}", callback_data=f"finalaccuse_{s['id']}")
    builder.adjust(1)
    
    await call.message.answer("⚖️ *Who is the true culprit? Make your final decision:*", reply_markup=builder.as_markup(), parse_mode="Markdown")
    await call.answer()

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
            "$inc": {"rank.xp": 50, "deduction_points": 2, "stats.solved": 1},
            "$set": {"current_case_id": None}
        })
        result_text = f"🏆 *CASE SOLVED! MASTER DEDUCTION!*\n\nYou correctly identified the culprit!\n\n_{summary}_\n\n🎖️ *Reward:* +50 XP, +2 Deduction Points (🧠)"
    else:
        db.update_user(call.from_user.id, {
            "$inc": {"stats.failed": 1},
            "$set": {"current_case_id": None}
        })
        result_text = f"❌ *WRONGFUL ACCUSATION! CASE FAILED.*\n\nThe real culprit got away in the shadows!\n\n_{summary}_\n\nSend /start to take on another case."

    await call.message.answer(result_text, parse_mode="Markdown")
    await call.answer()

@dp.message()
async def freeform_chat(message: types.Message):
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

# --- HEARTBEAT SERVER ---
async def handle_ping(request):
    return web.Response(text="Detective Bot is Online & Running!")

async def main():
    print("🚀 Detective Bot is starting up...", flush=True)
    
    # 1. Start web server for cloud host health checks
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"🌐 Heartbeat server listening on port {port}", flush=True)

    # 2. Reset webhooks
    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram Polling started! Waiting for messages...", flush=True)

    # 3. Start Telegram polling
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
