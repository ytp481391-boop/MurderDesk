import os
import re
import json
import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL")
pool = None
db_available = False

local_users = {}
local_cases = {}

RANKS = [
    (0, "Rookie Gumshoe"),
    (100, "Constable"),
    (250, "Detective Sergeant"),
    (500, "Inspector"),
    (900, "Chief Inspector"),
    (1400, "Master Detective"),
]

# Whitelists so the SQL built below can never take user input as a column name
SET_COLUMNS = {"current_case_id", "language"}
INC_COLUMNS = {
    "rank.xp": "rank_xp",
    "deduction_points": "deduction_points",
    "stats.solved": "stats_solved",
    "stats.failed": "stats_failed",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    username TEXT,
    language TEXT DEFAULT 'en',
    rank_level INT DEFAULT 1,
    rank_title TEXT DEFAULT 'Rookie Gumshoe',
    rank_xp INT DEFAULT 0,
    deduction_points INT DEFAULT 5,
    stats_solved INT DEFAULT 0,
    stats_failed INT DEFAULT 0,
    current_case_id TEXT,
    played_cases JSONB DEFAULT '[]'::jsonb
);
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    user_id BIGINT,
    theme TEXT,
    case_data JSONB
);
"""


def rank_for_xp(xp: int) -> dict:
    level, title = 1, RANKS[0][1]
    for i, (threshold, name) in enumerate(RANKS):
        if xp >= threshold:
            level, title = i + 1, name
    return {"level": level, "title": title, "xp": xp}


def _clean_dsn(raw: str) -> str:
    url = (raw or "").strip()
    url = re.sub(r"^psql\s+'?", "", url)   # handles: psql 'postgresql://...'
    url = url.rstrip("'").strip()
    # Some asyncpg versions reject channel_binding; drop it safely
    url = re.sub(r"channel_binding=[^&]*&?", "", url)
    url = re.sub(r"[?&]$", "", url)
    return url


def _new_memory_user(user_id: int, username: str) -> dict:
    return {
        "_id": user_id,
        "username": username or "Detective",
        "language": "en",
        "rank": rank_for_xp(0),
        "deduction_points": 5,
        "stats": {"solved": 0, "failed": 0},
        "current_case_id": None,
        "played_cases": [],
    }


def _row_to_user(row) -> dict:
    played = row["played_cases"]
    if isinstance(played, str):
        played = json.loads(played)
    return {
        "_id": row["user_id"],
        "username": row["username"] or "Detective",
        "language": row["language"] or "en",
        "rank": rank_for_xp(row["rank_xp"] or 0),
        "deduction_points": row["deduction_points"] or 0,
        "stats": {"solved": row["stats_solved"] or 0, "failed": row["stats_failed"] or 0},
        "current_case_id": row["current_case_id"],
        "played_cases": played or [],
    }


async def init_db():
    global pool, db_available
    if not DATABASE_URL:
        print("⚡ No DATABASE_URL set. Using in-memory storage.", flush=True)
        return

    url = _clean_dsn(DATABASE_URL)
    kwargs = {
        "dsn": url,
        "min_size": 1,
        "max_size": 10,
        "timeout": 15,
        "command_timeout": 30,
        "statement_cache_size": 0,   # required when connecting through Neon's pooler
    }
    if "neon.tech" in url and "sslmode" not in url:
        kwargs["ssl"] = "require"

    try:
        pool = await asyncpg.create_pool(**kwargs)
        async with pool.acquire() as conn:
            await conn.execute(SCHEMA)
        db_available = True
        print("✅ Neon PostgreSQL connected and schema ready.", flush=True)
    except Exception as e:
        print(f"⚠️ Neon connection failed ({e}). Using in-memory fallback.", flush=True)
        if pool:
            await pool.close()
        pool = None
        db_available = False


async def get_or_create_user(user_id: int, username: str = "Detective") -> dict:
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
                if row is None:
                    await conn.execute(
                        "INSERT INTO users (user_id, username) VALUES ($1, $2) ON CONFLICT (user_id) DO NOTHING",
                        user_id, username,
                    )
                    row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
                user = _row_to_user(row)
                user["username"] = username or user["username"]
                return user
        except Exception as e:
            print(f"⚠️ DB get_or_create_user failed, using memory: {e}", flush=True)

    if user_id not in local_users:
        local_users[user_id] = _new_memory_user(user_id, username)
    return local_users[user_id]


async def set_user_language(user_id: int, lang: str):
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                await conn.execute("UPDATE users SET language = $1 WHERE user_id = $2", lang, user_id)
        except Exception as e:
            print(f"⚠️ DB set_user_language failed: {e}", flush=True)
    if user_id in local_users:
        local_users[user_id]["language"] = lang


async def save_case(case_data: dict):
    case_id = case_data["_id"]
    local_cases[case_id] = case_data

    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO cases (case_id, user_id, theme, case_data)
                    VALUES ($1, $2, $3, $4::jsonb)
                    ON CONFLICT (case_id) DO UPDATE
                        SET case_data = EXCLUDED.case_data, theme = EXCLUDED.theme
                    """,
                    case_id,
                    case_data.get("user_id", 0),
                    case_data.get("theme", "victorian"),
                    json.dumps(case_data, ensure_ascii=False),
                )
        except Exception as e:
            print(f"⚠️ DB save_case failed, kept in memory: {e}", flush=True)


async def get_case(case_id: str):
    if not case_id:
        return None
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow("SELECT case_data FROM cases WHERE case_id = $1", case_id)
            if row:
                raw = row["case_data"]
                return json.loads(raw) if isinstance(raw, str) else raw
        except Exception as e:
            print(f"⚠️ DB get_case failed, using memory: {e}", flush=True)
    return local_cases.get(case_id)


async def update_user_record(user_id: int, set_fields: dict = None,
                             inc_fields: dict = None, add_played_case: str = None):
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                async with conn.transaction():
                    for key, value in (set_fields or {}).items():
                        if key in SET_COLUMNS:
                            await conn.execute(
                                f"UPDATE users SET {key} = $1 WHERE user_id = $2", value, user_id
                            )
                    for key, delta in (inc_fields or {}).items():
                        col = INC_COLUMNS.get(key)
                        if not col or not delta:
                            continue
                        if col == "rank_xp":
                            new_xp = await conn.fetchval(
                                "UPDATE users SET rank_xp = rank_xp + $1 WHERE user_id = $2 RETURNING rank_xp",
                                delta, user_id,
                            )
                            if new_xp is not None:
                                rank = rank_for_xp(new_xp)
                                await conn.execute(
                                    "UPDATE users SET rank_level = $1, rank_title = $2 WHERE user_id = $3",
                                    rank["level"], rank["title"], user_id,
                                )
                        else:
                            await conn.execute(
                                f"UPDATE users SET {col} = {col} + $1 WHERE user_id = $2", delta, user_id
                            )
                    if add_played_case:
                        await conn.execute(
                            """
                            UPDATE users SET played_cases = CASE
                                WHEN played_cases @> to_jsonb($1::text) THEN played_cases
                                ELSE played_cases || to_jsonb($1::text)
                            END
                            WHERE user_id = $2
                            """,
                            add_played_case, user_id,
                        )
            return
        except Exception as e:
            print(f"⚠️ DB update_user_record failed, using memory: {e}", flush=True)

    user = local_users.get(user_id)
    if not user:
        return
    for key, value in (set_fields or {}).items():
        if key in SET_COLUMNS:
            user[key] = value
    for key, delta in (inc_fields or {}).items():
        if key == "rank.xp":
            user["rank"] = rank_for_xp(user["rank"]["xp"] + delta)
        elif key == "deduction_points":
            user["deduction_points"] += delta
        elif key == "stats.solved":
            user["stats"]["solved"] += delta
        elif key == "stats.failed":
            user["stats"]["failed"] += delta
    if add_played_case and add_played_case not in user["played_cases"]:
        user["played_cases"].append(add_played_case)
