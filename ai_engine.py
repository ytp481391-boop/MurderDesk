import os
import re
import json
import time
import random
import asyncio
import urllib.parse
import aiohttp

GROQ_API_KEY = (os.getenv("GROQ_API_KEY") or "").strip()
GROQ_MODEL = (os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b").strip()
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
RETRYABLE_STATUS = (429, 500, 502, 503, 504)

# Model currently in use. Starts as GROQ_MODEL and moves to another model
# from the key's model list if Groq rejects it.
ACTIVE_MODEL = GROQ_MODEL
_unusable_models = set()

PREFERRED_MODELS = [
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "allam-2-7b",
]
NON_CHAT_KEYWORDS = (
    "whisper", "guard", "tts", "embed", "vision", "distil",
    "orpheus", "canopylabs", "safeguard", "moderation",
)
MODEL_REJECTED_MARKERS = ("model_not_found", "does not exist", "terms acceptance", "decommissioned")

MIN_SUSPECTS = 3
MAX_SUSPECTS = 6
CASE_ATTEMPTS = 2

THEME_STYLES = {
    "victorian": "1890s Victorian London noir, dark gaslamp cobblestone street, gritty vintage illustration, dramatic lighting",
    "cyberpunk": "Cyberpunk 2099 neon dark rain-slicked city, holographic signs, highly detailed concept art",
    "true_crime": "Cinematic modern crime scene, forensic atmosphere, dramatic shadows, authentic photography",
    "fantasy": "Dark medieval gothic fantasy chamber, ancient grimoire, candlelight, mysterious alchemy",
    "horror": "1920s Lovecraftian cosmic horror, eerie dark mist, ominous architecture, dark watercolor",
    "scifi": "Abandoned deep space station corridor, flickering red warning lights, realistic sci-fi",
}

NO_CLUE_LINES = [
    "*You look it over carefully, but nothing here connects to the case.*",
    "*You give it a thorough once-over. Nothing relevant turns up.*",
    "*You search the area, but find nothing that bears on the investigation.*",
]

FALLBACK_HINT = "Cross-reference the timestamps on the evidence with each suspect's alibi."

GUILTY_FALLBACKS = [
    "*Shifts uncomfortably and looks away.* \"I have nothing more to add on that, Detective.\"",
    "*Taps the table nervously.* \"You are twisting my words. Ask me something sensible.\"",
    "*Glances toward the door.* \"I would rather not discuss that right now.\"",
]
INNOCENT_FALLBACKS = [
    "*Rubs tired eyes.* \"I wish I could tell you more, but I did not notice anything about that.\"",
    "*Frowns thoughtfully.* \"That is a fair question. I honestly do not know the answer.\"",
    "*Sighs.* \"Whatever you need from me, Detective, I will help if I can.\"",
]

OUTCOME_BRIEFS = {
    "solved": (
        "The guilty party has been arrested and the case is solved. Report the arrest of the true culprit "
        "and explain how the truth came to light, using only the facts provided."
    ),
    "wrong_arrest": (
        "An innocent suspect has been arrested. Report the wrongful arrest. The real culprit is still free "
        "and the mystery is not solved. Do not reveal who the real culprit is."
    ),
    "abandoned": (
        "The investigation was closed without an arrest. Report the case as unsolved and the file as closed. "
        "Do not name any culprit and do not reveal the solution."
    ),
}

OUTCOME_FALLBACKS = {
    "solved": "{accused} has been arrested in the {title} case. Scotland Yard believes the truth is now known, and the city can sleep more easily tonight.",
    "wrong_arrest": "Scotland Yard has arrested {accused} in connection with the {title} case. Inspectors insist the matter is closed, yet questions remain unanswered and the real culprit is still at large.",
    "abandoned": "After weeks of enquiries, Scotland Yard has closed the {title} case without an arrest. The matter remains unsolved and the file has been sent to the archives.",
}

NEWS_VOICE = {
    "victorian": "formal Victorian broadsheet, sober but sensational",
    "true_crime": "1930s tabloid, punchy and breathless",
    "cyberpunk": "neon-era corporate tabloid, terse and cynical",
    "fantasy": "medieval herald, formal and ornate",
    "horror": "1920s small-town newspaper, uneasy and understated",
    "scifi": "interplanetary news bulletin, clipped and official",
}

CASE_SCHEMA = """{
  "title": "The Mystery of the ...",
  "incident_date": "November 14, 1888 — 11:45 PM",
  "incident_summary": "Atmospheric summary of the victim, the setting and how the crime was discovered.",
  "coroner_report": "Cause of death, trauma, toxicology and estimated time of death.",
  "newspaper_headline": "MURDERER NAME CAGED IN SHADOWS",
  "locations": [
    {"id": "loc_1", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Inspect ...", "finding": "concrete fact", "suspect_id": "suspect_1"},
               {"target": "Examine ...", "finding": "concrete fact", "suspect_id": ""}]},
    {"id": "loc_2", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Review ...", "finding": "concrete fact", "suspect_id": ""}]},
    {"id": "loc_3", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Search ...", "finding": "concrete fact", "suspect_id": "suspect_2"}]},
    {"id": "loc_4", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Question ...", "finding": "concrete fact", "suspect_id": "suspect_3"}]}
  ],
  "suspects": [
    {"id": "suspect_1", "name": "...", "gender": "male", "role": "...", "appearance": "...",
     "personality": "...", "hidden_alibi": "...", "is_guilty": true,
     "contradiction": "the fact that breaks the alibi", "motive": "..."},
    {"id": "suspect_2", "name": "...", "gender": "female", "role": "...", "appearance": "...",
     "personality": "...", "hidden_alibi": "...", "is_guilty": false,
     "contradiction": "none", "motive": "secret that is not murder"},
    {"id": "suspect_3", "name": "...", "gender": "male", "role": "...", "appearance": "...",
     "personality": "...", "hidden_alibi": "...", "is_guilty": false,
     "contradiction": "none", "motive": "secret that is not murder"}
  ],
  "solution": {"culprit_id": "suspect_1", "summary": "What really happened, step by step."}
}"""


def generate_image_url(prompt: str, theme: str = "victorian", mode: str = "scene") -> str:
    seed = random.randint(1000, 999999)
    if mode == "newspaper":
        full_prompt = (
            f"1890s vintage broadsheet front page newspaper clipping 'The Daily Call', "
            f"bold giant headline '{prompt}', detailed woodcut engraving sketch portrait of criminal suspect in square frame, "
            f"oval sheriff portrait, aged yellowed newsprint paper texture, authentic 19th century dual column typography, historical press, sepia tone, 8k quality"
        )
    elif mode == "portrait":
        full_prompt = (
            f"Photorealistic gritty character portrait of a {prompt}, atmospheric dramatic lighting, "
            f"highly detailed face, authentic period clothing, cinematic composition"
        )
    elif mode == "evidence_board":
        full_prompt = (
            "Detective investigation corkboard wall, pinned polaroid photos of suspects, red yarn string connecting "
            "evidence notes and pushpins, handwritten case index cards, forensic timeline map, dramatic noir detective "
            "office shadows, 8k quality masterpiece"
        )
    else:
        style = THEME_STYLES.get(theme, "cinematic detective scene")
        full_prompt = f"{prompt}, {style}, highly detailed, wide shot, atmospheric environment"
    encoded = urllib.parse.quote(full_prompt)
    return (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width=900&height=550&model=turbo&nologo=true&enhance=false&seed={seed}"
    )


def extract_json_safely(raw_text: str):
    if not raw_text:
        return None
    text = raw_text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def clean_reply(text):
    """Make AI text safe for Telegram Markdown and reject junk such as bare numbers."""
    if not text:
        return None
    text = re.sub(r"[{}\[\]`_#|<>]", "", text).strip()
    if text.count("*") % 2 == 1:
        text = text.replace("*", "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 12 or re.fullmatch(r"[\d\s.\-eE+]+", text):
        return None
    return text


def no_clue_reply(action: str, location_name: str = "") -> str:
    """Deterministic line for actions that match no real clue, so repeats are consistent."""
    idx = sum(ord(ch) for ch in f"{action}|{location_name}".lower()) % len(NO_CLUE_LINES)
    return NO_CLUE_LINES[idx]


def _is_chat_model(model_id: str) -> bool:
    lower = model_id.lower()
    return not any(k in lower for k in NON_CHAT_KEYWORDS)


def _is_reasoning_model(model_id: str) -> bool:
    return model_id.lower().startswith("openai/gpt-oss")


def _build_payload(model: str, prompt: str, temperature: float, max_tokens):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }
    if max_tokens:
        if _is_reasoning_model(model):
            # Reasoning models spend part of the token budget thinking before they answer.
            payload["max_tokens"] = max(max_tokens * 4, 600)
            payload["reasoning_effort"] = "low"
        else:
            payload["max_tokens"] = max_tokens
    return payload


def _extract_content(body: str) -> str:
    try:
        data = json.loads(body)
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def _is_model_rejection(status: int, body: str) -> bool:
    if status not in (400, 404):
        return False
    lower = body.lower()
    return any(marker in lower for marker in MODEL_REJECTED_MARKERS)


async def list_groq_models():
    """Return (model_ids, error). model_ids is the list of models this key can see."""
    if not GROQ_API_KEY:
        return [], "GROQ_API_KEY is not set"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    timeout = aiohttp.ClientTimeout(total=15)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(GROQ_MODELS_URL, headers=headers) as resp:
                body = await resp.text()
                if resp.status != 200:
                    return [], f"HTTP {resp.status}: {body[:150]}"
                data = json.loads(body)
                ids = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
                return ids, ""
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"


async def _pick_model(exclude: set):
    """Choose the best chat model the key can see, skipping models already rejected."""
    ids, error = await list_groq_models()
    if not ids:
        print(f"⚠️ Could not list Groq models: {error}", flush=True)
        return None
    ordered = []
    for model in [GROQ_MODEL] + PREFERRED_MODELS:
        if model in ids and model not in exclude and model not in ordered:
            ordered.append(model)
    for model in ids:
        if model not in exclude and model not in ordered and _is_chat_model(model):
            ordered.append(model)
    return ordered[0] if ordered else None


async def _groq_chat(prompt: str, temperature: float = 0.8, max_tokens: int = None, timeout_s: int = 30):
    """Call Groq. Returns (text, error). text is empty when the call failed; error explains why."""
    global ACTIVE_MODEL
    if not GROQ_API_KEY:
        print("⚠️ GROQ_API_KEY is not set", flush=True)
        return "", "GROQ_API_KEY is not set"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    last_error = "unknown error"
    retries = 0
    switches = 0
    while True:
        model = ACTIVE_MODEL
        payload = _build_payload(model, prompt, temperature, max_tokens)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(GROQ_URL, headers=headers, json=payload) as resp:
                    body = await resp.text()
                    if resp.status == 200:
                        content = _extract_content(body)
                        if content:
                            return content, ""
                        last_error = f"empty response from {model}"
                    else:
                        last_error = f"HTTP {resp.status} ({model}): {body[:200]}"
                        print(f"⚠️ Groq {last_error}", flush=True)
                        if _is_model_rejection(resp.status, body) and switches < 4:
                            switches += 1
                            _unusable_models.add(model)
                            new_model = await _pick_model(_unusable_models)
                            if new_model:
                                print(f"ℹ️ Switching Groq model to {new_model}", flush=True)
                                ACTIVE_MODEL = new_model
                                continue
                            return "", last_error
                        if resp.status not in RETRYABLE_STATUS:
                            return "", last_error
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            print(f"⚠️ Groq request error: {last_error}", flush=True)
        retries += 1
        if retries >= 3:
            return "", last_error
        await asyncio.sleep(2)


async def call_groq(prompt: str, temperature: float = 0.8, max_tokens: int = None) -> str:
    text, _ = await _groq_chat(prompt, temperature=temperature, max_tokens=max_tokens)
    return text


async def run_diagnostics(neon_status: bool) -> dict:
    t0 = time.time()
    text, error = await _groq_chat(
        "Reply with exactly one word: ONLINE", temperature=0, max_tokens=60, timeout_s=30
    )
    dt = round(time.time() - t0, 2)
    ok = bool(text) and "ONLINE" in text.upper()
    if ok:
        reply = f"{ACTIVE_MODEL} replied ONLINE"
    else:
        ids, list_error = await list_groq_models()
        if ids:
            listed = ", ".join(sorted(ids))[:900]
            reply = f"{ACTIVE_MODEL} failed: {error}\nModels this key can see ({len(ids)}): {listed}"
        else:
            reply = f"{ACTIVE_MODEL} failed: {error}\nModel list also failed: {list_error}"[:600]
    return {
        "groq": {"ok": ok, "latency": dt, "reply": reply},
        "neon": {"ok": neon_status},
    }


def validate_case(data: dict) -> bool:
    """Check the AI case is playable and normalise it. Returns False if it is not usable."""
    try:
        if not isinstance(data, dict):
            return False
        locations = data.get("locations")
        suspects = data.get("suspects")
        if not isinstance(locations, list) or len(locations) < 2:
            return False
        if not isinstance(suspects, list) or not (MIN_SUSPECTS <= len(suspects) <= MAX_SUSPECTS):
            return False

        suspect_ids = set()
        guilty = []
        for s in suspects:
            if not isinstance(s, dict) or not s.get("id") or not s.get("name"):
                return False
            sid = str(s["id"]).strip()
            if not sid or sid in suspect_ids:
                return False
            suspect_ids.add(sid)
            s["id"] = sid
            s["name"] = str(s["name"]).strip()
            is_guilty = str(s.get("is_guilty", False)).strip().lower() == "true"
            s["is_guilty"] = is_guilty
            if is_guilty:
                guilty.append(s)
            for field, default in (
                ("gender", "male"), ("role", "Suspect"), ("appearance", ""),
                ("personality", ""), ("hidden_alibi", ""), ("contradiction", "None"),
                ("motive", "None"),
            ):
                if not s.get(field):
                    s[field] = default
        if len(guilty) != 1:
            return False
        guilty_suspect = guilty[0]
        contradiction = str(guilty_suspect.get("contradiction", "")).strip()
        if not contradiction or contradiction.lower() == "none":
            return False

        loc_ids = set()
        for loc in locations:
            if not isinstance(loc, dict) or not loc.get("id") or not loc.get("name"):
                return False
            loc_id = str(loc["id"])
            if loc_id in loc_ids:
                return False
            loc_ids.add(loc_id)
            loc["id"] = loc_id
            loc["name"] = str(loc["name"]).strip()
            clues = []
            for c in loc.get("clues") or []:
                if not isinstance(c, dict):
                    continue
                target = str(c.get("target") or "").strip()
                finding = str(c.get("finding") or "").strip()
                if not target or not finding:
                    continue
                linked = str(c.get("suspect_id") or "").strip()
                clues.append({
                    "target": target,
                    "finding": finding,
                    "suspect_id": linked if linked in suspect_ids else "",
                })
            loc["clues"] = clues
            if not loc.get("description"):
                loc["description"] = ""
            if not loc.get("image_prompt"):
                loc["image_prompt"] = loc["name"]

        if not isinstance(data.get("solution"), dict):
            data["solution"] = {}
        data["solution"]["culprit_id"] = guilty_suspect["id"]
        if not data["solution"].get("summary"):
            data["solution"]["summary"] = "The investigation concluded."
        for field in ("title", "incident_date", "incident_summary", "coroner_report", "newspaper_headline"):
            if not data.get(field):
                data[field] = ""
        if not data["title"]:
            data["title"] = "The Unsolved Case"
        return True
    except Exception:
        return False


def fallback_case() -> dict:
    return {
        "title": "The Mystery of the Blackwood Vault",
        "incident_date": "November 14, 1888 — 11:45 PM",
        "incident_summary": "Rain lashes against the manor windows. Lord Blackwood was found slumped in his private study with the vault door standing open.",
        "newspaper_headline": "MURDERER VANCE CAGED BEHIND BARS",
        "coroner_report": "Coroner's findings: estimated time of death between 10:45 PM and 11:15 PM. Traces of white arsenic on the goblet rim.",
        "locations": [
            {
                "id": "loc_1",
                "name": "The Private Study (Crime Scene)",
                "description": "Disturbed furniture, an overturned goblet, and an open vault door.",
                "image_prompt": "Victorian study room with open safe, overturned goblet, rainy window",
                "clues": [
                    {"target": "Inspect Open Vault", "finding": "The lock mechanism was bypassed using a custom key at 10:50 PM.", "suspect_id": "suspect_1"},
                    {"target": "Examine Desk Clock", "finding": "The clock hands are stopped at 11:02 PM.", "suspect_id": ""},
                    {"target": "Examine Dropped Letter", "finding": "A letter from Lady Clara asks Blackwood for a loan of five hundred pounds.", "suspect_id": "suspect_2"},
                ],
            },
            {
                "id": "loc_2",
                "name": "The City Morgue",
                "description": "Cold marble tables under flickering gas lamps.",
                "image_prompt": "Victorian morgue dissection table with instruments",
                "clues": [
                    {"target": "Review Toxicology Report", "finding": "Traces of white arsenic were found along the goblet rim.", "suspect_id": ""},
                    {"target": "Inspect Doctor's Bag", "finding": "The doctor's bag holds a vial of arsenic, logged as rat poison for the cellar.", "suspect_id": "suspect_3"},
                ],
            },
            {
                "id": "loc_3",
                "name": "The Suspect's Quarters",
                "description": "Scattered papers and packed luggage.",
                "image_prompt": "Victorian gentleman's quarters with packed luggage",
                "clues": [
                    {"target": "Search Metal Box", "finding": "A forged will names Julian Vance as sole heir.", "suspect_id": "suspect_1"},
                ],
            },
            {
                "id": "loc_4",
                "name": "The Wharfside Tavern",
                "description": "A dim tavern near the river.",
                "image_prompt": "Moody vintage tavern interior",
                "clues": [
                    {"target": "Question Bartender", "finding": "The bartender saw Vance slip out the side door at 10:40 PM.", "suspect_id": "suspect_1"},
                ],
            },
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
                "contradiction": "The bartender saw him leave at 10:40 PM, placing him near the study at the time of death.",
                "motive": "Facing bankruptcy due to forged audit ledgers.",
            },
            {
                "id": "suspect_2",
                "name": "Lady Clara Sterling",
                "gender": "female",
                "role": "The Niece",
                "appearance": "30-year old woman in mourning attire",
                "personality": "Cooperative, measured tones",
                "hidden_alibi": "Was at home taking tea with the household staff.",
                "is_guilty": False,
                "contradiction": "None",
                "motive": "Secretly borrowed money from the family accounts.",
            },
            {
                "id": "suspect_3",
                "name": "Dr. Edmund Pryce",
                "gender": "male",
                "role": "Family Physician",
                "appearance": "60-year old physician with spectacles and a worn leather bag",
                "personality": "Patient, precise, speaks in careful clinical terms",
                "hidden_alibi": "Was writing up patient notes at his surgery until midnight.",
                "is_guilty": False,
                "contradiction": "None",
                "motive": "Has been quietly paying gambling debts with supplies from the clinic.",
            },
        ],
        "solution": {
            "culprit_id": "suspect_1",
            "summary": "Julian Vance slipped away from the tavern at 10:40 PM, poisoned the goblet, opened the vault, and returned to fabricate an alibi.",
        },
    }


def _case_prompt(theme: str, language: str) -> str:
    return (
        "You are a master mystery novelist (in the style of Agatha Christie and Arthur Conan Doyle).\n"
        "Design an original, fair-play murder mystery solvable in about 30 minutes.\n"
        f"Theme: {theme}\n"
        f"Language for all player-facing text: {language}\n\n"
        "RULES:\n"
        "1. Establish a precise timeline: time of death, and when each suspect was seen and where.\n"
        "2. The coroner report gives cause of death, physical trauma and toxicology.\n"
        "3. Exactly 4 locations, in this order: the crime scene, the forensic lab, the primary suspect's quarters, and an alibi location.\n"
        "4. Each location has 1 or 2 clues. A clue 'target' is a short action the player types (e.g. 'Inspect open safe'). A clue 'finding' is one concrete fact.\n"
        "5. Use between 3 and 6 suspects. Use more when the story needs them, but never fewer than 3. Give each suspect a distinct role and motive.\n"
        "6. Exactly one suspect is guilty (is_guilty true). The guilty suspect's public alibi (hidden_alibi) is contradicted by a clue. Innocent suspects have genuine alibis and may keep secret motives.\n"
        "7. Every clue that points at a person sets suspect_id to that person's id. Clues about places or objects with no person set suspect_id to an empty string. Try to link at least one clue to every suspect.\n"
        "8. The guilty suspect's contradiction must be backed by a clue finding that states the same facts. Clues must never contradict each other.\n"
        "9. The solution summary must follow from the clues.\n"
        "10. newspaper_headline is a short all-caps headline naming the guilty suspect.\n\n"
        "Output ONLY raw JSON matching this schema. The schema shows 3 suspects as an example; output as many suspects as the story needs (3 to 6). No markdown, no comments:\n"
        + CASE_SCHEMA
    )


async def generate_fictional_case(theme: str, language: str = "en") -> dict:
    prompt = _case_prompt(theme, language)
    for attempt in range(CASE_ATTEMPTS):
        raw = await call_groq(prompt, temperature=0.9, max_tokens=4000)
        data = extract_json_safely(raw)
        if data and validate_case(data):
            return data
        print(f"⚠️ AI case attempt {attempt + 1} was empty or invalid.", flush=True)
    print("⚠️ AI case generation failed. Using fallback case.", flush=True)
    fallback = fallback_case()
    validate_case(fallback)
    return fallback


async def interrogate_suspect_ai(case, suspect, question, language, history, known_evidence) -> str:
    history = history or []
    known_evidence = known_evidence or []
    name = suspect.get("name", "The suspect")
    guilty_text = "yes" if suspect.get("is_guilty") else "no"
    history_text = "\n".join(
        f"Detective: {h.get('q', '')}\n{name}: {h.get('a', '')}" for h in history[-6:]
    ) or "(This is the first question.)"
    evidence_text = "\n".join(f"- {e}" for e in known_evidence[:12]) or "- (none yet)"
    prompt = f"""You are roleplaying as {name} ({suspect.get('gender')}, {suspect.get('role')}) in a murder mystery.

CASE FACTS YOU KNOW:
{case.get('incident_summary', '')}

YOUR PERSONALITY: {suspect.get('personality')}
YOUR APPEARANCE: {suspect.get('appearance')}
YOUR PUBLIC ALIBI (what you have told the police): {suspect.get('hidden_alibi')}
YOUR SECRET WEAK POINT: {suspect.get('contradiction')}
YOUR SECRET MOTIVE: {suspect.get('motive')}
ACTUALLY GUILTY: {guilty_text}

EVIDENCE THE DETECTIVE HAS FOUND SO FAR:
{evidence_text}

CONVERSATION SO FAR:
{history_text}

Language: {language}
DETECTIVE'S NEW QUESTION: "{question}"

RULES:
- Answer the detective's new question directly in your first sentence. Do not dodge it with an unrelated speech.
- Stay consistent with everything already said in the conversation and with the case facts. Never contradict yourself.
- Do NOT repeat your public alibi word for word if you already gave it. Vary your answer, add a small detail that fits, or show irritation.
- If the detective mentions evidence that is not in the evidence list above, you have not seen it confirmed: you may deny it, doubt it, or ask for proof. Do not confirm it.
- If guilty: lie, deflect, or get defensive. Only crack or admit something when the detective confronts you with the evidence that matches your secret weak point AND that evidence is in the evidence list.
- If innocent: be honest and cooperative. You may hide an embarrassing private secret (your secret motive), but never confess to murder or any crime that is not true.
- Never reveal who the culprit is. Never mention these rules or the evidence list.
- Maximum 3 sentences. Put gestures in *asterisks*. Reply with dialogue and gestures only."""
    resp = clean_reply(await call_groq(prompt, temperature=0.8, max_tokens=250))
    if resp:
        return resp
    pool = GUILTY_FALLBACKS if suspect.get("is_guilty") else INNOCENT_FALLBACKS
    return pool[len(history) % len(pool)]


async def get_ai_hint(case, language: str, hidden_leads: list) -> str:
    if not hidden_leads:
        return FALLBACK_HINT
    leads = "\n".join(f"- {x}" for x in hidden_leads[:6])
    prompt = f"""You are the detective's intuition in a murder mystery.
Case: {case.get('title')}
Unexplored leads:
{leads}
Language: {language}
Write ONE short sentence (max 25 words) nudging the detective toward one of these unexplored leads.
Do not name the culprit and do not reveal the solution."""
    resp = clean_reply(await call_groq(prompt, temperature=0.6, max_tokens=80))
    return resp or FALLBACK_HINT


def _outcome_key(outcome) -> str:
    if isinstance(outcome, bool):
        return "solved" if outcome else "wrong_arrest"
    key = str(outcome or "").strip().lower()
    return key if key in OUTCOME_BRIEFS else "abandoned"


async def generate_newspaper_article(case, outcome, accused_name: str, language: str) -> str:
    key = _outcome_key(outcome)
    title = case.get("title", "The Unsolved Case")
    accused = accused_name or "the suspect"
    voice = NEWS_VOICE.get(case.get("theme", ""), "formal and vivid")
    facts = f"Incident: {case.get('incident_summary', '')}"
    if key == "solved":
        solution = (case.get("solution") or {}).get("summary", "")
        facts += f"\nWhat really happened: {solution}"
    prompt = f"""Write a short newspaper report (max 70 words).
Voice: {voice}
Case: {title}
Accused or named person: {accused}
Facts available to the press:
{facts}
Outcome: {OUTCOME_BRIEFS[key]}
Language: {language}
Write only the article body. No markdown, no headline, no bullet points."""
    resp = clean_reply(await call_groq(prompt, temperature=0.7, max_tokens=150))
    if resp:
        return resp
    return OUTCOME_FALLBACKS[key].format(accused=accused, title=title)
