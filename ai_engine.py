import os
import json
import urllib.parse
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Universal fast model available on all Groq free accounts
AI_MODEL = "llama-3.1-8b-instant"

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, gaslamp street, vintage dark illustration, dramatic lighting",
    "cyberpunk": "Cyberpunk 2099 neon dark city, rainy alleyway, holographic lights, concept art",
    "true_crime": "Moody modern crime scene, forensic atmosphere, cinematic photography, dramatic shadows",
    "fantasy": "Dark medieval fantasy alchemy chamber, candlelight, ancient grimoire, gothic mystery",
    "horror": "1920s Lovecraftian cosmic horror, eerie mist, ominous ancient architecture, dark watercolor",
    "scifi": "Abandoned deep space station corridor, flickering emergency lights, cold sci-fi atmosphere"
}

def generate_image_url(prompt: str, theme: str = "victorian") -> str:
    style = THEME_STYLES.get(theme, "noir mystery illustration")
    full_prompt = f"{prompt}, {style}, 8k quality, masterpiece"
    encoded = urllib.parse.quote(full_prompt)
    return f"https://image.pollinations.ai/prompt/{encoded}?width=800&height=500&nologo=true"

DEFAULT_FALLBACK_CASE = {
    "title": "The Vanishing at the Office",
    "introduction": "An unsettling silence hangs over the scene. The room was left in disarray.",
    "locations": [
        {
            "id": "loc_1",
            "name": "The Private Office",
            "description": "Rain taps against the tall sash window. An unfinished letter rests beside a knocked-over inkwell.",
            "image_prompt": "Victorian study room, dark desk, candle, rain outside",
            "key_clues": ["A torn letter with encrypted handwriting"],
            "inspections": [
                {"button_text": "Examine the Desk Drawer", "clue": "A hidden drawer containing a brass key."},
                {"button_text": "Inspect the Bookshelf", "clue": "A hollowed-out book containing a pocket ledger."}
            ]
        },
        {
            "id": "loc_2",
            "name": "The Back Alley",
            "description": "Cold fog clings to the wet cobblestones behind the building.",
            "image_prompt": "Dark foggy Victorian cobblestone alleyway at night",
            "key_clues": ["Muddy footprints leading toward the river"],
            "inspections": [
                {"button_text": "Search the Garbage Bin", "clue": "A discarded signet ring stained with oil."}
            ]
        }
    ],
    "suspects": [
        {
            "id": "suspect_1",
            "name": "Silas Vance",
            "role": "Chief Clerk",
            "personality": "Nervous, keeps adjusting his spectacles, avoids eye contact.",
            "alibi": "Claims he was at the archives all evening.",
            "is_guilty": True,
            "motive": "Was embezzling funds and was about to be audited."
        },
        {
            "id": "suspect_2",
            "name": "Evelyn Reed",
            "role": "Business Partner",
            "personality": "Cold, calculated, speaks with sharp precision.",
            "alibi": "Was dining with clients across town.",
            "is_guilty": False,
            "motive": "None"
        }
    ],
    "solution": {
        "culprit_id": "suspect_1",
        "summary": "Silas Vance staged the disappearance after discovering the audit ledgers."
    }
}

async def generate_case_dossier(theme: str, mode: str, language: str, rank_level: int) -> dict:
    if not groq_client:
        return DEFAULT_FALLBACK_CASE

    sys_prompt = f"""You are a master mystery RPG architect. 
Generate a complete structured mystery case in JSON format.
Language: {language}
Theme: {theme}
Mode: {mode} (If 'real_life', adapt a famous historical/real cold case. If 'fictional', invent an original story).
Difficulty Level: {rank_level}

Output ONLY valid raw JSON with this exact structure (no markdown, no backticks):
{{
  "title": "Case Title",
  "introduction": "Introductory scene description.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "Location 1 Name",
      "description": "Atmospheric description.",
      "image_prompt": "Visual prompt for image generation",
      "key_clues": ["Clue 1"],
      "inspections": [
        {{"button_text": "Inspect the Desk", "clue": "Found a torn burnt telegram"}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Location 2 Name",
      "description": "Atmospheric description of location 2.",
      "image_prompt": "Visual prompt for location 2",
      "key_clues": ["Clue 2"],
      "inspections": [
        {{"button_text": "Search the Crate", "clue": "Found a bloodstained signet ring"}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Full Name",
      "role": "Role / Relationship",
      "personality": "Mannerisms and tone",
      "alibi": "Their excuse",
      "is_guilty": true,
      "motive": "Hidden motive"
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect Name",
      "role": "Role",
      "personality": "Tone",
      "alibi": "Alibi",
      "is_guilty": false,
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full conclusion explanation."
  }}
}}"""

    try:
        response = await groq_client.chat.completions.create(
            model=AI_MODEL,
            messages=[{"role": "system", "content": sys_prompt}],
            temperature=0.7,
            response_format={"type": "json_object"}
        )
        content = response.choices[0].message.content
        data = json.loads(content)
        if "locations" in data and len(data["locations"]) > 0 and "suspects" in data:
            return data
        return DEFAULT_FALLBACK_CASE
    except Exception as e:
        print(f"❌ Error generating case with Groq: {e}", flush=True)
        return DEFAULT_FALLBACK_CASE

async def npc_dialogue_response(case_data: dict, npc_name: str, user_message: str, language: str) -> str:
    if not groq_client:
        return "*Looks nervous and remains quiet.*"
    
    suspect_info = next((s for s in case_data.get("suspects", []) if s["name"].lower() == npc_name.lower()), None)
    
    context = f"""You are roleplaying as {npc_name} in a {case_data.get('theme', 'mystery')} case.
Role: {suspect_info.get('role', 'Witness') if suspect_info else 'Witness'}
Personality: {suspect_info.get('personality', 'Reserved') if suspect_info else 'Neutral'}
Guilty: {suspect_info.get('is_guilty', False) if suspect_info else False}
Language: {language}

Maintain your persona strictly. React realistically to the detective's questions. 
Keep your response under 3 sentences. Include physical actions in *asterisks*."""

    try:
        response = await groq_client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {"role": "system", "content": context},
                {"role": "user", "content": user_message}
            ],
            temperature=0.8,
            max_tokens=200
        )
        return response.choices[0].message.content
    except Exception as e:
        print(f"❌ Error in NPC chat: {e}", flush=True)
        return "*Glances around nervously, unwilling to speak further.*"

async def get_ai_hint(case_data: dict, language: str) -> str:
    if not groq_client:
        return "Search the current scene carefully for unnoticed clues."
    
    prompt = f"""You are the Detective's intuition. 
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle, atmospheric one-sentence deduction hint."""

    try:
        response = await groq_client.chat.completions.create(
            model=AI_MODEL,
            messages=[{"role": "system", "content": prompt}],
            temperature=0.6,
            max_tokens=100
        )
        return response.choices[0].message.content
    except Exception as e:
        print(f"❌ Error getting AI hint: {e}", flush=True)
        return "Trust your instincts and cross-examine the clues you have already gathered."
