"""
strings.py - Player-facing text for MurderDesk.

ACTIVE_LANGUAGES are the languages players can choose right now.
Every other language shows "Coming soon" in the menu and sends the coming-soon notice.
To enable a language later: add its full text table to TEXT, then add its code to ACTIVE_LANGUAGES.
"""

DEFAULT_LANGUAGE = "en"

# (code, button label)
LANGUAGES = [
    ("en", "🇬🇧 English"),
    ("hi", "🇮🇳 हिन्दी"),
    ("ru", "🇷🇺 Русский"),
    ("es", "🇪🇸 Español"),
    ("fr", "🇫🇷 Français"),
    ("de", "🇩🇪 Deutsch"),
    ("pt", "🇧🇷 Português"),
]

# Only these languages are playable right now.
ACTIVE_LANGUAGES = {"en"}

TEXT = {
    "en": {
        # Language and setup
        "choose_language": "🌐 *Select your language:*",
        "coming_soon": (
            "🚧 *Coming soon.*\n"
            "Only English is available right now.\n\n"
            "_हिंदी में coming soon._"
        ),
        "choose_setting": "🎩 *Select your investigation setting:*",
        "case_loading": "⏳ *Constructing crime scene, autopsy reports & forensic timelines...*",
        "case_error": "⚠️ Could not load the investigation. Please choose a theme again!",
        "case_briefing": (
            "🚨 *CASE BRIEFING: {title}*\n\n"
            "📅 *Incident Time:* {date}\n"
            "📋 *Coroner's Findings:* {coroner}\n\n"
            "📌 *Case Background:* {summary}"
        ),
        "ongoing": "💼 *Ongoing Investigation:* _{title}_\nWhat is your directive, Inspector?",
        "resume": "🕵️ Resume Investigation",
        "close_case": "📁 Close This Case",
        "no_case": "No active investigation found. Send /start to begin a new case!",
        "no_case_to_close": "No active case to close. Send /start to begin one!",

        # Buttons
        "back_to_room": "🔙 Back to Room",
        "interrogate": "👥 Interrogate",
        "travel": "🗺️ Travel",
        "wall": "🧶 Investigation Wall",
        "hint_button": "🧠 Hint (1 🧠)",
        "accuse_button": "⚖️ Accuse",
        "abandon_yes": "✅ Yes, close the file",

        # Room
        "room_caption": (
            "🏛️ *CURRENT LOCATION: {name}*\n\n"
            "{description}\n\n"
            "🔍 *Documented Findings:* `{found}/{total}`\n\n"
            "💬 {type_hint}"
        ),
        "type_hint": "Type any action (e.g. _check the safe_) to investigate this room.",
        "new_evidence": "🔎 *New evidence logged:*",
        "already_noted": "📎 *Already in your notebook:*",
        "no_clue_prefix": "🔍 *Physical Investigation:*",
        "elsewhere": "🧭 *That lead belongs elsewhere.* Travel to *{place}* to pursue it.",

        # Interrogation
        "pick_suspect": "👥 *Select a suspect to question:*",
        "interrogation_header": (
            "👤 *INTERROGATION ROOM: {name}*\n"
            "🎭 *Role:* {role}\n"
            "👁️ *Appearance:* {appearance}\n\n"
            "💬 Type your questions in chat. Confront them with evidence you have found."
        ),

        # Travel
        "pick_destination": "🗺️ *Select your destination on the precinct map:*",

        # Wall
        "wall_caption": (
            "📌 *INVESTIGATION WALL*\n"
            "🧶 Evidence pinned: `{count}`\n"
            "👥 Suspects: {suspects}"
        ),
        "no_clues_yet": "_No documented clues yet._",

        # Hint
        "hint_title": "🧠 *Detective's Intuition:*",
        "hint_points_left": "*(Points Remaining: {points} 🧠)*",
        "hint_nothing_left": "🧠 *Nothing left to suggest.* Every documented lead is already on your wall.",
        "hint_no_points": "❌ You don't have enough deduction points (🧠)!",

        # Accusation
        "prosecutor_desk": (
            "⚖️ *PROSECUTOR'S DESK*\n"
            "Review the timeline, the wall and the contradictions. Who committed this murder?"
        ),
        "warrant": "⚖️ Issue Warrant for {name}",
        "case_cracked": "🏆 *CASE CRACKED! MASTER DEDUCTION!*",
        "wrongful_arrest": (
            "❌ *WRONGFUL ARREST!*\n\n"
            "{name} is taken into custody, but the real killer is still at large. "
            "The case is cold. Check the Investigation Wall, then /start to open a new case."
        ),

        # Abandon
        "abandon_confirm": "📁 *Close this case?* It will be filed as unsolved.",
        "case_closed": (
            "📂 *Case closed.* The file goes to the archives.\n\n"
            "Choose your next investigation setting:"
        ),

        # Newspaper captions
        "newspaper_caption": "🗞️ *Special edition*",
        "photo_pictured": "PICTURED: {name}",
        "photo_artist": "ARTIST'S IMPRESSION",
        "photo_file": "FILE PHOTO",

        # Profile
        "profile": (
            "🎖️ *DETECTIVE BADGE & DOSSIER*\n\n"
            "👤 *Investigator:* {name}\n"
            "⭐ *Rank:* Level {level} — *{title}*\n"
            "📈 *Experience:* `{xp} XP`\n"
            "🧠 *Deduction Points:* `{points}`\n\n"
            "📊 *Solved Inquiries:* `{solved}`\n"
            "❌ *Cold Cases:* `{failed}`"
        ),

        # Help
        "help": (
            "🔍 *DETECTIVE INVESTIGATION MANUAL:*\n\n"
            "• /start - Begin or resume an inquiry\n"
            "• /notebook - Open the Investigation Wall\n"
            "• /profile - Check rank & record\n"
            "• /hint - Spend 1 deduction point for a hint\n"
            "• /accuse - Open the prosecutor's desk\n"
            "• /abandon - Close current case\n\n"
            "💬 *SANDBOX INVESTIGATION:*\n"
            "Type any action in the room, or talk to a suspect once you are in the interrogation room."
        ),
    },
}


def is_active(lang: str) -> bool:
    return lang in ACTIVE_LANGUAGES


def language_buttons():
    """Rows of (button text, callback data) for the language menu. Inactive languages show Coming soon."""
    rows = []
    for code, label in LANGUAGES:
        text = label if is_active(code) else f"{label} · Coming soon"
        rows.append((text, f"lang_{code}"))
    return rows


def t(key: str, lang: str = DEFAULT_LANGUAGE, **kwargs) -> str:
    """Return the text for key in lang. Inactive or missing languages fall back to English."""
    lang = lang if is_active(lang) else DEFAULT_LANGUAGE
    table = TEXT.get(lang, TEXT[DEFAULT_LANGUAGE])
    template = table.get(key) or TEXT[DEFAULT_LANGUAGE].get(key, key)
    return template.format(**kwargs) if kwargs else template
