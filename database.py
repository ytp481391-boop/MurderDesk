import os
import json
import asyncio
import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL")
pool = None
db_available = False

local_users = {}
local_cases = {}

async def init_db():
    global pool, db_available
    if not DATABASE_URL:
        print("⚡ No DATABASE_URL provided. Using in-memory database.", flush=True)
        return

    # Clean URL if it has psql prefix or unsupported query params
    url = DATABASE_URL.replace("psql '", "").rstrip("'").strip()
    
    try:
        pool = await asyncpg.create_pool(dsn=url, max_size=10, min_size=1, timeout=10)
        async with pool.acquire() as conn:
            # Create persistent relational tables
            await conn.execute("""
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
            """)
        db_available = True
        print("✅ Neon PostgreSQL Database Connected & Initialized!", flush=True)
    except Exception as e:
        print(f"⚠️ Neon connection error ({e}). Using in-memory database fallback.", flush=True)
        db_available = False

async def get_or_create_user(user_id: int, username: str = "Detective") -> dict:
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
                if not row:
                    await conn.execute("""
                        INSERT INTO users (user_id, username, language, rank_level, rank_title, rank_xp, deduction_points, stats_solved, stats_failed, current_case_id, played_cases)
                        VALUES ($1, $2, 'en', 1, 'Rookie Gumshoe', 0, 5, 0, 0, NULL, '[]'::jsonb)
                    """, user_id, username)
                    row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
                
                return {
                    "_id": row["user_id"],
                    "username": row["username"],
                    "language": row["language"],
                    "rank": {"level": row["rank_level"], "title": row["rank_title"], "xp": row["rank_xp"]},
                    "deduction_points": row["deduction_points"],
                    "stats": {"solved": row["stats_solved"], "failed": row["stats_failed"]},
                    "current_case_id": row["current_case_id"],
                    "played_cases": json.loads(row["played_cases"]) if isinstance(row["played_cases"], str) else (row["played_cases"] or [])
                }
        except Exception:
            pass

    if user_id not in local_users:
        local_users[user_id] = {
            "_id": user_id,
            "username": username,
            "language": "en",
            "rank": {"level": 1, "title": "Rookie Gumshoe", "xp": 0},
            "deduction_points": 5,
            "stats": {"solved": 0, "failed": 0},
            "current_case_id": None,
            "played_cases": []
        }
    return local_users[user_id]

async def set_user_language(user_id: int, lang: str):
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                await conn.execute("UPDATE users SET language = $1 WHERE user_id = $2", lang, user_id)
        except Exception:
            pass
    if user_id in local_users:
        local_users[user_id]["language"] = lang

async def save_case(case_data: dict):
    case_id = case_data["_id"]
    user_id = case_data.get("user_id", 0)
    theme = case_data.get("theme", "victorian")
    data_json = json.dumps(case_data)

    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                await conn.execute("""
                    INSERT INTO cases (case_id, user_id, theme, case_data)
                    VALUES ($1, $2, $3, $4::jsonb)
                    ON CONFLICT (case_id) DO UPDATE SET case_data = $4::jsonb
                """, case_id, user_id, theme, data_json)
        except Exception:
            pass
    local_cases[case_id] = case_data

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
        except Exception:
            pass
    return local_cases.get(case_id)

async def update_user_record(user_id: int, set_fields: dict = None, inc_fields: dict = None, add_played_case: str = None):
    if db_available and pool:
        try:
            async with pool.acquire() as conn:
                if set_fields:
                    if "current_case_id" in set_fields:
                        await conn.execute("UPDATE users SET current_case_id = $1 WHERE user_id = $2", set_fields["current_case_id"], user_id)
                    if "language" in set_fields:
                        await conn.execute("UPDATE users SET language = $1 WHERE user_id = $2", set_fields["language"], user_id)
                
                if inc_fields:
                    xp = inc_fields.get("rank.xp", 0)
                    pts = inc_fields.get("deduction_points", 0)
                    solved = inc_fields.get("stats.solved", 0)
                    failed = inc_fields.get("stats.failed", 0)
                    await conn.execute("""
                        UPDATE users SET 
                            rank_xp = rank_xp + $1,
                            deduction_points = deduction_points + $2,
                            stats_solved = stats_solved + $3,
                            stats_failed = stats_failed + $4
                        WHERE user_id = $5
                    """, xp, pts, solved, failed, user_id)

                if add_played_case:
                    await conn.execute("""
                        UPDATE users SET played_cases = (
                            CASE WHEN played_cases @> to_jsonb($1::text) THEN played_cases
                            ELSE played_cases || to_jsonb($1::text) END
                        ) WHERE user_id = $2
                    """, add_played_case, user_id)
        except Exception:
            pass

    # Memory update fallback
    if user_id in local_users:
        if set_fields:
            for k, v in set_fields.items():
                local_users[user_id][k] = v
        if inc_fields:
            for k, v in inc_fields.items():
                keys = k.split(".")
                if len(keys) == 1:
                    local_users[user_id][keys[0]] = local_users[user_id].get(keys[0], 0) + v
                elif len(keys) == 2:
                    sub = local_users[user_id].setdefault(keys[0], {})
                    sub[keys[1]] = sub.get(keys[1], 0) + v
        if add_played_case:
            arr = local_users[user_id].setdefault("played_cases", [])
            if add_played_case not in arr:
                arr.append(add_played_case)
