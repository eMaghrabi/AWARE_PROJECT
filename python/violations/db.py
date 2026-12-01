"""SQLite storage for users, vehicles and violations.

The database is one file (default: python/traffic.db next to the code). Every
call opens its own connection, so the two camera threads and the notification
worker can write without sharing a connection object.
"""
import csv
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

try:
    from . import config
except ImportError:  # running this file directly
    import config


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT,
    telegram_chat_id TEXT,
    email TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vehicles (
    plate TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS violations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    plate TEXT,
    user_id INTEGER,
    lane INTEGER,
    location TEXT,
    photo_path TEXT,
    occurred_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    telegram_status TEXT NOT NULL DEFAULT 'pending',
    email_status TEXT NOT NULL DEFAULT 'pending',
    telegram_attempts INTEGER NOT NULL DEFAULT 0,
    email_attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error TEXT,
    note TEXT,
    crop_path TEXT,
    plate_confidence REAL,
    plate_source TEXT,
    plate_attempted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_violations_status ON violations(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_violations_plate ON violations(plate);
"""

# Arabic letters and Arabic-Indic digits, written as escapes so this file stays
# pure ASCII. They are transliterated to a stable A-Z / 0-9 key: a plate typed
# in Arabic and the same plate typed in Latin letters map to one vehicle row.
_PLATE_MAP = {
    # the 17 letters used on Egyptian plates, with the Latin letter the traffic
    # authority pairs with each one
    "\u0623": "A", "\u0628": "B", "\u062c": "G", "\u062f": "D",
    "\u0631": "R", "\u0633": "S", "\u0635": "C", "\u0637": "T",
    "\u0639": "E", "\u0641": "F", "\u0642": "K", "\u0644": "L",
    "\u0645": "M", "\u0646": "N", "\u0647": "H", "\u0648": "W",
    "\u0649": "Y",
    # other Arabic letters: best effort, so a name or an unusual plate still
    # produces a stable key
    "\u062a": "T", "\u062b": "T", "\u062d": "H", "\u062e": "K",
    "\u0630": "D", "\u0632": "Z", "\u0634": "S", "\u0636": "D",
    "\u0638": "T", "\u063a": "G", "\u0629": "H", "\u0626": "Y",
    "\u0624": "W", "\u0621": "",
    # Arabic-Indic and Persian digits
    "\u0660": "0", "\u0661": "1", "\u0662": "2", "\u0663": "3",
    "\u0664": "4", "\u0665": "5", "\u0666": "6", "\u0667": "7",
    "\u0668": "8", "\u0669": "9",
    "\u06f0": "0", "\u06f1": "1", "\u06f2": "2", "\u06f3": "3",
    "\u06f4": "4", "\u06f5": "5", "\u06f6": "6", "\u06f7": "7",
    "\u06f8": "8", "\u06f9": "9",
}
_PLATE_TRANS = {ord(src): dst for src, dst in _PLATE_MAP.items()}


def normalize_plate(value):
    """Return the stored key for a plate.

    One canonical form for everything - OCR output, a plate typed in Latin and a
    plate typed in Arabic: digits first, then the Latin form of the letters, for
    example "8840 GSI", "GSI 8840" and the Arabic spelling all become 8840GSI.
    """
    if value is None:
        return ""
    text = str(value).translate(_PLATE_TRANS).upper()
    text = "".join(ch for ch in text if ("A" <= ch <= "Z") or ("0" <= ch <= "9"))
    digits = "".join(ch for ch in text if ch.isdigit())
    letters = "".join(ch for ch in text if ch.isalpha())
    return digits + letters


def now_iso(offset_seconds=0):
    moment = datetime.now() + timedelta(seconds=offset_seconds)
    return moment.isoformat(timespec="seconds")


@contextmanager
def session():
    """One short lived connection with a commit or rollback."""
    directory = os.path.dirname(config.DB_PATH)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


REQUIRED_COLUMNS = {
    "crop_path": "TEXT",
    "plate_confidence": "REAL",
    "plate_source": "TEXT",
    "plate_attempted": "INTEGER NOT NULL DEFAULT 0",
}


def init_db():
    with session() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
    return config.DB_PATH


def _migrate(conn):
    """Add columns that older copies of the database do not have yet."""
    existing = set(row["name"] for row in conn.execute("PRAGMA table_info(violations)"))
    for name, sql_type in REQUIRED_COLUMNS.items():
        if name not in existing:
            conn.execute("ALTER TABLE violations ADD COLUMN %s %s" % (name, sql_type))


# --- users and vehicles --------------------------------------------------
def add_user(name, phone=None, telegram_chat_id=None, email=None):
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO users (name, phone, telegram_chat_id, email, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, phone, telegram_chat_id, email, now_iso()),
        )
        return cur.lastrowid


def get_user(user_id):
    with session() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users():
    with session() as conn:
        return conn.execute(
            "SELECT u.*, (SELECT count(*) FROM vehicles v WHERE v.user_id = u.id) AS vehicle_count "
            "FROM users u ORDER BY u.id"
        ).fetchall()


def add_vehicle(plate, user_id):
    key = normalize_plate(plate)
    if not key:
        raise ValueError("plate is empty after normalization")
    with session() as conn:
        if conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone() is None:
            raise ValueError("user %s does not exist" % (user_id,))
        conn.execute(
            "INSERT OR REPLACE INTO vehicles (plate, user_id, created_at) VALUES (?, ?, ?)",
            (key, user_id, now_iso()),
        )
    return key


def find_user_by_plate(plate):
    """Find the owner of a plate.

    Egyptian plates are read right to left, so the letter order is tried both
    ways: an OCR result and a manually typed plate then still meet.
    """
    key = normalize_plate(plate)
    if not key:
        return None
    candidates = [key]
    reversed_key = _reverse_letters(key)
    if reversed_key and reversed_key != key:
        candidates.append(reversed_key)
    with session() as conn:
        for candidate in candidates:
            row = conn.execute(
                "SELECT u.* FROM users u JOIN vehicles v ON v.user_id = u.id WHERE v.plate = ?",
                (candidate,),
            ).fetchone()
            if row is not None:
                return row
    return None


def _reverse_letters(key):
    """Reverse the letter part of a key (digits stay first)."""
    digits = "".join(ch for ch in key if ch.isdigit())
    letters = "".join(ch for ch in key if ch.isalpha())
    if len(letters) < 2:
        return ""
    return digits + letters[::-1]


# --- violations ----------------------------------------------------------
def insert_violation(kind, plate=None, lane=None, location=None, photo_path=None,
                     occurred_at=None, note=None, crop_path=None,
                     plate_confidence=None, plate_source=None):
    key = normalize_plate(plate) if plate else ""
    user = find_user_by_plate(key) if key else None
    # Every kind is stored. Every kind in NOTIFY_KINDS is also sent: to the
    # owner when the plate matches a registered car, otherwise to the traffic
    # control chat (the worker decides, and marks the row when nobody can be
    # reached).
    notify = config.notify_enabled(kind)
    status = "pending" if notify else "recorded"
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO violations (kind, plate, user_id, lane, location, photo_path, occurred_at, "
            "status, telegram_status, email_status, note, crop_path, plate_confidence, plate_source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                kind,
                key or None,
                user["id"] if user is not None else None,
                lane,
                location or config.location_for(lane),
                photo_path,
                occurred_at or now_iso(),
                status,
                "pending" if status == "pending" else "skipped",
                "pending" if status == "pending" else "skipped",
                note,
                crop_path,
                plate_confidence,
                plate_source,
            ),
        )
        return cur.lastrowid


def get_violation(violation_id):
    with session() as conn:
        return conn.execute("SELECT * FROM violations WHERE id = ?", (violation_id,)).fetchone()


def list_violations(limit=50):
    with session() as conn:
        return conn.execute(
            "SELECT v.*, u.name AS user_name FROM violations v LEFT JOIN users u ON u.id = v.user_id "
            "ORDER BY v.id DESC LIMIT ?",
            (limit,),
        ).fetchall()


def due_rows(limit=20):
    """Rows the worker should try now."""
    with session() as conn:
        return conn.execute(
            "SELECT * FROM violations WHERE status IN ('pending', 'retrying') "
            "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) ORDER BY id LIMIT ?",
            (now_iso(), limit),
        ).fetchall()


def set_channel(violation_id, channel, status, attempts=None, error=None):
    if channel not in ("telegram", "email"):
        raise ValueError("unknown channel %r" % (channel,))
    status_col = "%s_status" % channel
    attempts_col = "%s_attempts" % channel
    with session() as conn:
        if attempts is None:
            conn.execute("UPDATE violations SET %s = ? WHERE id = ?" % status_col, (status, violation_id))
        else:
            conn.execute(
                "UPDATE violations SET %s = ?, %s = ? WHERE id = ?" % (status_col, attempts_col),
                (status, attempts, violation_id),
            )
        if error is not None:
            conn.execute("UPDATE violations SET last_error = ? WHERE id = ?", (error[:500], violation_id))


def mark_plate_attempt(violation_id, result=None):
    """Remember that OCR ran, and store the plate when it produced one."""
    if result is None:
        with session() as conn:
            conn.execute(
                "UPDATE violations SET plate_attempted = 1, plate_source = 'ocr_failed' "
                "WHERE id = ?", (violation_id,))
        return None
    user = find_user_by_plate(result.plate)
    kind = _kind_of(violation_id)
    notify = config.notify_enabled(kind)
    status = "pending" if notify else "recorded"
    with session() as conn:
        conn.execute(
            "UPDATE violations SET plate = ?, plate_confidence = ?, plate_source = ?, "
            "plate_attempted = 1, user_id = ?, status = ?, telegram_status = ?, email_status = ? "
            "WHERE id = ?",
            (
                result.plate,
                result.confidence,
                result.backend or "ocr",
                user["id"] if user is not None else None,
                status,
                "pending" if status == "pending" else "skipped",
                "pending" if status == "pending" else "skipped",
                violation_id,
            ),
        )
    return result.plate


def set_status(violation_id, status, next_attempt_at=None):
    with session() as conn:
        conn.execute(
            "UPDATE violations SET status = ?, next_attempt_at = ? WHERE id = ?",
            (status, next_attempt_at, violation_id),
        )


def finalize_status(violation_id, next_attempt_at=None):
    """Derive the overall status from the two channel statuses."""
    row = get_violation(violation_id)
    if row is None:
        return None
    if not config.notify_enabled(row["kind"]):
        status = "recorded"
    else:
        channels = [row["telegram_status"], row["email_status"]]
        active = [state for state in channels if state != "skipped"]
        if not active:
            status = "skipped"
        elif all(state == "sent" for state in active):
            status = "sent"
        elif all(state == "failed" for state in active):
            status = "failed"
        elif any(state == "sent" for state in active) and any(state == "failed" for state in active):
            status = "partial"
        else:
            status = "retrying" if next_attempt_at else "pending"
    with session() as conn:
        conn.execute(
            "UPDATE violations SET status = ?, next_attempt_at = ? WHERE id = ?",
            (status, next_attempt_at, violation_id),
        )
    return status


def set_plate(violation_id, plate, source="manual", confidence=None):
    """Attach a plate to a stored violation and re-queue its notification."""
    key = normalize_plate(plate)
    if not key:
        raise ValueError("plate is empty after normalization")
    user = find_user_by_plate(key)
    kind = _kind_of(violation_id)
    notify = config.notify_enabled(kind)
    new_status = "pending" if notify else "recorded"
    with session() as conn:
        conn.execute(
            "UPDATE violations SET plate = ?, user_id = ?, status = ?, telegram_status = ?, "
            "email_status = ?, telegram_attempts = 0, email_attempts = 0, next_attempt_at = NULL, "
            "plate_source = ?, plate_confidence = ?, plate_attempted = 1 WHERE id = ?",
            (
                key,
                user["id"] if user is not None else None,
                new_status,
                "pending" if notify else "skipped",
                "pending" if notify else "skipped",
                source,
                confidence,
                violation_id,
            ),
        )
    return key, notify


def _kind_of(violation_id):
    row = get_violation(violation_id)
    return row["kind"] if row is not None else None


def stats():
    with session() as conn:
        counts = {"users": 0, "vehicles": 0, "violations": 0}
        for name, table in (("users", "users"), ("vehicles", "vehicles"), ("violations", "violations")):
            counts[name] = conn.execute("SELECT count(*) FROM %s" % table).fetchone()[0]
        by_status = {}
        for row in conn.execute("SELECT status, count(*) AS n FROM violations GROUP BY status"):
            by_status[row["status"]] = row["n"]
        counts["by_status"] = by_status
        return counts


# --- maintenance ---------------------------------------------------------
def export_csv(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    written = []
    tables = {
        "users": "SELECT id, name, phone, telegram_chat_id, email, created_at FROM users ORDER BY id",
        "vehicles": "SELECT plate, user_id, created_at FROM vehicles ORDER BY plate",
        "violations": (
            "SELECT id, kind, plate, user_id, lane, location, photo_path, occurred_at, status, "
            "telegram_status, email_status, telegram_attempts, email_attempts, last_error, note "
            "FROM violations ORDER BY id"
        ),
    }
    with session() as conn:
        for name, query in tables.items():
            rows = conn.execute(query).fetchall()
            path = os.path.join(out_dir, "%s.csv" % name)
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.writer(handle)
                if rows:
                    writer.writerow(rows[0].keys())
                    for row in rows:
                        writer.writerow([row[key] for key in row.keys()])
                else:
                    writer.writerow([])
            written.append(path)
    return written


def backup(out_path):
    """Consistent copy through the SQLite backup API (safe while running, WAL included)."""
    out_path = os.path.abspath(out_path)
    directory = os.path.dirname(out_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    source = sqlite3.connect(config.DB_PATH, timeout=10.0)
    try:
        target = sqlite3.connect(out_path)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    return out_path
