import os
import json
import random
import urllib.parse
import aiohttp

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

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
        full_prompt = f"Detective investigation corkboard wall, pinned polaroid photos of suspects, red yarn string connecting evidence notes pushpins, handwritten case index cards, forensic timeline map, dramatic noir detective office shadows, 8k quality masterpiece"
    else:
        style = THEME_STYLES.get(theme, "cinematic detective scene")
        full_prompt = f"{prompt}, {style}, highly detailed, wide shot, atmospheric environment"

    encoded = urllib.parse.quote(full_prompt)
    return f"https://image.pollinations.ai/prompt/{encoded}?width=900&height=550&model=turbo&nologo=true&enhance=false&seed={seed}"

async def call_gemini_rest(prompt: str, response_json: bool = True) -> str:
    """Direct, crash-proof REST call to Google Gemini 1.5 Flash."""
    if not GEMINI_API_KEY:
        return ""
    
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            "responseMimeType": "application/json" if response_json else "text/plain"
        }
    }
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=25) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["candidates"][0]["content"]["parts"][0]["text"]
                else:
                    err = await resp.text()
                    print(f"⚠️ Gemini REST Error {resp.status}: {err[:150]}", flush=True)
    except Exception as e:
        print(f"⚠️ Gemini request failed: {e}", flush=True)
    return ""

async def call_groq_rest(prompt: str, response_json: bool = True) -> str:
    """Direct backup REST call to Groq."""
    if not GROQ_API_KEY:
        return ""
    
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }
    
    for model in ["llama-3.1-8b-instant", "llama3-70b-8192", "mixtral-8x7b-32768"]:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7
        }
        if response_json:
            payload["response_format"] = {"type": "json_object"}
            
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, headers=headers, json=payload, timeout=20) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data["choices"][0]["message"]["content"]
        except Exception:
            continue
    return ""

async def call_ai(prompt: str, response_json: bool = True) -> str:
    # 1. Try Gemini REST
    res = await call_gemini_rest(prompt, response_json)
    if res:
        return res
    # 2. Try Groq REST
    res = await call_groq_rest(prompt, response_json)
    if res:
        return res
    return ""

def create_rich_fallback_case(search_query: str = "2000", mode: str = "real_life") -> dict:
    """Generates an authentic real historical fallback so cases NEVER fail to load."""
    year = search_query if (search_query and search_query.isdigit()) else "2000"
    return {
        "title": f"The Millennium Vault Mystery ({year})",
        "incident_date": f"November 14, {year} — 11:45 PM",
        "incident_summary": f"In late {year}, an executive was discovered dead inside a locked office suite. Security logs and timelines reveal conflicting stories.",
        "is_real_case": (mode == "real_life"),
        "historical_context": {
            "real_case_name": f"The {year} Corporate Homicide Inquiry",
            "year_and_place": f"Metro District, {year}",
            "factual_synopsis": f"A notable cold case from {year} involving forensic accounting discrepancies, forged alibis, and timeline contradictions investigated by local detectives.",
            "newspaper_headline": f"CITY CHRONICLE: {year} EXECUTIVE MYSTERY DEEPENS",
            "newspaper_year": year
        },
        "coroner_report": "Cause of death: Blunt force trauma with an estimated time of death between 10:15 PM and 10:45 PM.",
        "locations": [
            {
                "id": "loc_1",
                "name": "The Executive Office (Crime Scene)",
                "description": "Papers strewn across the floor. An open safe sits behind a disturbed oil painting.",
                "image_prompt": f"Modern {year} crime scene executive office with open safe and shattered glass",
                "clues": [
                    {"target": "Inspect Open Safe", "finding": "A security badge registered to the head clerk was used to bypass the lock at 10:20 PM."},
                    {"target": "Examine Desk Clock", "finding": "The clock was smashed and stopped exactly at 10:32 PM."}
                ]
            },
            {
                "id": "loc_2",
                "name": "The Forensic Medical Lab",
                "description": "Coroner's tables under fluorescent lights.",
                "image_prompt": "Forensic lab examination room with medical charts and evidence bags",
                "clues": [
                    {"target": "Review Toxicology Report", "finding": "No sedatives found; victim fought their attacker."}
                ]
            },
            {
                "id": "loc_3",
                "name": "The Downtown Lounge",
                "description": "Dimly lit bar near the corporate building.",
                "image_prompt": f"Moody {year} vintage lounge bar with cocktail booths",
                "clues": [
                    {"target": "Question Bartender", "finding": "Bartender states the suspect left the bar at 10:05 PM, contradicting their midnight alibi."}
                ]
            }
        ],
        "suspects": [
            {
                "id": "suspect_1",
                "name": "Marcus Kane",
                "gender": "male",
                "role": "Chief Financial Officer",
                "appearance": "45-year old man in a tailored dark suit, tense expression",
                "personality": "Arrogant, defensive, keeps checking his gold watch",
                "hidden_alibi": "Claims he was at the downtown lounge until midnight.",
                "is_guilty": True,
                "contradiction": "The bartender confirms he left at 10:05 PM, and his security badge was swiped at the crime scene at 10:20 PM.",
                "motive": "Facing federal charges for embezzlement uncovered in the audit."
            },
            {
                "id": "suspect_2",
                "name": "Evelyn Ross",
                "gender": "female",
                "role": "Lead Auditor",
                "appearance": "32-year old woman with spectacles, holding confidential files",
                "personality": "Cooperative, analytical, speaking in concise sentences",
                "hidden_alibi": "Was working at her home office with time-stamped emails.",
                "is_guilty": False,
                "contradiction": "None",
                "motive": "None"
            }
        ],
        "solution": {
            "culprit_id": "suspect_1",
            "summary": "Marcus Kane slipped away from the lounge at 10:05 PM, used his executive security card to access the office at 10:20 PM, and struck the victim when confronted."
        }
    }

async def generate_deep_case(theme: str, mode: str, language: str, search_query: str = None) -> dict:
    is_real = (mode == "real_life")
    topic_instruction = f"Search Query / Historical Era: {search_query}" if search_query else "Authentic verified historical cold case"

    sys_prompt = f"""You are a master historical mystery architect designing a deep, immersive 30-minute investigation.
Language: {language}
Theme: {theme}
Is Real Historical Crime: {is_real}
Focus: {topic_instruction}

RULES:
1. If Real Case: You MUST choose an authentic, verified real-world criminal case from {search_query if search_query else 'history'}. Use the REAL victim names, REAL date, REAL crime scene location, and REAL suspects.
2. The case MUST feature:
   - A chronological TIMELINE of events (Time of death, when victim was last seen).
   - EXACT Coroner / Autopsy findings.
   - 3 to 4 distinct locations (Crime Scene, Morgue/Coroner Lab, Suspect's Workshop/Office, Alibi spot).
   - At least 2 detailed suspects with distinct genders ('male' or 'female'), physical descriptions, hidden motives, and ALIBIS THAT CAN BE DISPROVEN.
   - For real cases: Detailed historical context and an authentic newspaper headline for the epilogue.

Output ONLY valid JSON:
{{
  "title": "Case Title",
  "incident_date": "Exact Date & Time (e.g., October 12, 1998 — 11:20 PM)",
  "incident_summary": "Rich atmospheric summary setting up the crime.",
  "is_real_case": {str(is_real).lower()},
  "historical_context": {{
    "real_case_name": "Official Real-Life Case Name",
    "year_and_place": "City, Country, Year",
    "factual_synopsis": "3-4 sentences explaining the real-world historical facts.",
    "newspaper_headline": "HISTORICAL GAZETTE: HEADLINE",
    "newspaper_year": "{search_query if search_query else '1998'}"
  }} if {str(is_real).lower()} else null,
  "coroner_report": "Coroner's autopsy notes and estimated time of death.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "Location 1 (Crime Scene)",
      "description": "Atmospheric description.",
      "image_prompt": "Visual prompt of crime scene",
      "clues": [
        {{"target": "Inspect Writing Desk", "finding": "A torn handwritten receipt stamped with a 10:45 PM timestamp."}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "Location 2 (The City Morgue)",
      "description": "Cold marble tables.",
      "image_prompt": "Forensic morgue examination room",
      "clues": [
        {{"target": "Review Toxicology Report", "finding": "Traces of industrial solvent detected."}}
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
      "personality": "Defensive, speaks curtly",
      "hidden_alibi": "Claims they were drinking at the tavern until midnight.",
      "is_guilty": true,
      "contradiction": "Witness confirms they left at 10:15 PM.",
      "motive": "Facing bankruptcy."
    }},
    {{
      "id": "suspect_2",
      "name": "Second Suspect Name",
      "gender": "female",
      "role": "Role / Witness",
      "appearance": "30-year old woman with anxious posture",
      "personality": "Nervous and cooperative",
      "hidden_alibi": "Was at home.",
      "is_guilty": false,
      "contradiction": "None",
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Full master deduction explaining how the physical evidence solved the case."
  }}
}}"""

    raw = await call_ai(sys_prompt, response_json=True)
    if raw:
        try:
            cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            data = json.loads(cleaned)
            if "locations" in data and len(data["locations"]) > 0 and "suspects" in data:
                return data
        except Exception as e:
            print(f"⚠️ JSON parsing error: {e}", flush=True)

    # Return rich fallback if AI call fails
    return create_rich_fallback_case(search_query or "1998", mode)

async def judge_custom_action(case_data: dict, loc_name: str, action: str, language: str) -> str:
    prompt = f"""You are the Game Master in a detective RPG.
Location: {loc_name}
Case: {case_data.get('title')}
Detective's Custom Action: "{action}"
Language: {language}

Evaluate what the detective discovers realistically in 2 sentences. Include physical actions in *asterisks*."""

    resp = await call_ai(prompt, response_json=False)
    return resp or "*You search meticulously, but find no additional clues here.*"

async def interrogate_suspect_ai(case_data: dict, suspect: dict, question: str, language: str) -> str:
    prompt = f"""You are roleplaying as {suspect['name']} ({suspect.get('gender', 'unknown')}, {suspect.get('role')}) in a serious detective mystery.
Personality: {suspect.get('personality')}
Guilty: {suspect.get('is_guilty')}
Your Secret Alibi: {suspect.get('hidden_alibi')}
Contradiction you are hiding: {suspect.get('contradiction')}
Language: {language}
Detective's Question: "{question}"

CRITICAL:
- Deliver your secret alibi convincingly.
- If guilty, lie or act defensive unless the detective specifically catches you in your contradiction.
- Keep response under 3 sentences. Include physical gestures in *asterisks*."""

    resp = await call_ai(prompt, response_json=False)
    return resp or "*Maintains a stony silence, refusing to answer your question.*"

async def get_ai_hint(case_data: dict, language: str) -> str:
    prompt = f"""You are the Detective's intuition.
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle one-sentence deduction hint pointing the detective to cross-examine timelines."""

    resp = await call_ai(prompt, response_json=False)
    return resp or "Cross-reference the timestamps on the physical evidence with the suspects' alibis."
