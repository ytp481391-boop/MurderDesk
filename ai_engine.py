import os
import json
import random
import urllib.parse
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Ultra-fast model available on all Groq accounts
AI_MODEL = "llama-3.1-8b-instant"

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, gaslamp street, vintage dark illustration, dramatic lighting",
    "cyberpunk": "Cyberpunk 2099 neon dark city, rainy alleyway, holographic lights, concept art",
    "true_crime": "Moody modern crime scene, forensic atmosphere, cinematic photography, dramatic shadows",
    "fantasy": "Dark medieval fantasy alchemy chamber, candlelight, ancient grimoire, gothic mystery",
    "horror": "1920s Lovecraftian cosmic horror, eerie mist, ominous ancient architecture, dark watercolor",
    "scifi": "Abandoned deep space station corridor, flickering emergency lights, cold sci-fi atmosphere"
}

def generate_image_url(prompt: str, theme: str = "victorian", is_newspaper: bool = False) -> str:
    if is_newspaper:
        full_prompt = f"Vintage yellowed newspaper front page clipping, dramatic headline, vintage print, gritty archive document, {prompt}"
    else:
        style = THEME_STYLES.get(theme, "noir mystery illustration")
        full_prompt = f"{prompt}, {style}, highly detailed, cinematic, atmospheric"
    
    encoded = urllib.parse.quote(full_prompt)
    seed = random.randint(1, 999999)
    return f"https://image.pollinations.ai/prompt/{encoded}?width=800&height=500&model=turbo&nologo=true&seed={seed}"

DEFAULT_FALLBACK_CASE = {
    "title": "The Vanishing at Blackwood Manor",
    "introduction": "Rain lashes against the stained glass windows. Lord Blackwood's study door was found locked from inside.",
    "is_real_case": False,
    "historical_context": None,
    "locations": [
        {
            "id": "loc_1",
            "name": "The Private Study",
            "description": "Candles flicker in the draft. An overturned silver goblet stains the Persian rug crimson.",
            "image_prompt": "Victorian dark study room, overturned goblet, antique mahogany desk, rainy window",
            "inspections": [
                {"button_text": "Examine the Desk Drawer", "clue": "A hidden compartment containing a burnt telegram."},
                {"button_text": "Inspect the Silver Goblet", "clue": "Traces of bitter-scented white powder along the rim."}
            ]
        },
        {
            "id": "loc_2",
            "name": "The Foggy Courtyard",
            "description": "Wet gravel and thick mist obscure the carriage tracks leading to the locked iron gates.",
            "image_prompt": "Victorian manor courtyard, dense fog, iron gates, cobblestone path at night",
            "inspections": [
                {"button_text": "Inspect Carriage Tracks", "clue": "One set of wheel ruts is drastically deeper than the other."}
            ]
        }
    ],
    "suspects": [
        {
            "id": "suspect_1",
            "name": "Jonathan Vance",
            "role": "The Secretary",
            "personality": "Twitches his fingers nervously and checks his pocket watch repeatedly.",
            "alibi": "Claims he was cataloging ledgers in the library.",
            "is_guilty": True,
            "motive": "Was caught forging the family will and stood to lose everything."
        },
        {
            "id": "suspect_2",
            "name": "Lady Clara",
            "role": "The Heiress",
            "personality": "Aloof, disdainful, answers questions with icy brevity.",
            "alibi": "Was taking tea in the drawing room.",
            "is_guilty": False,
            "motive": "None"
        }
    ],
    "solution": {
        "culprit_id": "suspect_1",
        "summary": "Jonathan Vance slipped poison into the goblet before attempting to destroy the incriminating ledger."
    }
}

async def generate_case_dossier(theme: str, mode: str, language: str, rank_level: int) -> dict:
    if not groq_client:
        return DEFAULT_FALLBACK_CASE

    is_real = (mode == "real_life")
    
    sys_prompt = f"""You are a master mystery game architect.
Generate a complete interactive mystery dossier in JSON format.
Language: {language}
Theme: {theme}
Is Real Historical Case: {is_real}
Difficulty Level: {rank_level}

RULES:
- If Is Real Historical Case is TRUE: Pick an authentic, famous real-life cold case or historical crime fitting the genre (e.g., Jack the Ripper, Mary Celeste, Black Dahlia, Lindbergh case, Hinterkaifeck, DB Cooper). You MUST populate the 'historical_context' object with real historical facts, year, location, and the genuine newspaper headline from that era.
- If FALSE: Invent a completely original fictional murder mystery. Leave 'historical_context' as null.

Output ONLY valid raw JSON with this exact structure (no markdown, no backticks):
{{
  "title": "Case Title",
  "introduction": "Atmospheric introduction to the crime scene.",
  "is_real_case": {str(is_real).lower()},
  "historical_context": {{
    "real_name": "True Historical Case Name",
    "year_and_place": "e.g., London, 1888",
    "factual_synopsis": "2-3 sentences explaining the real-life historical incident and where this case is derived from.",
    "newspaper_headline": "Authentic newspaper front page title (e.g., THE MORNING CHRONICLE: MYSTERY IN WHITECHAPEL)",
    "newspaper_image_prompt": "Victorian front page newspaper with bold headline about the crime, sepia vintage paper"
  }} if {str(is_real).lower()} else null,
  "locations": [
    {{
      "id": "loc_1",
      "name": "Primary Scene Name",
      "description": "2-3 sentences describing the atmosphere and setting.",
      "image_prompt": "Visual prompt for scene generation",
      "inspections": [
        {{"button_text": "Inspect the Desk", "clue": "Found a torn burnt letter"}},
        {{"button_text": "Examine the Safe", "clue": "Found lockpick scratches"}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Secondary Location Name",
      "description": "Atmospheric description of secondary scene.",
      "image_prompt": "Visual prompt for second location",
      "inspections": [
        {{"button_text": "Search the Cabinet", "clue": "Found a blood-stained glove"}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Full Suspect Name",
      "role": "Role / Relationship",
      "personality": "Mannerisms and voice tone",
      "alibi": "Their excuse",
      "is_guilty": true,
      "motive": "Exact hidden motive"
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect Name",
      "role": "Role",
      "personality": "Behavior and tone",
      "alibi": "Their excuse",
      "is_guilty": false,
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full conclusion solving the case and revealing the truth."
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
        return "*Looks at you nervously, fidgeting in silence.*"
    
    suspect_info = next((s for s in case_data.get("suspects", []) if s["name"].lower() == npc_name.lower()), None)
    
    context = f"""You are roleplaying as {npc_name} in a {case_data.get('theme', 'mystery')} case.
Role: {suspect_info.get('role', 'Witness') if suspect_info else 'Witness'}
Personality: {suspect_info.get('personality', 'Reserved') if suspect_info else 'Neutral'}
Guilty: {suspect_info.get('is_guilty', False) if suspect_info else False}
Language: {language}

React realistically to the detective. Keep your response under 3 sentences. Include physical actions in *asterisks*."""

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
        return "*Glances away, refusing to say another word.*"

async def get_ai_hint(case_data: dict, language: str) -> str:
    if not groq_client:
        return "Examine the remaining items in the room for overlooked clues."
    
    prompt = f"""You are the Detective's intuition. 
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle, atmospheric one-sentence deduction hint without revealing the culprit directly."""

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
        return "Trust your instincts and cross-examine the clues you have collected."
