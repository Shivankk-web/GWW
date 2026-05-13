"""
MongoDB helper utilities.
"""

import os
import logging
from typing import Optional

from pymongo import MongoClient
from pymongo.collection import Collection


_client: Optional[MongoClient] = None


def get_client() -> MongoClient:
    global _client
    if _client is None:
        uri = os.getenv("MONGODB_URI")
        if not uri:
            raise RuntimeError("MONGODB_URI is not set")
        _client = MongoClient(uri)
    return _client


def get_users_collection() -> Collection:
    client = get_client()
    db_name = os.getenv("MONGODB_DB", "app")
    coll_name = os.getenv("MONGODB_USERS_COLLECTION", "users")
    return client[db_name][coll_name]


def set_user_otp_by_name(name: str, otp: str, logger: logging.Logger) -> bool:
    """Set OTP for the user identified by full name.

    Returns True if a document was modified.
    """
    coll = get_users_collection()
    result = coll.update_one({"name": name}, {"$set": {"otp": otp}})
    if result.matched_count == 0:
        logger.warning(f"No user found with name={name}")
        return False
    logger.info(f"✅ OTP updated for name={name}")
    return result.modified_count > 0


