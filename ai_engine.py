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

# --- DUAL-AUTH GOOGLE GEMINI CLIENT ---

async def call_gemini_raw(prompt: str) -> tuple[bool, str]:
    if not GEMINI_API_KEY:
        return False, "GEMINI_API_KEY is empty in Render."

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY
    }
    if GEMINI_API_KEY.startswith("AQ."):
        headers["Authorization"] = f"Bearer {GEMINI_API_KEY}"

    endpoints = [
        f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}",
        f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}",
        f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash-latest:generateContent?key={GEMINI_API_KEY}"
    ]

    last_error = ""
    for url in endpoints:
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
                        last_error = f"HTTP {resp.status}: {resp_text[:140]}"
        except Exception as e:
            last_error = str(e)

    return False, last_error

# --- GROQ BACKUP REST CLIENT ---

async def call_groq_raw(prompt: str) -> tuple[bool, str]:
    if not GROQ_API_KEY:
        return False, "GROQ_API_KEY is empty in Render."

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    models = ["llama-3.1-8b-instant", "llama3-70b-8192", "mixtral-8x7b-32768"]
    last_error = ""

    for model in models:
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
                        last_error = f"HTTP {resp.status}: {resp_text[:140]}"
        except Exception as e:
            last_error = str(e)

    return False, last_error

async def call_ai(prompt: str) -> str:
    # 1. Primary: Gemini
    ok, res = await call_gemini_raw(prompt)
    if ok:
        return res
    # 2. Backup: Groq
    ok, res = await call_groq_raw(prompt)
    if ok:
        return res
    return ""

# --- SYSTEM DIAGNOSTICS ---

async def run_diagnostics(mongo_status: bool) -> dict:
    results = {}

    t0 = time.time()
    ok_g, reply_g = await call_gemini_raw("Reply with 'OK'")
    results["gemini"] = {"ok": ok_g, "latency": round(time.time() - t0, 2), "reply": reply_g}

    t0 = time.time()
    ok_gr, reply_gr = 
