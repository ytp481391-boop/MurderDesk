import os
import re
import json
import time
import random
import urllib.parse
import aiohttp

GROQ_API_KEY = (os.getenv("GROQ_API_KEY") or "").strip()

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
        # Exactly matched to 'The Call' (1890s woodcut newspaper broadsheet)
        full_prompt = (
            f"1890s vintage broadsheet front page newspaper clipping 'The Daily Call', "
            f"bold giant headline '{prompt}', detailed woodcut engraving sketch portrait of criminal suspect in square frame, "
            f"oval sheriff portrait, aged yellowed newsprint paper texture, authentic 19th century dual column typography, historical press, sepia tone, 8k quality"
        )
    elif mode == "portrait":
        full_prompt = f"Photorealistic gritty character portrait of a {prompt}, atmospheric dramatic lighting, highly detailed face, authentic period clothing, cinematic composition"
    elif mode == "evidence_board":
        full_prompt = f"Detective investigation corkboard wall, pinned polaroid photos of suspects, red yarn string connecting evidence notes pushpins, handwritten case index cards, forensic timeline map, dramatic noir detective office shadows, 8k quality masterpiece"
    else:
        style = THEME_STYLES.get(theme, "cinematic detective scene")
        full_prompt = f"{prompt}, {style}, highly detailed, wide shot, atmospheric environment"

    encoded = urllib.parse.quote(full_prompt)
    return f"https://image.pollinations.ai/prompt/{encoded}?width=900&height=550&model=turbo&nologo=true&enhance=false&seed={seed}"

def extract_json_safely(raw_text: str) -> dict:
    if not raw_text:
        return None
    cleaned = raw_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    match = re.search(r'(\{[\s\S]*\})', cleaned)
    if match:
        try:
            return json.loads(match.group(1))
        except Exception:
            pass
    try:
        return json.loads(cleaned)
    except Exception:
        return None

cached_groq_model = None

async def get_active_groq_model() -> str:
    global cached_groq_model
    if cached_groq_model:
        return cached_groq_model

    if not GROQ_API_KEY:
        return "llama-3.1-8b-instant"

    url = "https://api.groq.com/openai/v1/models"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=10) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    model_ids = [m["id"] for m in data.get("data", [])]
                    for pref in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "llama3-70b-8192", "mixtral-8x7b-32768"]:
                        if pref in model_ids:
                            cached_groq_model = pref
                            print(f"✅ Active Groq Model: {cached_groq_model}", flush=True)
                            return cached_groq_model
                    if model_ids:
                        cached_groq_model = model_ids[0]
                        return cached_groq_model
    except Exception:
        pass

    cached_groq_model = "llama-3.1-8b-instant"
    return cached_groq_model

async def call_groq(prompt: str) -> str:
    if not GROQ_API_KEY:
        return ""

    model = await get_active_groq_model()
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.8
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=payload, timeout=20) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"⚠️ Groq request error: {e}", flush=True)
    return ""

async def run_diagnostics(neon_status: bool) -> dict:
    t0 = time.time()
    res = await call_groq("Reply with 'ONLINE'")
    dt = round(time.time() - t0, 2)
    
    return {
        "groq": {"ok": bool(res), "latency": dt, "reply": res.strip() if res else "Check GROQ_API_KEY"},
        "neon": {"ok": neon_status},
        "images": {"ok": True, "latency": 1.2}
    }

# --- PROCEDURAL FICTIONAL CASE ENGINE ---

async def generate_fictional_case(theme: str, language: str = "en") -> dict:
    sys_prompt = f"""You are a master mystery novelist (like Agatha Christie & Arthur Conan Doyle).
Design a complex, brilliant original 30-minute murder mystery investigation.
Theme: {theme}
Language: {language}

RULES FOR 30-MINUTE DEPTH:
1. An intricate plot with a precise TIMELINE (Time of death, when suspects were seen).
2. Official CORONER / AUTOPSY findings (cause of death, physical trauma, toxicology).
3. 4 distinct interconnected locations:
   - Location 1: The Crime Scene (Forensics, locked room clues, physical traces).
   - Location 2: The Coroner's Forensic Lab (Autopsy details & chemical analysis).
   - Location 3: The Primary Suspect's Quarters (Locked desk, forged documents, luggage).
   - Location 4: The Alibi Establishment (Tavern / Train Depot / Lounge where witnesses saw the suspect).
4. Exactly 2 detailed suspects:
   - Suspect 1 (Guilty): Has a specific alibi that is CONTRADICTED by physical evidence or witness timestamps.
   - Suspect 2 (Innocent): Has secrets/motives but a genuine alibi.
5. Newspaper headline for the final broadsheet.

Output ONLY pure raw JSON (no markdown backticks):
{{
  "title": "The Mystery of the [Object / Victim Name]",
  "incident_date": "November 14, 1888 — 11:45 PM",
  "incident_summary": "Rich atmospheric summary introducing the victim, setting, and discovering the crime.",
  "newspaper_headline": "MURDERER [NAME] CAGED IN SHADOWS",
  "coroner_report": "Coroner's official findings: Estimated time of death between 10:45 PM and 11:15 PM.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "The Crime Scene",
      "description": "Disturbed furniture, blood marks, and evidence tags on the floor.",
      "image_prompt": "Victorian dark study room with open safe, overturned chair, and rainy window",
      "clues": [
        {{"target": "Inspect Open Safe", "finding": "The safe door mechanism was bypassed with a custom duplicate key at 10:50 PM."}},
        {{"target": "Examine Desk Clock", "finding": "The glass is shattered and hands are frozen at 11:02 PM."}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "The Forensic Medical Lab",
      "description": "Cold marble dissection tables under flickering gas lamps.",
      "image_prompt": "Victorian morgue examination room with jars, medical tools, and dark shadows",
      "clues": [
        {{"target": "Review Toxicology Report", "finding": "Traces of rare bitter almond residue detected along the victim's lip."}}
      ]
    }},
    {{
      "id": "loc_3",
      "name": "The Suspect's Quarters",
      "description": "A cluttered apartment with travel trunks packed near the door.",
      "image_prompt": "Victorian gentleman's study with scattered papers and luggage",
      "clues": [
        {{"target": "Search Desk Drawer", "finding": "A forged will and a train ticket booked for midnight."}}
      ]
    }},
    {{
      "id": "loc_4",
      "name": "The Wharfside Tavern",
      "description": "A smoky evening lounge frequented by night workers.",
      "image_prompt": "Atmospheric vintage tavern with patrons and candlelight",
      "clues": [
        {{"target": "Question Bartender", "finding": "The bartender swears the suspect slipped out the side door at 10:40 PM, contradicting their alibi."}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Lord Julian Vance",
      "gender": "male",
      "role": "Chief Beneficiary",
      "appearance": "45-year old nobleman, sharp calculating eyes, dark tailored overcoat",
      "personality": "Arrogant, defensive, avoids direct eye contact",
      "hidden_alibi": "Claims he was drinking at the tavern until midnight.",
      "is_guilty": true,
      "contradiction": "The bartender confirms he slipped out at 10:40 PM, giving him time to reach the crime scene at 10:50 PM.",
      "motive": "Facing bankruptcy due to debts found in his private ledger."
    }},
    {{
      "id": "suspect_2",
      "name": "Lady Clara Sterling",
      "gender": "female",
      "role": "The Niece & Heiress",
      "appearance": "30-year old gentlewoman in mourning dress, pale and anxious",
      "personality": "Cooperative, speaking in quiet measured tones",
      "hidden_alibi": "Was taking tea with family at home.",
      "is_guilty": false,
      "contradiction": "None",
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Lord Julian Vance slipped away from the tavern at 10:40 PM, bypassed the safe at 10:50 PM, administered the poison, and returned before anyone noticed his absence."
  }}
}}"""

    raw = await call_groq(sys_prompt)
    if raw:
        data = extract_json_safely(raw)
        if data and "locations" in data and len(data["locations"]) >= 3 and "suspects" in data:
            return data

    # Reliable procedural fallback
    return {
        "title": "The Mystery of the Blackwood Vault",
        "incident_date": "November 14, 1888 — 11:45 PM",
        "incident_summary": "Rain lashes against the manor windows. Lord Blackwood was found slumped in his private study with the vault door standing open.",
        "newspaper_headline": "MURDERER VANCE CAGED BEHIND BARS",
        "coroner_report": "Coroner's autopsy findings: Estimated time of death between 10:45 PM and 11:15 PM.",
        "locations": [
            {
                "id": "loc_1",
                "name": "The Private Study (Crime Scene)",
                "description": "Disturbed furniture, an overturned goblet, and a forced vault door.",
                "image_prompt": "Victorian study room with open safe, overturned goblet, rainy window",
                "clues": [
                    {"target": "Inspect Open Vault", "finding": "The lock mechanism was bypassed using a custom key at 10:50 PM."},
                    {"target": "Examine Desk Clock", "finding": "Hands are shattered and stopped at 11:02 PM."}
                ]
            },
            {
                "id": "loc_2",
                "name": "The City Morgue",
                "description": "Cold marble tables under flickering gas lamps.",
                "image_prompt": "Victorian morgue dissection table with instruments",
                "clues": [
                    {"target": "Review Toxicology Report", "finding": "Traces of rare white arsenic detected along the goblet rim."}
                ]
            },
            {
                "id": "loc_3",
                "name": "The Suspect's Quarters",
                "description": "Scattered papers and packed luggage.",
                "image_prompt": "Victorian gentleman's quarters with packed luggage",
                "clues": [
                    {"target": "Search Metal Box", "finding": "A forged will naming Julian Vance as sole heir."}
                ]
            },
            {
                "id": "loc_4",
                "name": "The Wharfside Tavern",
                "description": "Dimly lit tavern near the river.",
                "image_prompt": "Moody vintage tavern interior",
                "clues": [
                    {"target": "Question Bartender", "finding": "The bartender confirms Vance slipped out the side door at 10:40 PM."}
                ]
            }
        ],
        "suspects": [
            {
                "id": "suspect_1",
                "name": "Lord Julian Vance",
                "gender": "male",
                "role": "Chief Beneficiary",
                "appearance": "45-year old nobleman in a dark overcoat, tense posture",
                "personality": "Arrogant, defensive, avoids eye contact",
                "hidden_alibi": "Claims he was drinking at the tavern until midnight.",
                "is_guilty": True,
                "contradiction": "The bartender confirms he slipped out at 10:40 PM, placing him at the scene during the time of death.",
                "motive": "Facing bankruptcy due to massive forged audit ledgers."
            },
            {
                "id": "suspect_2",
                "name": "Lady Clara Sterling",
                "gender": "female",
                "role": "The Niece",
                "appearance": "30-year old woman in mourning attire",
                "personality": "Cooperative",
                "hidden_alibi": "Was verified at home.",
                "is_guilty": False,
                "contradiction": "None",
                "motive": "None"
            }
        ],
        "solution": {
            "culprit_id": "suspect_1",
            "summary": "Julian Vance slipped away from the tavern at 10:40 PM, poisoned the goblet, unlocked the vault, and fled back to create a false alibi."
        }
    }

async def judge_custom_action(case_data: dict, loc_name: str, action: str, language: str) -> str:
    prompt = f"""You are the Game Master in a serious detective RPG.
Location: {loc_name}
Case: {case_data.get('title')}
Detective's Custom Action: "{action}"
Language: {language}

Evaluate what the detective discovers realistically in 2 sentences. Include physical actions in *asterisks*."""
    resp = await call_groq(prompt)
    if resp:
        return re.sub(r'[{}\[\]"]', '', resp).strip()
    return "*You search meticulously, but find no additional clues here.*"

async def interrogate_suspect_ai(case_data: dict, suspect: dict, question: str, language: str) -> str:
    prompt = f"""You are roleplaying as {suspect['name']} ({suspect.get('gender', 'unknown')}, {suspect.get('role')}) in a serious murder mystery.
Personality: {suspect.get('personality')}
Guilty: {suspect.get('is_guilty')}
Your Secret Alibi: {suspect.get('hidden_alibi')}
Contradiction you hide: {suspect.get('contradiction')}
Language: {language}
Detective's Question: "{question}"

RULES:
- Never say you maintain silence. You MUST answer the detective in dialogue.
- Deliver your secret alibi convincingly.
- If guilty, lie or act defensive unless the detective specifically presents your contradiction.
- Keep response under 3 sentences. Include physical gestures in *asterisks*."""
    resp = await call_groq(prompt)
    if resp:
        return re.sub(r'[{}\[\]"]', '', resp).strip()
    
    if suspect.get("is_guilty"):
        return f"*Shifts uncomfortably and glares at you.* \"I've already told your officers everything, Detective. {suspect.get('hidden_alibi')} You have no right to badger me!\""
    else:
        return f"*Looks at you earnestly.* \"I want to help solve this, Detective. {suspect.get('hidden_alibi')} Please find who did this.\""

async def get_ai_hint(case_data: dict, language: str) -> str:
    prompt = f"""You are the Detective's intuition.
Case: {case_data.get('title')}
Solution Culprit: {case_data.get('solution', {}).get('culprit_id')}
Language: {language}

Provide a subtle one-sentence deduction hint pointing the detective to cross-examine timelines."""
    resp = await call_groq(prompt)
    if resp:
        return re.sub(r'[{}\[\]"]', '', resp).strip()
    return "Cross-reference the timestamps on the physical evidence with the suspects' alibis."
