import os
from pymongo import MongoClient

MONGO_URI = os.getenv("MONGO_URI")

client = None
users_col = None
cases_col = None
mongo_available = False

if MONGO_URI:
    try:
        client = MongoClient(
            MONGO_URI,
            tls=True,
            tlsAllowInvalidCertificates=True,
            serverSelectionTimeoutMS=2000
        )
        client.admin.command('ping')
        db = client["detective_bot"]
        users_col = db["users"]
        cases_col = db["cases"]
        mongo_available = True
        print("✅ MongoDB Connected and Active!", flush=True)
    except Exception as e:
        print(f"⚠️ MongoDB connection bypassed ({e}). Using in-memory fallback.", flush=True)
        mongo_available = False

local_users = {}
local_cases = {}
pending_case_candidates = {}

def get_or_create_user(user_id: int, username: str = "Detective"):
    if mongo_available and users_col is not None:
        try:
            user = users_col.find_one({"_id": user_id})
            if not user:
                user = {
                    "_id": user_id,
                    "username": username,
                    "language": "en",
                    "rank": {"level": 1, "title": "Rookie Gumshoe", "xp": 0},
                    "deduction_points": 5,
                    "stats": {"solved": 0, "failed": 0},
                    "current_case_id": None,
                    "played_cases": []
                }
                users_col.insert_one(user)
            return user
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

def set_user_language(user_id: int, lang: str):
    if mongo_available and users_col is not None:
        try:
            users_col.update_one({"_id": user_id}, {"$set": {"language": lang}})
        except Exception:
            pass
    if user_id in local_users:
        local_users[user_id]["language"] = lang

def save_case(case_data: dict):
    if mongo_available and cases_col is not None:
        try:
            cases_col.update_one({"_id": case_data["_id"]}, {"$set": case_data}, upsert=True)
        except Exception:
            pass
    local_cases[case_data["_id"]] = case_data

def get_case(case_id: str):
    if not case_id:
        return None
    if mongo_available and cases_col is not None:
        try:
            c = cases_col.find_one({"_id": case_id})
            if c:
                return c
        except Exception:
            pass
    return local_cases.get(case_id)

def get_unplayed_case(user_id: int, mode: str, theme: str):
    user = get_or_create_user(user_id)
    played = user.get("played_cases", [])

    query = {
        "_id": {"$nin": played},
        "mode": mode
    }
    if theme != "all":
        query["theme"] = theme

    if mongo_available and cases_col is not None:
        try:
            c = cases_col.find_one(query)
            if c:
                return c
        except Exception:
            pass

    for cid, c in local_cases.items():
        if cid not in played and c.get("mode") == mode:
            if theme == "all" or c.get("theme") == theme:
                return c
    return None

def update_user(user_id: int, update_dict: dict):
    if mongo_available and users_col is not None:
        try:
            users_col.update_one({"_id": user_id}, update_dict)
        except Exception:
            pass
    if user_id in local_users:
        for k, v in update_dict.get("$set", {}).items():
            local_users[user_id][k] = v
        for k, v in update_dict.get("$inc", {}).items():
            keys = k.split(".")
            if len(keys) == 1:
                local_users[user_id][keys[0]] = local_users[user_id].get(keys[0], 0) + v
            elif len(keys) == 2:
                sub = local_users[user_id].setdefault(keys[0], {})
                sub[keys[1]] = sub.get(keys[1], 0) + v
        if "$addToSet" in update_dict:
            for k, v in update_dict["$addToSet"].items():
                arr = local_users[user_id].setdefault(k, [])
                if v not in arr:
                    arr.append(v)

def set_pending_cases(owner_id: int, candidates: list):
    pending_case_candidates[owner_id] = candidates

def get_pending_cases(owner_id: int):
    return pending_case_candidates.get(owner_id, [])
