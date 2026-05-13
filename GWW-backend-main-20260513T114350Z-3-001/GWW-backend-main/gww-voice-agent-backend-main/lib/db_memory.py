"""
In-memory demo database using a list of dicts.
Suitable for small demos without a real DB.
"""

from typing import List, Dict, Optional
import logging
import os
import json


# Demo users list structure:
# {
#   "name": str,
#   "address": str,
#   "phone_number": str,  # Prefer E.164
#   "dob": str,
#   "email": str,
#   "scheduled_callback": Optional[str],
#   "otp": Optional[str],
#   "call_outcome": Optional[str],
# }

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "db.json")


def _load_users() -> List[Dict]:
    if not os.path.exists(DB_PATH):
        return []
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            return []
    except Exception:
        return []


def _save_users(users: List[Dict]) -> None:
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2, ensure_ascii=False)


USERS: List[Dict] = _load_users()


def get_users() -> List[Dict]:
    return USERS


def find_user_by_phone(phone_number: str) -> Optional[Dict]:
    for user in USERS:
        if user.get("phone_number") == phone_number:
            return user
    return None


def find_user_by_name_dob(name: str, dob: str) -> Optional[Dict]:
    name_norm = (name or "").strip().lower()
    dob_norm = (dob or "").strip()
    for user in USERS:
        if user.get("name", "").strip().lower() == name_norm and str(user.get("dob", "")).strip() == dob_norm:
            return user
    return None


import re

def normalize(name: str) -> str:
    return re.sub(r'[^a-z]', '', name.strip().lower())

from typing import Optional, Dict, List
from rapidfuzz import fuzz

def find_user_by_name(name: str) -> Optional[Dict]:
    if not name:
        return None

    input_first = normalize(name.split()[0])
    best_match = None
    best_score = 0

    for user in USERS:
        user_first = normalize(user.get("name", "").split()[0])
        score = fuzz.ratio(input_first, user_first)
        if score > best_score:
            best_score = score
            best_match = user

    # Adjust the threshold (e.g., 70–80) for accuracy
    return best_match if best_score >= 70 else None


def set_user_otp_by_phone(phone_number: str, otp: str, logger: logging.Logger) -> bool:
    user = find_user_by_phone(phone_number)
    if not user:
        logger.warning(f"No in-memory user found with phone_number={phone_number}")
        return False
    user["otp"] = otp
    user["otp_count"] =  user["otp_count"]+1
    logger.info(f"✅ [memory] OTP set for phone_number={phone_number}")
    _save_users(USERS)
    return True


def update_fields_by_phone(phone_number: str, fields: Dict, logger: logging.Logger) -> bool:
    user = find_user_by_phone(phone_number)
    if not user:
        logger.warning(f"No in-memory user found with phone_number={phone_number}")
        return False
    
    # Define which fields should be tracked
    trackable_fields = {'address', 'phone_number', 'secondary_phone_number', 'dob', 'email'}
    
    # Get existing fields_updated list or initialize empty list
    fields_updated = user.get('fields_updated', [])
    
    # Only add fields that are in the trackable list
    new_tracked_fields = [field for field in fields.keys() if field in trackable_fields]
    
    if new_tracked_fields:
        fields_updated.extend(new_tracked_fields)
        # Remove duplicates while preserving order
        fields_updated = list(dict.fromkeys(fields_updated))
        user['fields_updated'] = fields_updated
    
    # Update the actual field values (all fields, not just trackable ones)
    user.update(fields)
    
    logger.info(f"✅ [memory] Updated fields for phone_number={phone_number}: {list(fields.keys())}")
    _save_users(USERS)
    return True


def schedule_callback_by_phone(phone_number: str, when: str, logger: logging.Logger) -> bool:
    return update_fields_by_phone(phone_number, {"scheduled_callback": when}, logger)


def log_call_outcome_by_phone(phone_number: str, outcome: str, logger: logging.Logger) -> bool:
    return update_fields_by_phone(phone_number, {"call_outcome": outcome}, logger)


