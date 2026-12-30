import os
import certifi
from pymongo import MongoClient
from pymongo.errors import PyMongoError

MONGO_URI = os.getenv("MONGO_URI")

try:
    client = MongoClient(
        MONGO_URI,
        tlsCAFile=certifi.where(),
        serverSelectionTimeoutMS=5000  # 5-second timeout so it never hangs
    ) if MONGO_URI else None
    db = client["detective_bot"] if client else None
    users_col = db["users"] if db is not None else None
    cases_col = db["cases"] if db is not None else None
except Exception as e:
    print(f"⚠️ MongoDB Connection Setup Warning: {e}", flush=True)
    users_col = None
    cases_col = None

# In-memory fallback if database has a connection issue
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

    # Fallback to local memory so game never stops working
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
