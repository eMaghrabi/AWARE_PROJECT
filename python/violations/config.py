"""Configuration for the traffic violation extension.

Every value can be overridden with an environment variable, so no secret and
no machine specific path is stored in the repository. All default paths are
absolute and anchored to this file, which means the program behaves the same
whatever folder it is started from.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))       # .../python/violations
PROJECT_DIR = os.path.dirname(BASE_DIR)                     # .../python


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def _env_flag(name, default=False):
    raw = _env(name).lower()
    if raw == "":
        return default
    return raw in ("1", "true", "yes", "on")


def _env_int(name, default):
    try:
        return int(_env(name))
    except ValueError:
        return default


def _env_float(name, default):
    try:
        return float(_env(name))
    except ValueError:
        return default


# --- storage -------------------------------------------------------------
DB_PATH = os.path.abspath(_env("TRAFFIC_DB") or os.path.join(PROJECT_DIR, "traffic.db"))

# Where main.py writes the pictures. Only used to print useful paths in admin.py;
# the database stores the absolute path of every photo it references.
PROOF_DIR = os.path.join(PROJECT_DIR, "dataset", "violations")
EVENTS_DIR = os.path.join(PROJECT_DIR, "dataset", "events")

# When true nothing is sent to Telegram or email; the messages are printed.
DRY_RUN = _env_flag("TRAFFIC_DRY_RUN", False)

# --- Telegram ------------------------------------------------------------
TELEGRAM_BOT_TOKEN = _env("TELEGRAM_BOT_TOKEN")
TELEGRAM_DEFAULT_CHAT_ID = _env("TELEGRAM_CHAT_ID")
TELEGRAM_TIMEOUT = _env_int("TELEGRAM_TIMEOUT", 20)
TELEGRAM_MAX_PHOTO_BYTES = 9 * 1024 * 1024
CAPTION_MAX_CHARS = 1024

# --- Email (SMTP) --------------------------------------------------------
# Gmail needs an App Password (Google account -> Security -> App passwords),
# not the normal account password.
SMTP_HOST = _env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = _env_int("SMTP_PORT", 587)
SMTP_USER = _env("SMTP_USER")
SMTP_PASSWORD = _env("SMTP_PASSWORD")
SMTP_FROM = _env("SMTP_FROM") or SMTP_USER
SMTP_TIMEOUT = _env_int("SMTP_TIMEOUT", 20)
SMTP_USE_TLS = _env_flag("SMTP_USE_TLS", True)

# --- behaviour -----------------------------------------------------------
LOCATIONS = {
    1: _env("TRAFFIC_LOCATION_1", "Lane 1 - main intersection"),
    2: _env("TRAFFIC_LOCATION_2", "Lane 2 - main intersection"),
}

# Every event kind the camera can report. This tuple is the single list of
# kinds the extension knows about; main.py reports exactly these names.
VIOLATION_KINDS = (
    "red_light",   # car crosses the stop line while the signal is red
    "wrong_way",   # car moving against the lane flow
    "stalled",     # car standing still for STALL_SECONDS
    "accident",    # two cars overlapping for ACCIDENT_CONFIRM_SECONDS
    "pedestrian",  # pedestrian inside the crosswalk zone
)

# English label used in the Telegram caption, the email subject and the email
# body. One label per kind, so every kind reads clearly on the phone.
KIND_LABELS = {
    "red_light": "Red light violation",
    "wrong_way": "Wrong-way driving",
    "stalled": "Stalled vehicle",
    "accident": "Possible accident",
    "pedestrian": "Pedestrian on crosswalk",
}

# Event kinds that notify. Every kind notifies by default, as requested.
# Restrict it here or with TRAFFIC_NOTIFY_KINDS="red_light,wrong_way" (the
# value "all" or an empty value means every kind above).
_notify_setting = _env("TRAFFIC_NOTIFY_KINDS", "all").lower()
if _notify_setting in ("", "all", "*"):
    NOTIFY_KINDS = set(VIOLATION_KINDS)
else:
    NOTIFY_KINDS = set(
        item.strip() for item in _notify_setting.split(",") if item.strip()
    )

# Kinds where a car crop exists, so the plate can be read and the owner found.
# A pedestrian event has no car, so it never runs OCR.
PLATE_OCR_KINDS = set(
    item.strip()
    for item in _env("TRAFFIC_PLATE_OCR_KINDS", "red_light,wrong_way,stalled,accident").split(",")
    if item.strip()
)

# When no registered owner matches (or the event is not about a car at all,
# such as a pedestrian in the crosswalk) the alert goes to the traffic control
# chat instead of being dropped. Set the address with TRAFFIC_ALERT_CHAT_ID /
# TRAFFIC_ALERT_EMAIL; both default to the values used for Telegram and mail.
NOTIFY_OPERATOR_FALLBACK = _env_flag("TRAFFIC_NOTIFY_OPERATOR", True)
ALERT_TELEGRAM_CHAT_ID = _env("TRAFFIC_ALERT_CHAT_ID") or _env("TELEGRAM_CHAT_ID")
ALERT_EMAIL = _env("TRAFFIC_ALERT_EMAIL")

# --- plate reading --------------------------------------------------------
# Automatic reading needs an OCR backend (easyocr recommended, pytesseract as a
# lighter alternative). Without one the violation is still stored with its photo
# and the plate can be attached with: python admin.py attach-plate
PLATE_OCR_ENABLED = _env_flag("PLATE_OCR_ENABLED", True)
PLATE_OCR_LANGS = [item for item in _env("PLATE_OCR_LANGS", "ar,en").split(",") if item]
PLATE_MIN_CONFIDENCE = _env_float("PLATE_MIN_CONFIDENCE", 0.55)
PLATE_OCR_TARGET_WIDTH = _env_int("PLATE_OCR_TARGET_WIDTH", 650)
PLATE_OCR_RETRY_WIDTH = _env_int("PLATE_OCR_RETRY_WIDTH", 900)
PLATE_OCR_MAX_CANDIDATES = _env_int("PLATE_OCR_MAX_CANDIDATES", 3)
PLATE_OCR_TIME_BUDGET = _env_int("PLATE_OCR_TIME_BUDGET", 15)

MAX_ATTEMPTS = _env_int("TRAFFIC_MAX_ATTEMPTS", 5)
RETRY_BASE_SECONDS = _env_int("TRAFFIC_RETRY_BASE_SECONDS", 60)
RETRY_MAX_SECONDS = _env_int("TRAFFIC_RETRY_MAX_SECONDS", 3600)
WORKER_POLL_SECONDS = _env_int("TRAFFIC_WORKER_POLL_SECONDS", 15)


def location_for(lane):
    """Human readable place for a lane number."""
    if lane in LOCATIONS:
        return LOCATIONS[lane]
    return "Lane %s" % (lane,)


def kind_label(kind):
    """English label for one kind, used in every message."""
    return KIND_LABELS.get(kind, str(kind))


def notify_enabled(kind):
    """True when this kind is stored and sent, not only stored."""
    return kind in NOTIFY_KINDS


def plate_ocr_enabled_for(kind):
    """True when this kind has a car crop worth reading a plate from."""
    return kind in PLATE_OCR_KINDS
