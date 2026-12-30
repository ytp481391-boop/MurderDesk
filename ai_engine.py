import os
import json
import urllib.parse
from groq import Groq

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, gaslamp street, vintage dark illustration, dramatic lighting",
    "cyberpunk": "Cyberpunk 2099 neon dark city, rainy alleyway, holographic lights, highly detailed concept art",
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

async def generate_case_dossier(theme: str, mode: str, language: str, rank_level: int) -> dict:
    if not groq_client:
        return {}

    sys_prompt = f"""You are a master mystery game architect. 
Generate a complete structured mystery case in JSON format.
Language: {language}
Theme: {theme}
Mode: {mode} (If 'real_life', adapt a famous historical/real cold case or crime. If 'fictional', invent an original story).
Difficulty Level: {rank_level}

Output ONLY valid raw JSON with this exact structure (no markdown, no backticks):
{{
  "title": "Case Title",
  "introduction": "Introductory scene description setting the atmosphere and victim.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "Location Name",
      "description": "Atmospheric description of the place.",
      "image_prompt": "Visual prompt describing this room/place",
      "key_clues": ["Clue 1 description", "Clue 2 description"],
      "inspections": [
        {{"button_text": "Inspect the Desk", "clue": "Found a torn burnt telegram"}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Second Location",
      "description": "Description of second location.",
      "image_prompt": "Visual prompt for location 2",
      "key_clues": ["Clue 3 description"],
      "inspections": [
        {{"button_text": "Search the Crate", "clue": "Found a bloodstained signet ring"}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Full Name",
      "role": "Relationship/Role",
      "personality": "Tone, mannerisms, secret fear",
      "alibi": "Their public excuse",
      "is_guilty": true,
      "motive": "Exact hidden motive for the crime"
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect Name",
      "role": "Role",
      "personality": "Tone and behavior",
      "alibi": "Their excuse",
      "is_guilty": false,
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full revelation of how and why the crime happened."
  }}
}}"""

    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "system", "content": sys_prompt}],
        temperature=0.7,
        response_format={"type": "json_object"}
    )
    
    return json.loads(response.choices[0].message.content)

async def npc_dialogue_response(case_data: dict, npc_name: str, user_message: str, language: str) -> str:
    if not groq_client:
        return "..."
    
    suspect_info = next((s for s in case_data.get("suspects", []) if s["name"].lower() == npc_name.lower()), None)
    
    context = f"""You are roleplaying as {npc_name} in a {case_data.get('theme')} mystery case.
Role: {suspect_info.get('role', 'Witness') if suspect_info else 'Witness'}
Personality: {suspect_info.get('personality', 'Reserved') if suspect_info else 'Neutral'}
Guilty: {suspect_info.get('is_guilty', False) if suspect_info else False}
Language: {language}

Maintain your persona strictly. React realistically to the detective's questions. 
Keep your response atmospheric, immersive, and under 4 sentences. Include actions in *asterisks*."""

    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {"role": "system", "content": context},
            {"role": "user", "content": user_message}
        ],
        temperature=0.8,
        max_tokens=250
    )
    return response.choices[0].message.content

async def get_ai_hint(case_data: dict, language: str) -> str:
    if not groq_client:
        return "Search the current scene carefully for unnoticed clues."
    
    prompt = f"""You are the Detective's inner intuition. 
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle, atmospheric one-sentence deduction hint without giving away the whole answer immediately."""

    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "system", "content": prompt}],
        temperature=0.6,
        max_tokens=100
    )
    return response.choices[0].message.content