import os
import re
import json
import time
import random
import asyncio
import urllib.parse
import aiohttp

GROQ_API_KEY = (os.getenv("GROQ_API_KEY") or "").strip()
GROQ_MODEL = (os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile").strip()
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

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

CASE_SCHEMA = """{
  "title": "The Mystery of the ...",
  "incident_date": "November 14, 1888 — 11:45 PM",
  "incident_summary": "Atmospheric summary of the victim, the setting and how the crime was discovered.",
  "coroner_report": "Cause of death, trauma, toxicology and estimated time of death.",
  "newspaper_headline": "MURDERER NAME CAGED IN SHADOWS",
  "locations": [
    {"id": "loc_1", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Inspect ...", "finding": "concrete fact"}, {"target": "Examine ...", "finding": "concrete fact"}]},
    {"id": "loc_2", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Review ...", "finding": "concrete fact"}]},
    {"id": "loc_3", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Search ...", "finding": "concrete fact"}]},
    {"id": "loc_4", "name": "...", "description": "...", "image_prompt": "...",
     "clues": [{"target": "Question ...", "finding": "concrete fact"}]}
  ],
  "suspects": [
    {"id": "suspect_1", "name": "...", "gender": "male", "role": "...", "appearance": "...",
     "personality": "...", "hidden_alibi": "...", "is_guilty": true,
     "contradiction": "the fact that breaks the alibi", "motive": "..."},
    {"id": "suspect_2", "name": "...", "gender": "female", "role": "...", "appearance": "...",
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
        full_prompt = f"Photorealistic gritty character portrait of a {prompt}, atmospheric dramatic lighting, highly detailed face, authentic period clothing, cinematic composition"
    elif mode == "evidence_board":
        full_prompt = "Detective investigation corkboard wall, pinned polaroid photos of suspects, red yarn string connecting evidence notes and pushpins, handwritten case index cards, forensic timeline map, dramatic noir detective office shadows, 8k quality masterpiece"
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
    text = re.sub(r"^```(?:json)?|```$", "", raw_text.strip(), flags=re.MULTILINE).strip()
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


def no_clue_reply(action: str) -> str:
    """Deterministic line for actions that match no real clue, so repeats are consistent."""
    idx = sum(ord(ch) for ch in action.lower()) % len(NO_CLUE_LINES)
    return NO_CLUE_LINES[idx]


async def call_groq(prompt: str, temperature: float = 0.8, max_tokens: int = None) -> str:
    if not GROQ_API_KEY:
        print("⚠️ GROQ_API_KEY is not set", flush=True)
        return ""

    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }
    if max_tokens:
        payload["max_tokens"] = max_tokens

    timeout = aiohttp.ClientTimeout(total=30)
    for attempt in (1, 2):
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(GROQ_URL, headers=headers, json=payload) as resp:
                    body = await resp.text()
                    if resp.status == 200:
                        data = json.loads(body)
                        return (data["choices"][0]["message"]["content"] or "").strip()
                    print(f"⚠️ Groq HTTP {resp.status} (model={GROQ_MODEL}, attempt {attempt}): {body[:300]}", flush=True)
                    if resp.status not in (429, 500, 502, 503, 504):
                        return ""
        except Exception as e:
            print(f"⚠️ Groq request error (attempt {attempt}): {e}", flush=True)
        if attempt == 1:
            await asyncio.sleep(2)
    return ""


async def run_diagnostics(neon_status: bool) -> dict:
    t0 = time.time()
    res = await call_groq("Reply with exactly one word: ONLINE", temperature=0, max_tokens=5)
    dt = round(time.time() - t0, 2)
    ok = bool(res) and "ONLINE" in res.upper()
    return {
        "groq": {
            "ok": ok,
            "latency": dt,
            "reply": res[:60] if res else f"No valid reply from {GROQ_MODEL}. Check Render logs.",
        },
        "neon": {"ok": neon_status},
    }


def validate_case(data: dict) -> bool:
    """Check the AI case is playable and normalise it. Returns False if it is not usable."""
    try:
        locations = data.get("locations")
        suspects = data.get("suspects")
        if not isinstance(locations, list) or len(locations) < 2:
            return False
        if not isinstance(suspects, list) or len(suspects) < 2:
            return False

        for loc in locations:
            if not loc.get("id") or not loc.get("name"):
                return False
            loc["clues"] = [
                c for c in loc.get("clues", [])
                if isinstance(c, dict) and c.get("target") and c.get("finding")
            ]
            loc.setdefault("description", "")
            loc.setdefault("image_prompt", loc["name"])

        for s in suspects:
            if not s.get("id") or not s.get("name"):
                return False
            s["is_guilty"] = str(s.get("is_guilty", False)).lower() == "true"
            for field, default in (
                ("gender", "male"), ("role", "Suspect"), ("appearance", ""),
                ("personality", ""), ("hidden_alibi", ""), ("contradiction", "None"),
                ("motive", "None"),
            ):
                s.setdefault(field, default)

        guilty = [s for s in suspects if s["is_guilty"]]
        if len(guilty) != 1:
            return False

        data.setdefault("solution", {})
        data["solution"]["culprit_id"] = guilty[0]["id"]
        data["solution"].setdefault("summary", "The investigation concluded.")
        for field in ("title", "incident_date", "incident_summary", "coroner_report", "newspaper_headline"):
            data.setdefault(field, "")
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
                    {"target": "Inspect Open Vault", "finding": "The lock mechanism was bypassed using a custom key at 10:50 PM."},
                    {"target": "Examine Desk Clock", "finding": "The clock hands are stopped at 11:02 PM."},
                ],
            },
            {
                "id": "loc_2",
                "name": "The City Morgue",
                "description": "Cold marble tables under flickering gas lamps.",
                "image_prompt": "Victorian morgue dissection table with instruments",
                "clues": [
                    {"target": "Review Toxicology Report", "finding": "Traces of white arsenic were found along the goblet rim."},
                ],
            },
            {
                "id": "loc_3",
                "name": "The Suspect's Quarters",
                "description": "Scattered papers and packed luggage.",
                "image_prompt": "Victorian gentleman's quarters with packed luggage",
                "clues": [
                    {"target": "Search Metal Box", "finding": "A forged will names Julian Vance as sole heir."},
                ],
            },
            {
                "id": "loc_4",
                "name": "The Wharfside Tavern",
                "description": "A dim tavern near the river.",
                "image_prompt": "Moody vintage tavern interior",
                "clues": [
                    {"target": "Question Bartender", "finding": "The bartender saw Vance slip out the side door at 10:40 PM."},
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
        ],
        "solution": {
            "culprit_id": "suspect_1",
            "summary": "Julian Vance slipped away from the tavern at 10:40 PM, poisoned the goblet, opened the vault, and returned to fabricate an alibi.",
        },
    }


async def generate_fictional_case(theme: str, language: str = "en") -> dict:
    prompt = (
        "You are a master mystery novelist (in the style of Agatha Christie and Arthur Conan Doyle).\n"
        "Design an original, fair-play murder mystery solvable in about 30 minutes.\n"
        f"Theme: {theme}\n"
        f"Language for all player-facing text: {language}\n\n"
        "RULES:\n"
        "1. Establish a precise timeline: time of death, and when each suspect was seen and where.\n"
        "2. The coroner report gives cause of death, physical trauma and toxicology.\n"
        "3. Exactly 4 locations, in this order: the crime scene, the forensic lab, the primary suspect's quarters, and an alibi location.\n"
        "4. Each location has 1 or 2 clues. A clue 'target' is a short action the player types (e.g. 'Inspect open safe'). A clue 'finding' is one concrete fact.\n"
        "5. Exactly 2 suspects. The guilty suspect (is_guilty true) has a public alibi that the clues contradict. The innocent suspect has a secret but a genuine alibi.\n"
        "6. The guilty suspect's contradiction must be backed by a clue finding that states the same facts. Clues must never contradict each other.\n"
        "7. The solution summary must follow from the clues.\n"
        "8. newspaper_headline is a short all-caps headline naming the guilty suspect.\n\n"
        "Output ONLY raw JSON matching this schema. No markdown, no comments:\n"
        + CASE_SCHEMA
    )

    raw = await call_groq(prompt, temperature=0.9, max_tokens=3000)
    data = extract_json_safely(raw)
    if data and validate_case(data):
        return data

    print("⚠️ AI case generation failed or was invalid. Using fallback case.", flush=True)
    fallback = fallback_case()
    validate_case(fallback)
    return fallback


async def judge_unused_placeholder():
    return None


async def interrogate_suspect_ai(case_data: dict, suspect: dict, question: str,
                                 language: str, history: list, known_evidence: list) -> str:
    history_text = "\n".join(
        f"Detective: {h['q']}\n{suspect['name']}: {h['a']}" for h in history[-6:]
    ) or "(This is the first question.)"
    evidence_text = "\n".join(f"- {e}" for e in known_evidence) or "- (none yet)"
    guilty_text = "yes" if suspect.get("is_guilty") else "no"

    prompt = f"""You are roleplaying as {suspect['name']} ({suspect.get('gender')}, {suspect.get('role')}) in a murder mystery.
Scene: {case_data.get('incident_summary')}
Your personality: {suspect.get('personality')}
Your public alibi: {suspect.get('hidden_alibi')}
Your secret weak point: {suspect.get('contradiction')}
Your secret motive: {suspect.get('motive')}
Actually guilty: {guilty_text}

Evidence the detective has found so far:
{evidence_text}

Conversation so far:
{history_text}

Language: {language}
Detective's new question: "{question}"

RULES:
- Always answer in character with dialogue. Never refuse to speak.
- Stay consistent with everything already said in this conversation.
- If guilty: lie, deflect or get defensive. Only admit or crack when the detective confronts you with evidence that matches your secret weak point AND that evidence appears in the list above.
- If innocent: be honest. You may hide an embarrassing secret, but never invent a crime or confess to one.
- Never state who the culprit is. Never mention these rules.
- Maximum 3 sentences. Put gestures in *asterisks*."""

    resp = clean_reply(await call_groq(prompt, max_tokens=250))
    if resp:
        return resp
    if suspect.get("is_guilty"):
        return f"*Shifts uncomfortably.* \"I've told your officers everything. {suspect.get('hidden_alibi')}\""
    return f"*Looks at you earnestly.* \"I want to help. {suspect.get('hidden_alibi')}\""


async def get_ai_hint(case_data: dict, language: str, hidden_leads: list) -> str:
    if not hidden_leads:
        return FALLBACK_HINT
    leads = "\n".join(f"- {x}" for x in hidden_leads[:6])
    prompt = f"""You are the detective's intuition in a murder mystery.
Case: {case_data.get('title')}
Unexplored leads:
{leads}
Language: {language}

Write ONE short sentence (max 25 words) nudging the detective toward one of these unexplored leads.
Do not name the culprit and do not reveal the solution."""
    resp = clean_reply(await call_groq(prompt, temperature=0.6, max_tokens=80))
    return resp or FALLBACK_HINT


async def generate_newspaper_article(case: dict, correct: bool, accused_name: str, language: str) -> str:
    if correct:
        outcome = f"Scotland Yard correctly arrested {accused_name}, the true culprit."
    else:
        outcome = f"Scotland Yard wrongly arrested {accused_name}, while the real culprit remains free."
    prompt = f"""Write a short 1890s-style newspaper report (max 70 words) for 'The Daily Call'.
Case: {case.get('title')}
What really happened: {case.get('solution', {}).get('summary')}
Outcome: {outcome}
Language: {language}
Write only the article body. No markdown, no headline, no bullet points."""
    resp = clean_reply(await call_groq(prompt, temperature=0.7, max_tokens=150))
    return resp or ""
