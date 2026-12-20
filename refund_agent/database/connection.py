"""Lazy MongoDB access; importing the agent never contacts the database."""
import os
from functools import lru_cache
from pymongo import MongoClient

@lru_cache(maxsize=1)
def get_db():
    uri = os.environ.get("MONGO_URI")
    if not uri:
        raise ValueError("Database configuration missing")
    client = MongoClient(uri, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000,
                         socketTimeoutMS=5000, tz_aware=True)
    return client[os.environ.get("DB_NAME", "refund_agent_db")]

class DatabaseProxy:
    def __getattr__(self, name):
        return get_db()[name]

db = DatabaseProxy()
