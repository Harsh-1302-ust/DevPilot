from pymongo import MongoClient
from pymongo.database import Database

from app.core.config import settings

client: MongoClient | None = None
db: Database | None = None


def connect_db() -> None:
    global client, db
    client = MongoClient(settings.mongodb_url)
    db = client[settings.mongodb_db_name]
    client.admin.command("ping")


def close_db() -> None:
    global client
    if client:
        client.close()


def get_db() -> Database:
    if db is None:
        raise RuntimeError("Database not connected")
    return db
