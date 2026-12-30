import os
import json
import random
import urllib.parse
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Cascade list of free Groq models to ensure 100% availability
CANDIDATE_MODELS = [
    "llama-3.1-8b-instant",
    "llama3-8b-8192",
    "llama3-70b-8192",
    "mixtral-8x7b-32768",
    "gemma2-9b-it"
]

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, dark gaslamp cobblestone street, gritty vintage illustration, dramatic lighting, no text, no watermark",
    "cyberpunk": "Cyberpunk neon dark alley, rain reflection, holographic signs, highly detailed concept art, no text, no watermark",
    "true_crime": "Cinematic modern crime scene, forensic atmosphere, dramatic shadows, documentary photography, no text, no watermark",
    "fantasy": "Dark medieval gothic fantasy chamber, ancient grimoire, candlelight, mysterious alchemy, no text, no watermark",
    "horror": "1920s Lovecraftian cosmic horror, eerie dark mist, ominous architecture, dark watercolor, no text, no watermark",
    "scifi": "Abandoned deep space station corridor, flickering red warning lights, realistic sci-fi, no text, no watermark"
}

def generate_image_url(prompt: str, theme: str = "victorian", is_newspaper: bool = False) -> str:
    seed = random.randint(1000, 999999)
    if is_newspaper:
        full_prompt = f"Authentic vintage front page newspaper clipping from 1888, dramatic antique headline print, aged yellowed parchment, historical crime archives photo"
        encoded = urllib.parse.quote(full_prompt)
        return f"https://image.pollinations.ai/prompt/{encoded}?width=800&height=500&model=turbo&nologo=true&enhance=false&seed={seed}"
    else:
        style = THEME_STYLES.get(theme, "noir mystery illustration, no watermark")
        full_prompt = f"{prompt}, {style}"
        encoded = urllib.parse.quote(full_prompt)
        return f"https://image.pollinations.ai/prompt/{encoded}?width=800&height=500&model=turbo&nologo=true&enhance=false&seed={seed}"

# High quality real-world fallback case (Jack the Ripper / Whitechapel 1888)
DEFAULT_REAL_CASE = {
    "title": "The Whitechapel Enigma",
    "introduction": "London, Autumn of 1888. A dense yellow fog clings to the cobblestones of Miller's Court. Scotland Yard has reached an impasse.",
    "is_real_case": True,
    "historical_context": {
        "real_name": "The Autumn of Terror (Whitechapel Murders)",
        "year_and_place": "London, England — 1888",
        "factual_synopsis": "Between August and November 1888, an unidentified serial killer known as Jack the Ripper terrorized the Whitechapel district of London. The case remains one of history's most studied unsolved cold cases.",
        "newspaper_headline": "THE MORNING CHRONICLE: TERROR IN WHITECHAPEL"
    },
    "locations": [
        {
            "id": "loc_1",
            "name": "Miller's Court (Crime Scene)",
            "description": "A dismal, narrow court off Dorset Street. The gas lamp flickers weakly against blood-stained brickwork.",
            "image_prompt": "Victorian London narrow foggy cobblestone alleyway, gas lamp, dark gritty 1888 street",
            "inspections": [
                {"button_text": "Examine Cobblestone Pavement", "clue": "An apron fragment stained with red pigment and surgical chalk."},
                {"button_text": "Inspect the Gas Lamp Post", "clue": "Faint chalk markings resembling an esoteric compass symbol."}
            ]
        },
        {
            "id": "loc_2",
            "name": "Dr. Gull's Private Dispensary",
            "description": "Glass jars filled with amber tinctures line the shelves. A surgical tray sits half-covered with velvet cloth.",
            "image_prompt": "Victorian apothecary and surgical study, bottles, instruments, dark moody atmosphere",
            "inspections": [
                {"button_text": "Search the Surgical Tray", "clue": "An amputating knife made of fine Sheffield steel with a notched blade."},
                {"button_text": "Check the Patient Ledger", "clue": "Several pages from late October have been neatly sliced out with a scalpel."}
            ]
        },
        {
            "id": "loc_3",
            "name": "The Ten Bells Pub",
            "description": "The smell of cheap gin and pipe smoke fills the air. Weary dockworkers speak in hushed whispers.",
            "image_prompt": "Victorian tavern interior, dim candle lights, patrons in vintage coats, smoky pub",
            "inspections": [
                {"button_text": "Question Tavern Keep", "clue": "Witness recalls a tall gentleman in a dark Inverness cape leaving around midnight."}
            ]
        }
    ],
    "suspects": [
        {
            "id": "suspect_1",
            "name": "Dr. Francis Tumblety",
            "role": "Eccentric Herb Doctor",
            "personality": "Arrogant, hostile when questioned, clutches an ebony walking cane.",
            "alibi": "Claims he was lodging at a boarding house near the Strand all night.",
            "is_guilty": True,
            "motive": "Obsessed with anatomical specimens and harbored deep resentment toward Whitechapel locals."
        },
        {
            "id": "suspect_2",
            "name": "Montague Druitt",
            "role": "Barrister & Teacher",
            "personality": "Pale, nervous, speaks in hurried anxious whispers.",
            "alibi": "Was playing cricket in Blackheath that afternoon.",
            "is_guilty": False,
            "motive": "None"
        }
    ],
    "solution": {
        "culprit_id": "suspect_1",
        "summary": "Dr. Tumblety used his medical credentials and disguise to move unnoticed through Whitechapel, matching the anatomical precision of the crimes."
    }
}

async def call_groq_safe(messages: list, response_format_json: bool = True) -> str:
    if not groq_client:
        return ""
    
    for model_name in CANDIDATE_MODELS:
        try:
            kwargs = {
                "model": model_name,
                "messages": messages,
                "temperature": 0.7,
            }
            if response_format_json:
                kwargs["response_format"] = {"type": "json_object"}
            
            resp = await groq_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content
        except Exception as e:
            # Try next available model in cascade
            print(f"⚠️ Model {model_name} failed ({e}), trying next candidate...", flush=True)
            continue
    return ""

async def generate_case_dossier(theme: str, mode: str, language: str, rank_level: int) -> dict:
    is_real = (mode == "real_life")
    
    sys_prompt = f"""You are a master interactive mystery game designer.
Generate a structured, thrilling detective case in JSON format.
Language: {language}
Theme: {theme}
Is Real Historical Case: {is_real}
Difficulty: Level {rank_level}

CRITICAL RULES:
- If 'Is Real Historical Case' is true: Adapt a renowned historical cold case or real crime (e.g. Jack the Ripper, Mary Celeste, Black Dahlia, DB Cooper, Lindbergh kidnapping, Green River, Lizzie Borden). You MUST fill out the 'historical_context' with real facts, actual year, place, and the original vintage newspaper headline.
- Generate at least 3 distinct locations to investigate.
- Generate at least 2 distinct suspects.
- Output ONLY pure JSON. No markdown backticks.

JSON SCHEMA:
{{
  "title": "Case Title",
  "introduction": "Atmospheric introduction to the crime scene.",
  "is_real_case": {str(is_real).lower()},
  "historical_context": {{
    "real_name": "True Historical Case Name",
    "year_and_place": "Year and Location",
    "factual_synopsis": "Factual explanation of the real event.",
    "newspaper_headline": "HISTORICAL GAZETTE: HEADLINE"
  }} if {str(is_real).lower()} else null,
  "locations": [
    {{
      "id": "loc_1",
      "name": "Location Name",
      "description": "Atmospheric setting description.",
      "image_prompt": "Scene visual prompt for image generation",
      "inspections": [
        {{"button_text": "Examine Desk", "clue": "Found a torn letter"}},
        {{"button_text": "Inspect Wardrobe", "clue": "Found muddy boots"}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Second Location",
      "description": "Atmospheric description.",
      "image_prompt": "Visual prompt for second location",
      "inspections": [
        {{"button_text": "Check Bookshelf", "clue": "Found a hidden key"}}
      ]
    }},
    {{
      "id": "loc_3",
      "name": "Third Location",
      "description": "Atmospheric description of 3rd place.",
      "image_prompt": "Visual prompt for third location",
      "inspections": [
        {{"button_text": "Search Crate", "clue": "Found bloodied signet ring"}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Suspect Name",
      "role": "Role / Relationship",
      "personality": "Mannerisms and voice tone",
      "alibi": "Their claim",
      "is_guilty": true,
      "motive": "Hidden motive"
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect",
      "role": "Role",
      "personality": "Tone",
      "alibi": "Alibi",
      "is_guilty": false,
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full revelation explaining how the detective cracked the mystery."
  }}
}}"""

    result_raw = await call_groq_safe([{"role": "system", "content": sys_prompt}], response_format_json=True)
    if result_raw:
        try:
            data = json.loads(result_raw)
            if "locations" in data and len(data["locations"]) >= 2 and "suspects" in data:
                return data
        except Exception as e:
            print(f"❌ JSON Parse error: {e}", flush=True)

    # Use rich default if generation fails
    return DEFAULT_REAL_CASE

async def judge_custom_investigation(case_data: dict, current_loc_name: str, user_action: str, language: str) -> str:
    """Evaluates arbitrary user text search like 'look under carpet' or 'smash the clock'."""
    prompt = f"""You are the Game Master in a detective RPG.
Current Scene: {current_loc_name}
Case: {case_data.get('title')}
Detective's Action: "{user_action}"
Language: {language}

Evaluate what the detective discovers based on this realistic action.
If it's clever or examines something relevant, reveal an atmospheric detail or subtle clue.
If they search somewhere empty, describe what they find realistically (dust, empty drawer, cobwebs).
Keep response to 2 sentences. Include actions in *asterisks*."""

    resp = await call_groq_safe([{"role": "system", "content": prompt}], response_format_json=False)
    return resp or "*You search carefully, but find nothing of immediate significance.*"

async def npc_dialogue_response(case_data: dict, npc_name: str, user_message: str, language: str) -> str:
    suspect_info = next((s for s in case_data.get("suspects", []) if s["name"].lower() == npc_name.lower()), None)
    
    context = f"""You are roleplaying as {npc_name} in a {case_data.get('theme', 'mystery')} investigation.
Role: {suspect_info.get('role', 'Witness') if suspect_info else 'Witness'}
Personality: {suspect_info.get('personality', 'Reserved') if suspect_info else 'Neutral'}
Guilty: {suspect_info.get('is_guilty', False) if suspect_info else False}
Language: {language}

Answer the detective realistically in character. Keep it under 3 sentences. Include physical gestures in *asterisks*."""

    resp = await call_groq_safe([
        {"role": "system", "content": context},
        {"role": "user", "content": user_message}
    ], response_format_json=False)
    return resp or "*Glances away nervously, refusing to answer.*"

async def get_ai_hint(case_data: dict, language: str) -> str:
    prompt = f"""You are the Detective's inner intuition. 
Case: {case_data.get('title')}
Guilty Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a clever, atmospheric one-sentence deduction hint pointing toward the true discrepancy without naming the killer outright."""

    resp = await call_groq_safe([{"role": "system", "content": prompt}], response_format_json=False)
    return resp or "Cross-reference the alibis with the physical evidence found at the crime scene."
