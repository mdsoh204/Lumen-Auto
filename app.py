from __future__ import annotations
import os
import re
from datetime import UTC, datetime
from pathlib import Path



from flask import Flask, jsonify, request, send_from_directory

try:
    import mysql.connector as mysql_connector
except ImportError:  # Keeps the public website online until requirements are installed.
    mysql_connector = None

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*_args, **_kwargs):
        return False

try:
    from pymongo import ASCENDING, MongoClient
    from pymongo.errors import PyMongoError
except ImportError:
    ASCENDING = 1
    MongoClient = None

    class PyMongoError(Exception):
        pass
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
app = Flask(__name__, static_folder="static")

MYSQL_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", ""),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "database": os.getenv("MYSQL_DATABASE", "lumen_auto"),
}
MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "lumen_auto")
_mongo_client = None


class DatabaseConfigurationError(RuntimeError):
    """Raised when the project has not been given database credentials yet."""


class DatabaseDriverError(RuntimeError):
    """Raised when the Python package for a configured database is unavailable."""


def mysql_errors() -> tuple[type[Exception], ...]:
    return (mysql_connector.Error,) if mysql_connector is not None else ()


def database_errors() -> tuple[type[Exception], ...]:
    return (DatabaseConfigurationError, DatabaseDriverError, PyMongoError, *mysql_errors())


def mysql_connection():
    if mysql_connector is None:
        raise DatabaseDriverError("MySQL driver is not installed. Run: py -m pip install -r requirements.txt")
    if not MYSQL_CONFIG["user"] or not MYSQL_CONFIG["password"]:
        raise DatabaseConfigurationError("MySQL credentials are missing. Fill in .env from .env.example.")
    return mysql_connector.connect(**MYSQL_CONFIG)


def ensure_mysql_database() -> None:
    """Create the configured database when the supplied MySQL user has permission."""
    if not MYSQL_CONFIG["user"] or not MYSQL_CONFIG["password"]:
        raise DatabaseConfigurationError("MySQL credentials are missing. Fill in .env from .env.example.")
    database_name = MYSQL_CONFIG["database"]
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", database_name):
        raise DatabaseConfigurationError("MYSQL_DATABASE may contain only letters, numbers, and underscores.")
    connection_config = {key: value for key, value in MYSQL_CONFIG.items() if key != "database"}
    with mysql_connector.connect(**connection_config) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{database_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        connection.commit()


def mongo_database():
    global _mongo_client
    if MongoClient is None:
        raise DatabaseDriverError("MongoDB driver is not installed. Run: py -m pip install -r requirements.txt")
    if not MONGODB_URI:
        raise DatabaseConfigurationError("MongoDB URI is missing. Fill in .env from .env.example.")
    if _mongo_client is None:
        _mongo_client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    return _mongo_client[MONGODB_DATABASE]


def initialise_datastores() -> None:
    """Create the required MySQL table and MongoDB indexes safely on startup."""
    ensure_mysql_database()
    schema = (BASE_DIR / "database" / "mysql_schema.sql").read_text(encoding="utf-8")
    with mysql_connection() as connection:
        with connection.cursor() as cursor:
            for statement in (part.strip() for part in schema.split(";") if part.strip()):
                cursor.execute(statement)
        connection.commit()

    database = mongo_database()
    database.customer_profiles.create_index([("profile_key", ASCENDING)], unique=True)
    database.reviews.create_index([("created_at", ASCENDING)])
    database.reviews.create_index([("rating", ASCENDING)])


def clean_payload(payload: dict, keys: tuple[str, ...]) -> dict[str, str]:
    return {key: str(payload.get(key, "")).strip() for key in keys}


def validate_lead(fields: dict[str, str]) -> str | None:
    required = {"full_name": "your name", "phone": "a phone number", "city": "your city", "brand": "a vehicle brand"}
    missing = [label for key, label in required.items() if not fields[key]]
    if missing:
        return f"Please add {', '.join(missing)}."
    if not re.fullmatch(r"[0-9+()\-\s]{7,20}", fields["phone"]):
        return "Please enter a valid phone number."
    if fields["email"] and ("@" not in fields["email"] or len(fields["email"]) > 120):
        return "Please enter a valid email address."
    if fields["request_type"] not in {"Valuation", "Inspection"}:
        return "Please choose a valid request type."
    return None


def save_valuation_to_mysql(fields: dict[str, str], created_at: datetime) -> None:
    statement = """
        INSERT INTO valuation_requests
        (full_name, phone, email, city, brand, request_type, model, fuel, year, kilometres, note, created_at)
        VALUES (%(full_name)s, %(phone)s, %(email)s, %(city)s, %(brand)s, %(request_type)s,
                %(model)s, %(fuel)s, %(year)s, %(kilometres)s, %(note)s, %(created_at)s)
    """
    with mysql_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(statement, {**fields, "created_at": created_at.replace(tzinfo=None)})
        connection.commit()


def upsert_customer_profile(fields: dict[str, str], created_at: datetime) -> None:
    """Keep a convenient customer view in MongoDB without replacing their reviews."""
    profile_key = fields["email"].lower() or re.sub(r"\D", "", fields["phone"])
    document = {
        "full_name": fields["full_name"], "phone": fields["phone"], "email": fields["email"].lower(),
        "city": fields["city"],
        "last_vehicle": {"brand": fields["brand"], "model": fields["model"], "fuel": fields["fuel"], "year": fields["year"]},
        "last_request_type": fields["request_type"], "updated_at": created_at,
    }
    mongo_database().customer_profiles.update_one(
        {"profile_key": profile_key},
        {"$set": document, "$setOnInsert": {"profile_key": profile_key, "created_at": created_at}},
        upsert=True,
    )


@app.get("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/api/health")
def health_check():
    status = {"mysql": "unavailable", "mongodb": "unavailable"}
    try:
        with mysql_connection() as connection:
            connection.ping(reconnect=False, attempts=1, delay=0)
        status["mysql"] = "ok"
    except database_errors():
        pass
    try:
        mongo_database().command("ping")
        status["mongodb"] = "ok"
    except database_errors():
        pass
    healthy = all(value == "ok" for value in status.values())
    return jsonify({"status": "ok" if healthy else "degraded", "datastores": status}), 200 if healthy else 503


@app.post("/api/vehicle-lead")
def save_vehicle_lead():
    fields = clean_payload(request.get_json(silent=True) or {}, (
        "full_name", "phone", "email", "city", "brand", "model", "fuel", "year", "kilometres", "note", "request_type"
    ))
    fields["request_type"] = fields["request_type"] or "Valuation"
    error = validate_lead(fields)
    if error:
        return jsonify({"ok": False, "message": error}), 400

    created_at = datetime.now(UTC)
    try:
        save_valuation_to_mysql(fields, created_at)
        upsert_customer_profile(fields, created_at)
    except database_errors() as error:
        app.logger.warning("Vehicle request not saved: %s", error)
        return jsonify({"ok": False, "message": "Our request desk is temporarily unavailable. Please try again shortly."}), 503
    return jsonify({"ok": True, "message": "Thank you — a Lumen Auto guide will be in touch shortly."}), 201


@app.post("/api/reviews")
def save_review():
    fields = clean_payload(request.get_json(silent=True) or {}, ("full_name", "city", "rating", "review"))
    try:
        rating = int(fields["rating"])
    except ValueError:
        rating = 0
    if not fields["full_name"] or not fields["city"] or not 1 <= rating <= 5 or not 10 <= len(fields["review"]) <= 1200:
        return jsonify({"ok": False, "message": "Please provide your name, city, a rating, and a short review."}), 400
    try:
        mongo_database().reviews.insert_one({
            "full_name": fields["full_name"], "city": fields["city"], "rating": rating,
            "review": fields["review"], "created_at": datetime.now(UTC), "status": "pending",
        })
    except database_errors() as error:
        app.logger.warning("Review not saved: %s", error)
        return jsonify({"ok": False, "message": "Reviews are temporarily unavailable. Please try again shortly."}), 503
    return jsonify({"ok": True, "message": "Thank you — your review is awaiting publication."}), 201


if __name__ == "__main__":
    try:
        initialise_datastores()
    except database_errors() as error:
        app.logger.warning("Database setup skipped: %s", error)
    app.run(host="127.0.0.1", port=5000, debug=False)
