import os
import json
import random
import urllib.parse
import asyncio
from groq import AsyncGroq
import google.generativeai as genai

# Setup Google Gemini
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
    gemini_model = genai.GenerativeModel("gemini-1.5-flash")
else:
    gemini_model = None

# Setup Groq as backup
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

GROQ_MODELS = ["llama-3.1-8b-instant", "llama3-8b-8192", "mixtral-8x7b-32768"]

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, dark gaslamp cobblestone street, gritty vintage illustration, dramatic lighting",
    "cyberpunk": "Cyberpunk 2099 neon dark rain-slicked city, holographic signs, highly detailed concept art",
    "true_crime": "Cinematic modern crime scene, forensic atmosphere, dramatic shadows, authentic photography",
    "fantasy": "Dark medieval gothic fantasy chamber, ancient grimoire, candlelight, mysterious alchemy",
    "horror": "1920s Lovecraftian cosmic horror, eerie dark mist, ominous architecture, dark watercolor",
    "scifi": "Abandoned deep space station corridor, flickering red warning lights, realistic sci-fi"
}

def generate_image_url(prompt: str, theme: str = "victorian", mode: str = "scene") -> str:
    seed = random.randint(1000, 999999)
    
    if mode == "newspaper":
        full_prompt = f"Vintage yellowed newspaper front page clipping from {prompt}, authentic headline print, aged archival paper, historic crime photograph, masterpiece, highly detailed, photorealistic"
    elif mode == "portrait":
        full_prompt = f"Photorealistic gritty character portrait of a {prompt}, atmospheric dramatic lighting, highly detailed face, authentic period clothing, cinematic composition"
    elif mode == "evidence_board":
        # The visual corkboard with red yarn and pins
        full_prompt = f"Detective investigation corkboard wall, pinned polaroid photos of suspects, red yarn string connecting evidence notes pushpins, handwritten case index cards, forensic timeline map, dramatic noir detective office shadows, 8k quality masterpiece"
    else:
        style = THEME_STYLES.get(theme, "cinematic detective scene")
        full_prompt = f"{prompt}, {style}, highly detailed, wide shot, atmospheric environment"

    encoded = urllib.parse.quote(full_prompt)
    # Strictly configured parameters to eliminate watermarks, logos, and placeholders
    return f"https://image.pollinations.ai/prompt/{encoded}?width=900&height=550&model=turbo&nologo=true&enhance=false&seed={seed}"

async def call_ai(prompt: str, response_format_json: bool = True) -> str:
    """Uses Gemini 1.5 Flash as primary engine, falls back to Groq if needed."""
    # 1. Primary: Gemini 1.5 Flash
    if gemini_model:
        try:
            loop = asyncio.get_event_loop()
            kwargs = {}
            if response_format_json:
                kwargs["generation_config"] = {"response_mime_type": "application/json"}
            
            res = await loop.run_in_executor(None, lambda: gemini_model.generate_content(prompt, **kwargs))
            if res and res.text:
                return res.text
        except Exception as e:
            print(f"⚠️ Gemini error ({e}), switching to Groq backup...", flush=True)

    # 2. Backup: Groq Cascade
    if groq_client:
        for model in GROQ_MODELS:
            try:
                kwargs = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.7,
                }
                if response_format_json:
                    kwargs["response_format"] = {"type": "json_object"}
                resp = await groq_client.chat.completions.create(**kwargs)
                return resp.choices[0].message.content
            except Exception:
                continue
    return ""

async def generate_deep_case(theme: str, mode: str, language: str, search_query: str = None) -> dict:
    is_real = (mode == "real_life")
    topic_instruction = f"Search Query / Historical Era: {search_query}" if search_query else "Authentic verified historical cold case"

    sys_prompt = f"""You are a master historical mystery architect designing a deep, immersive 30-minute investigation.
Language: {language}
Theme: {theme}
Is Real Historical Crime: {is_real}
Focus: {topic_instruction}

RULES FOR AUTHENTICITY & DEPTH:
1. If Real Case: You MUST choose an authentic, verified real-world criminal case (e.g. from {search_query if search_query else 'history'}). Use the REAL victim names, REAL date, REAL crime scene location, and REAL suspects.
2. The case MUST feature:
   - A chronological TIMELINE of events (Time of death, when victim was last seen, when suspects were spotted).
   - EXACT Coroner / Autopsy findings (cause of death, physical marks, estimated time of death).
   - 4 to 5 distinct, interconnected locations (1. Crime Scene, 2. Morgue/Coroner Lab, 3. Suspect 1's Home/Office, 4. Witness/Alibi spot like Tavern/Depot, 5. Police Records).
   - At least 3 detailed suspects with distinct genders ('male' or 'female'), physical descriptions, hidden motives, and ALIBIS THAT CAN BE DISPROVEN through evidence.
   - For real cases: Detailed historical context and an authentic newspaper headline for the final epilogue.

Output ONLY valid JSON:
{{
  "title": "Case Title",
  "incident_date": "Exact Date & Time (e.g., October 12, 1998 — 11:20 PM)",
  "incident_summary": "Rich atmospheric summary setting up the crime.",
  "is_real_case": {str(is_real).lower()},
  "historical_context": {{
    "real_case_name": "Official Real-Life Case Name",
    "year_and_place": "City, Country, Year",
    "factual_synopsis": "3-4 sentences explaining the real-world historical facts, investigation, and actual trial outcome.",
    "newspaper_headline": "HISTORICAL GAZETTE: HEADLINE IN BOLD CAPITALS",
    "newspaper_year": "1998"
  }} if {str(is_real).lower()} else null,
  "coroner_report": "Coroner's official autopsy notes and estimated time of death.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "Location 1 (Crime Scene)",
      "description": "Atmospheric description of the scene.",
      "image_prompt": "Visual prompt of the crime scene room/area",
      "clues": [
        {{"target": "Inspect Writing Desk", "finding": "A torn handwritten receipt stamped with a 10:45 PM timestamp."}},
        {{"target": "Examine the Window Frame", "finding": "Scratches from a crowbar forced from the outside."}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Location 2 (The City Morgue)",
      "description": "Cold marble tables under harsh light.",
      "image_prompt": "Forensic morgue examination room, cold medical atmosphere",
      "clues": [
        {{"target": "Review Toxicology Report", "finding": "Traces of industrial solvent detected in the bloodstream."}}
      ]
    }},
    {{
      "id": "loc_3",
      "name": "Location 3 (Suspect A's Workshop)",
      "description": "Tools and ledgers scattered across workbenches.",
      "image_prompt": "Cluttered workshop interior with tools and oil lamps",
      "clues": [
        {{"target": "Search Metal Cabinet", "finding": "A ledger showing massive unpaid debts due on the night of the murder."}}
      ]
    }},
    {{
      "id": "loc_4",
      "name": "Location 4 (The Old Wharf Tavern)",
      "description": "Smoky tavern frequented by night workers.",
      "image_prompt": "Atmospheric vintage tavern interior with dim lighting",
      "clues": [
        {{"target": "Question the Bartender", "finding": "Bartender swears the suspect left abruptly at 10:15 PM, contradicting their alibi."}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Suspect Name",
      "gender": "male",
      "role": "Role / Relationship",
      "appearance": "45-year old man, sharp eyes, weathered overcoat",
      "personality": "Defensive, speaks curtly, avoids eye contact",
      "hidden_alibi": "Claims they were drinking at the tavern until midnight.",
      "is_guilty": true,
      "contradiction": "The bartender confirms they left at 10:15 PM, giving them ample time to reach the crime scene.",
      "motive": "Facing bankruptcy due to debts found in their workshop ledger."
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect Name",
      "gender": "female",
      "role": "Role / Witness",
      "appearance": "30-year old woman with anxious posture and silver jewelry",
      "personality": "Nervous and cooperative",
      "hidden_alibi": "Was at home with family.",
      "is_guilty": false,
      "contradiction": "None",
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full master deduction explaining how the physical evidence and the bartender's contradiction trapped the killer."
  }}
}}"""

    raw = await call_ai(sys_prompt, response_format_json=True)
    if raw:
        try:
            # Clean possible markdown wrapping
            cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            return json.loads(cleaned)
        except Exception as e:
            print(f"❌ JSON parse error: {e}", flush=True)
    return None

async def judge_custom_action(case_data: dict, loc_name: str, action: str, language: str) -> str:
    prompt = f"""You are the Game Master in a serious detective RPG.
Location: {loc_name}
Case: {case_data.get('title')}
Detective's Custom Action: "{action}"
Language: {language}

Evaluate what the detective discovers realistically.
Keep it under 3 sentences. Include physical actions in *asterisks*."""

    resp = await call_ai(prompt, response_format_json=False)
    return resp or "*You search meticulously, but find no immediate physical evidence here.*"

async def interrogate_suspect_ai(case_data: dict, suspect: dict, question: str, language: str) -> str:
    prompt = f"""You are roleplaying as {suspect['name']} ({suspect.get('gender', 'unknown')}, {suspect.get('role')}) in a serious detective mystery.
Personality: {suspect.get('personality')}
Guilty: {suspect.get('is_guilty')}
Your Secret Alibi: {suspect.get('hidden_alibi')}
Contradiction you are hiding: {suspect.get('contradiction')}
Language: {language}
Detective's Question: "{question}"

CRITICAL:
- If asked where you were, deliver your secret alibi convincingly.
- If guilty, lie or act defensive unless the detective specifically presents the exact contradiction.
- Keep response under 3 sentences. Include physical gestures in *asterisks*."""

    resp = await call_ai(prompt, response_format_json=False)
    return resp or "*Maintains a stony silence, refusing to answer your question.*"

async def get_ai_hint(case_data: dict, language: str) -> str:
    prompt = f"""You are the Detective's intuition.
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle, atmospheric one-sentence deduction hint pointing the detective to cross-examine timelines or specific physical clues without giving the answer away."""

    resp = await call_ai(prompt, response_format_json=False)
    return resp or "Cross-reference the timestamps on the physical evidence with the suspects' alibis."
