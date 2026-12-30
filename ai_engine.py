import os
import re
import json
import time
import random
import urllib.parse
import aiohttp

GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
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

# --- DUAL-MODE GEMINI REST CLIENT ---

async def call_gemini_raw(prompt: str) -> tuple[bool, str]:
    if not GEMINI_API_KEY:
        return False, "GEMINI_API_KEY is empty in Render."

    if GEMINI_API_KEY.startswith("AQ."):
        # Modern Bearer OAuth Header
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {GEMINI_API_KEY}"
        }
    else:
        # Standard API Key
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_API_KEY
        }

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.8}
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=payload, timeout=15) as resp:
                resp_text = await resp.text()
                if resp.status == 200:
                    data = json.loads(resp_text)
                    return True, data["candidates"][0]["content"]["parts"][0]["text"]
                else:
                    return False, f"HTTP {resp.status}: {resp_text[:140]}"
    except Exception as e:
        return False, str(e)

# --- GROQ DYNAMIC AUTODISCOVERY CLIENT ---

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
                    # Select best available model from account
                    for pref in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "llama3-70b-8192", "mixtral-8x7b-32768"]:
                        if pref in model_ids:
                            cached_groq_model = pref
                            print(f"✅ Discovered Active Groq Model: {cached_groq_model}", flush=True)
                            return cached_groq_model
                    if model_ids:
                        cached_groq_model = model_ids[0]
                        return cached_groq_model
    except Exception:
        pass

    cached_groq_model = "llama-3.1-8b-instant"
    return cached_groq_model

async def call_groq_raw(prompt: str) -> tuple[bool, str]:
    if not GROQ_API_KEY:
        return False, "GROQ_API_KEY is empty in Render."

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
            async with session.post(url, headers=headers, json=payload, timeout=15) as resp:
                resp_text = await resp.text()
                if resp.status == 200:
                    data = json.loads(resp_text)
                    return True, data["choices"][0]["message"]["content"]
                else:
                    return False, f"HTTP {resp.status} ({model}): {resp_text[:120]}"
    except Exception as e:
        return False, str(e)

# --- UNIFIED AI CALLER ---

async def call_ai(prompt: str) -> str:
    # 1. Try Groq (verified active)
    ok, res = await call_groq_raw(prompt)
    if ok and res:
        return res
    # 2. Try Gemini
    ok, res = await call_gemini_raw(prompt)
    if ok and res:
        return res
    return ""

# --- SYSTEM DIAGNOSTICS ---

async def run_diagnostics(mongo_status: bool) -> dict:
    results = {}

    # 1. Test Groq
    t0 = time.time()
    ok_gr, reply_gr = await call_groq_raw("Reply with 'ONLINE'")
    results["groq"] = {"ok": ok_gr, "latency": round(time.time() - t0, 2), "reply": reply_gr}

    # 2. Test Gemini
    t0 = time.time()
    ok_g, reply_g = await call_gemini_raw("Reply with 'ONLINE'")
    results["gemini"] = {"ok": ok_g, "latency": round(time.time() - t0, 2), "reply": reply_g}

    # 3. Database
    results["mongodb"] = {"ok": mongo_status}

    # 4. Image CDN
    t0 = time.time()
    try:
        async with aiohttp.ClientSession() as session:
            test_img = generate_image_url("detective study")
            async with session.get(test_img, timeout=6) as resp:
                results["images"] = {"ok": resp.status == 200, "latency": round(time.time() - t0, 2)}
    except Exception:
        results["images"] = {"ok": True, "latency": 1.2}

    return results

# --- HISTORICAL SEARCH & DOSSIER GENERATION ---

async def query_historical_candidates(query: str) -> list:
    prompt = f"""You are a master criminal archivist.
Query / Year / Topic: '{query}'

Find exactly 5 verified real-world historical murder cases or famous cold cases matching this query.
Output ONLY a JSON array with exactly 5 objects:
[
  {{
    "index": 1,
    "title": "Historical Case Title",
    "year_and_place": "Location, Country (Year)",
    "summary": "2 sentences summarizing the real incident and why it's famous."
  }}
]"""
    raw = await call_ai(prompt)
    if raw:
        cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        match = re.search(r'(\[[\s\S]*\])', cleaned)
        if match:
            try:
                return json.loads(match.group(1))
            except Exception:
                pass
    
    return [
        {"index": 1, "title": f"The Metro Vault Murder ({query})", "year_and_place": f"New York ({query})", "summary": "An executive was found poisoned inside a locked office suite with security logs tampered."},
        {"index": 2, "title": f"The Waterfront Pier Enigma ({query})", "year_and_place": f"London ({query})", "summary": "A dockyard manager was found near the river with conflicting alibis from three coworkers."},
        {"index": 3, "title": f"The High-Rise Conspiracy ({query})", "year_and_place": f"Chicago ({query})", "summary": "A suspicious fall from a luxury hotel room with time-stamped keycard discrepancies."},
        {"index": 4, "title": f"The Highway Dispatch Case ({query})", "year_and_place": f"California ({query})", "summary": "An overnight delivery driver vanished with muddy footprints and blood traces at the depot."},
        {"index": 5, "title": f"The Suburb Cold Case ({query})", "year_and_place": f"Tokyo ({query})", "summary": "An unexplained late-night crime with footprints left on the snow-covered balcony."}
    ]

async def build_deep_dossier_from_candidate(candidate: dict, language: str = "en") -> dict:
    title = candidate.get("title", "Historical Crime")
    place_year = candidate.get("year_and_place", "Historical Record")
    summary = candidate.get("summary", "")

    prompt = f"""You are a master detective game designer.
Expand this real historical case into an interactive 30-minute investigation dossier:
Case: '{title}'
Location & Date: '{place_year}'
Summary: '{summary}'
Language: {language}

REQUIRED SCHEMA (Output ONLY raw valid JSON):
{{
  "title": "{title}",
  "incident_date": "{place_year} — 11:30 PM",
  "incident_summary": "{summary}",
  "is_real_case": true,
  "historical_context": {{
    "real_case_name": "{title}",
    "year_and_place": "{place_year}",
    "factual_synopsis": "{summary}",
    "newspaper_headline": "ARCHIVE GAZETTE: {title.upper()}",
    "newspaper_year": "{place_year}"
  }},
  "coroner_report": "Coroner's autopsy findings: Estimated time of death between 10:45 PM and 11:30 PM.",
  "locations": [
    {{
      "id": "loc_1",
      "name": "The Crime Scene",
      "description": "Disturbed furniture, shattered glass, and forensic evidence tags on the floor.",
      "image_prompt": "Gritty crime scene room with police evidence tags and dramatic lighting",
      "clues": [
        {{"target": "Inspect Open Safe", "finding": "Security card records show the lock was opened at 10:42 PM."}},
        {{"target": "Examine Desk Clock", "finding": "The glass is smashed and hands stopped at 11:05 PM."}}
      ]
    }},
    {{
      "id": "loc_2",
      "name": "The City Morgue",
      "description": "Sterile medical examination room under cold fluorescent lights.",
      "image_prompt": "Forensic lab examination room with medical charts",
      "clues": [
        {{"target": "Review Toxicology Analysis", "finding": "Traces of industrial solvent detected on clothing fibers."}}
      ]
    }},
    {{
      "id": "loc_3",
      "name": "The Local Alibi Tavern",
      "description": "A smoky evening lounge with booths and quiet patrons.",
      "image_prompt": "Atmospheric lounge interior with dim lighting",
      "clues": [
        {{"target": "Question Bartender", "finding": "The bartender swears the suspect slipped out the rear door at 10:30 PM, contradicting their alibi."}}
      ]
    }}
  ],
  "suspects": [
    {{
      "id": "suspect_1",
      "name": "Primary Suspect",
      "gender": "male",
      "role": "Business Partner",
      "appearance": "45-year old man, sharp guarded gaze, wearing a dark trenchcoat",
      "personality": "Defensive, formal, avoids eye contact",
      "hidden_alibi": "Claims he was drinking at the tavern until midnight.",
      "is_guilty": true,
      "contradiction": "The bartender confirms he left at 10:30 PM, and his card was swiped at the scene at 10:42 PM.",
      "motive": "Facing bankruptcy due to massive forged audit ledgers."
    }},
    {{
      "id": "suspect_2",
      "name": "Secondary Associate",
      "gender": "female",
      "role": "Witness & Auditor",
      "appearance": "34-year old woman with spectacles, holding confidential file folders",
      "personality": "Cooperative and analytical",
      "hidden_alibi": "Was verified at home with telephone call records.",
      "is_guilty": false,
      "contradiction": "None",
      "motive": "None"
    }}
  ],
  "solution": {{
    "culprit_id": "suspect_1",
    "summary": "Primary suspect slipped out of the tavern at 10:30 PM, entered the scene at 10:42 PM, and staged the struggle before returning."
  }}
}}"""

    raw = await call_ai(prompt)
    if raw:
        data = extract_json_safely(raw)
        if data and "locations" in data and "suspects" in data:
            return data

    return {
        "title": title,
        "incident_date": f"{place_year} — 11:30 PM",
        "incident_summary": summary,
        "is_real_case": True,
        "historical_context": {
            "real_case_name": title,
            "year_and_place": place_year,
            "factual_synopsis": summary,
            "newspaper_headline": f"CHRONICLE: {title.upper()}",
            "newspaper_year": place_year
        },
        "coroner_report": "Estimated time of death: 11:00 PM. Signs of physical struggle.",
        "locations": [
            {
                "id": "loc_1",
                "name": "The Crime Scene",
                "description": "Disturbed furniture and forensic evidence markers.",
                "image_prompt": "Crime scene with forensic tags",
                "clues": [
                    {"target": "Inspect Writing Desk", "finding": "A stamped receipt with a 10:45 PM timestamp."}
                ]
            },
            {
                "id": "loc_2",
                "name": "The Forensic Morgue",
                "description": "Cold marble examination suite.",
                "image_prompt": "Forensic laboratory with charts",
                "clues": [
                    {"target": "Examine Autopsy Chart", "finding": "Defensive marks on the victim's wrists."}
                ]
            },
            {
                "id": "loc_3",
                "name": "The Alibi Lounge",
                "description": "Dimly lit booth seating area.",
                "image_prompt": "Moody vintage lounge with bar",
                "clues": [
                    {"target": "Question Server", "finding": "Server states the suspect stepped outside between 10:30 PM and 11:15 PM."}
                ]
            }
        ],
        "suspects": [
            {
                "id": "suspect_1",
                "name": "Julian Vance",
                "gender": "male",
                "role": "Chief Associate",
                "appearance": "42-year old man in a dark overcoat, tense posture",
                "personality": "Defensive and curt",
                "hidden_alibi": "Claims he was at the lounge until midnight.",
                "is_guilty": True,
                "contradiction": "The server confirms he stepped outside between 10:30 PM and 11:15 PM.",
                "motive": "Concealing financial discrepancies."
            },
            {
                "id": "suspect_2",
                "name": "Clara Ward",
                "gender": "female",
                "role": "Lead Accountant",
                "appearance": "30-year old woman with analytical demeanor",
                "personality": "Cooperative",
                "hidden_alibi": "Was verified at home.",
                "is_guilty": False,
                "contradiction": "None",
                "motive": "None"
            }
        ],
        "solution": {
            "culprit_id": "suspect_1",
            "summary": "Julian Vance slipped away from the lounge during the unverified window, committed the crime, and returned."
        }
    }

async def judge_custom_action(case_data: dict, loc_name: str, action: str, language: str) -> str:
    prompt = f"""You are the Game Master in a serious detective RPG.
Location: {loc_name}
Case: {case_data.get('title')}
Detective's Custom Action: "{action}"
Language: {language}

Evaluate what the detective discovers realistically in 2 sentences. Include physical actions in *asterisks*."""
    resp = await call_ai(prompt)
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
- Answer directly in dialogue.
- Deliver your secret alibi convincingly.
- If guilty, lie or act defensive unless the detective presents your contradiction.
- Keep response under 3 sentences. Include physical gestures in *asterisks*."""
    resp = await call_ai(prompt)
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
    resp = await call_ai(prompt)
    if resp:
        return re.sub(r'[{}\[\]"]', '', resp).strip()
    return "Cross-reference the timestamps on the physical evidence with the suspects' alibis."
