import os
import certifi
from pymongo import MongoClient

# MongoDB Client setup
MONGO_URI = os.getenv("MONGO_URI")
client = MongoClient(MONGO_URI, tlsCAFile=certifi.where()) if MONGO_URI else None
db = client["detective_bot"] if client else None

users_col = db["users"] if db is not None else None
cases_col = db["cases"] if db is not None else None

def get_or_create_user(user_id: int, username: str = "Detective"):
    if users_col is None:
        return None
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

def set_user_language(user_id: int, lang: str):
    if users_col is not None:
        users_col.update_one({"_id": user_id}, {"$set": {"language": lang}})

def save_case(case_data: dict):
    if cases_col is not None:
        cases_col.update_one({"_id": case_data["_id"]}, {"$set": case_data}, upsert=True)

def get_case(case_id: str):
    if cases_col is not None:
        return cases_col.find_one({"_id": case_id})
    return None

def update_user(user_id: int, update_dict: dict):
    if users_col is not None:
        users_col.update_one({"_id": user_id}, update_dict)