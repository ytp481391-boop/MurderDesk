import os
from pymongo import MongoClient

MONGO_URI = os.getenv("MONGO_URI")

client = None
users_col = None
cases_col = None

if MONGO_URI:
    try:
        # tlsAllowInvalidCertificates=True fixes the Render-to-Atlas SSL handshake error
        client = MongoClient(
            MONGO_URI,
            tls=True,
            tlsAllowInvalidCertificates=True,
            serverSelectionTimeoutMS=5000
        )
        db = client["detective_bot"]
        users_col = db["users"]
        cases_col = db["cases"]
        print("✅ MongoDB Connected Successfully!", flush=True)
    except Exception as e:
        print(f"⚠️ MongoDB Connection Setup Warning: {e}", flush=True)
        users_col = None
        cases_col = None

# In-memory storage fallback so game never crashes
local_users = {}
local_cases = {}

def get_or_create_user(user_id: int, username: str = "Detective"):
    try:
        if users_col is not None:
            user = users_col.find_one({"_id": user_id})
            if not user:
                user = {
                    "_id": user_id,
                    "username": username,
                    "language": "en",
                    "rank": {"level": 1, "title": "Rookie Gumshoe", "xp": 0},
                    "deduction_points": 3,
                    "stats": {"solved": 0, "failed": 0},
                    "current_case_id": None
                }
                users_col.insert_one(user)
            return user
    except Exception as e:
        print(f"⚠️ MongoDB query failed, using memory: {e}", flush=True)

    if user_id not in local_users:
        local_users[user_id] = {
            "_id": user_id,
            "username": username,
            "language": "en",
            "rank": {"level": 1, "title": "Rookie Gumshoe", "xp": 0},
            "deduction_points": 3,
            "stats": {"solved": 0, "failed": 0},
            "current_case_id": None
        }
    return local_users[user_id]

def set_user_language(user_id: int, lang: str):
    try:
        if users_col is not None:
            users_col.update_one({"_id": user_id}, {"$set": {"language": lang}})
    except Exception:
        pass
    if user_id in local_users:
        local_users[user_id]["language"] = lang

def save_case(case_data: dict):
    try:
        if cases_col is not None:
            cases_col.update_one({"_id": case_data["_id"]}, {"$set": case_data}, upsert=True)
    except Exception:
        pass
    local_cases[case_data["_id"]] = case_data

def get_case(case_id: str):
    try:
        if cases_col is not None:
            c = cases_col.find_one({"_id": case_id})
            if c:
                return c
    except Exception:
        pass
    return local_cases.get(case_id)

def update_user(user_id: int, update_dict: dict):
    try:
        if users_col is not None:
            users_col.update_one({"_id": user_id}, update_dict)
    except Exception:
        pass
    if user_id in local_users:
        # Simple memory update
        for k, v in update_dict.get("$set", {}).items():
            local_users[user_id][k] = v
