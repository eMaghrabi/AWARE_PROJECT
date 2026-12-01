"""Self test for the violation extension. Run: python test_all.py

Success prints "TEST RESULT: OK" and exits 0. The test uses a temporary
database and fake network objects: nothing is sent to Telegram or email.
"""
import os
import shutil
import sys
import tempfile
import threading
import time

WORK_DIR = tempfile.mkdtemp(prefix="traffic_test_")
os.environ["TRAFFIC_DB"] = os.path.join(WORK_DIR, "test.db")
os.environ["TRAFFIC_DRY_RUN"] = "0"
os.environ["TELEGRAM_BOT_TOKEN"] = "test-token"
os.environ["TELEGRAM_CHAT_ID"] = ""
os.environ["SMTP_HOST"] = "smtp.example.com"
os.environ["SMTP_USER"] = "bot@example.com"
os.environ["SMTP_PASSWORD"] = "secret"
os.environ["SMTP_FROM"] = "bot@example.com"
os.environ["TRAFFIC_RETRY_BASE_SECONDS"] = "60"
os.environ["TRAFFIC_MAX_ATTEMPTS"] = "3"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config          # noqa: E402
import db              # noqa: E402
import notifier        # noqa: E402
import service         # noqa: E402

FAILURES = []
PASSES = []


def check(name, condition, detail=""):
    if condition:
        PASSES.append(name)
        print("PASS  %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL  %s  %s" % (name, detail))


def make_photo(name="car.jpg"):
    path = os.path.join(WORK_DIR, name)
    with open(path, "wb") as handle:
        handle.write(b"\xff\xd8\xff\xe0fakejpegdata\xff\xd9")
    return path


class Recorder(object):
    """Stands in for the real network calls."""

    def __init__(self):
        self.telegram = []
        self.email = []
        self.telegram_error = None
        self.email_error = None

    def send_telegram(self, chat_id, caption, photo_path=None):
        self.telegram.append((chat_id, caption, photo_path))
        if self.telegram_error is not None:
            raise self.telegram_error
        return "sent"

    def send_email(self, to_address, subject, body, photo_path=None):
        self.email.append((to_address, subject, body, photo_path))
        if self.email_error is not None:
            raise self.email_error
        return "sent"


def install(recorder):
    original = (notifier.send_telegram, notifier.send_email)
    notifier.send_telegram = recorder.send_telegram
    notifier.send_email = recorder.send_email
    return original


def restore(original):
    notifier.send_telegram, notifier.send_email = original


def wait_for(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


# ---------------------------------------------------------------- plates
check("normalize puts digits first", db.normalize_plate("abc 123") == "123ABC",
      db.normalize_plate("abc 123"))
check("normalize drops dashes", db.normalize_plate("AB-123") == "123AB")
check("normalize handles None", db.normalize_plate(None) == "")
check("normalize transliterates arabic letters and digits",
      db.normalize_plate("\u0623 \u0628 \u062c \u0661\u0662\u0663") == "123ABG",
      db.normalize_plate("\u0623 \u0628 \u062c \u0661\u0662\u0663"))
check("normalize is idempotent",
      db.normalize_plate(db.normalize_plate("\u0623\u0628\u062c123")) == "123ABG")
check("normalize agrees on plate order",
      db.normalize_plate("8840 GSI") == db.normalize_plate("GSI 8840") == "8840GSI")
check("normalize uses the official plate letters",
      db.normalize_plate("\u0635 \u0637 \u0623 8840") == "8840CTA",
      db.normalize_plate("\u0635 \u0637 \u0623 8840"))

# ---------------------------------------------------------------- storage
db.init_db()
check("database file created", os.path.exists(config.DB_PATH))
user_id = db.add_user("Ahmed Hassan", phone="01000000001", telegram_chat_id="111222", email="ahmed@example.com")
user2_id = db.add_user("\u0645\u062d\u0645\u062f \u0639\u0644\u064a", phone="01000000002",
                       telegram_chat_id="333444", email="mohamed@example.com")
check("two users stored", len(db.list_users()) == 2)
key = db.add_vehicle("abc 123", user_id)
check("plate stored normalized", key == "123ABC", key)
found = db.find_user_by_plate("ABC-123")
check("lookup finds user by plate", found is not None and found["id"] == user_id)
check("lookup of unknown plate returns None", db.find_user_by_plate("ZZZ999") is None)

try:
    db.add_vehicle("", user_id)
    check("empty plate rejected", False)
except ValueError:
    check("empty plate rejected", True)

try:
    db.add_vehicle("QQQ111", 999)
    check("unknown user rejected", False)
except ValueError:
    check("unknown user rejected", True)

# ------------------------------------------------- unknown plate violation
photo = make_photo()
recorder = Recorder()
original = install(recorder)
try:
    unknown_id = db.insert_violation("red_light", plate=None, lane=1, photo_path=photo)
    row = db.get_violation(unknown_id)
    check("unknown plate stored", row is not None)
    check("unknown plate is queued for the worker", row["status"] == "pending", row["status"])
    service.process_now(unknown_id)
    row = db.get_violation(unknown_id)
    check("unknown plate with no alert address ends unregistered",
          row["status"] == "unregistered", row["status"])
    check("unknown plate sends nothing", not recorder.telegram and not recorder.email)

    # ------------------------------------------------- registered violation
    violation_id = db.insert_violation("red_light", plate="abc123", lane=1,
                                       location="Lane 1 - main intersection", photo_path=photo)
    row = service.process_now(violation_id)
    check("registered violation status sent", row["status"] == "sent", row["status"])
    check("telegram sent once", len(recorder.telegram) == 1)
    check("email sent once", len(recorder.email) == 1)
    check("telegram used the user chat id", recorder.telegram[0][0] == "111222", str(recorder.telegram[0][0]))
    check("telegram carried the photo", recorder.telegram[0][2] == photo)
    check("caption has the violation number", "#%s" % violation_id in recorder.telegram[0][1])
    check("caption has the plate", "123ABC" in recorder.telegram[0][1])
    check("email subject has the violation number", "#%s" % violation_id in recorder.email[0][1])
    check("email carried the photo", recorder.email[0][3] == photo)
    check("user_id resolved on the row", row["user_id"] == user_id)

    # ------------------------------------------- one channel fails, one sends
    recorder.telegram = []
    recorder.email = []
    recorder.telegram_error = RuntimeError("telegram error 502: bad gateway")
    failing_id = db.insert_violation("wrong_way", plate="ABC123", lane=2, photo_path=photo)
    row = service.process_now(failing_id)
    check("failed channel does not block the other", len(recorder.email) == 1)
    check("email still marked sent", row["email_status"] == "sent", row["email_status"])
    check("telegram retried later, not lost", row["telegram_status"] == "pending", row["telegram_status"])
    check("telegram attempt counted", row["telegram_attempts"] == 1, str(row["telegram_attempts"]))
    check("retry time set", row["next_attempt_at"] is not None)
    check("overall status waits for retry", row["status"] == "retrying", row["status"])

    # exhaust the retries
    db.set_channel(failing_id, "telegram", "pending", attempts=config.MAX_ATTEMPTS - 1)
    row = service.process_now(failing_id)
    check("telegram gives up after max attempts", row["telegram_status"] == "failed", row["telegram_status"])
    check("overall status partial", row["status"] == "partial", row["status"])

    # ---------------------------------------- channel not configured: skipped
    recorder.telegram = []
    recorder.email = []
    recorder.telegram_error = notifier.NotConfigured("TELEGRAM_BOT_TOKEN is not set")
    skipped_id = db.insert_violation("red_light", plate="ABC123", lane=1, photo_path=photo)
    row = service.process_now(skipped_id)
    check("unconfigured channel skipped", row["telegram_status"] == "skipped", row["telegram_status"])
    check("other channel still sent", row["email_status"] == "sent", row["email_status"])
    check("no retry when a channel is unconfigured", row["next_attempt_at"] is None)

    # ------------------------------------------- plate attached after the fact
    recorder.telegram = []
    recorder.email = []
    recorder.telegram_error = None
    late_id = db.insert_violation("red_light", plate=None, lane=2, photo_path=photo)
    check("late violation starts pending", db.get_violation(late_id)["status"] == "pending",
          db.get_violation(late_id)["status"])
    key, queued = db.set_plate(late_id, "abc 123")
    check("attaching a registered plate queues a notice", queued is True)
    row = service.process_now(late_id)
    check("late notice sent after plate attach", row["status"] == "sent", row["status"])
    check("late notice reached telegram", len(recorder.telegram) == 1)

    # ------------------------------------------------- non-notifying event kind
    recorder.telegram = []
    recorder.email = []
    event_id = db.insert_violation("unknown_event", plate="ABC123", lane=1, photo_path=photo)
    row = db.get_violation(event_id)
    check("kind outside the notify list is only recorded", row["status"] == "recorded", row["status"])
    service.process_now(event_id)
    check("kind outside the notify list sends nothing", not recorder.telegram and not recorder.email)

    # ------------------------------------------------------ worker thread path
    recorder.telegram = []
    recorder.email = []
    worker = service.start()
    queued_id = service.report("red_light", plate="ABC123", lane=1, photo_path=photo)
    sent = wait_for(lambda: db.get_violation(queued_id)["status"] == "sent")
    check("worker thread sends queued violations", sent, str(db.get_violation(queued_id)["status"]))

    # worker survives a database error in the middle of a batch
    original_get = db.get_violation
    calls = {"n": 0}

    def flaky_get(violation_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite_boom()
        return original_get(violation_id)

    class sqlite_boom(Exception):
        pass

    db.get_violation = flaky_get
    try:
        broken_id = service.report("red_light", plate="ABC123", lane=1, photo_path=photo)
        time.sleep(0.3)
    finally:
        db.get_violation = original_get
    check("worker survives a storage error", worker._thread.is_alive())
    second_id = service.report("red_light", plate="ABC123", lane=1, photo_path=photo)
    check("worker keeps working after the error", wait_for(lambda: db.get_violation(second_id)["status"] == "sent"))
    service.stop()

    # ------------------------------------------------------------- reporting
    counts = db.stats()
    check("violations counted", counts["violations"] >= 8, str(counts["violations"]))
    check("users counted", counts["users"] == 2)

    # --------------------------------------------------------- dry run branch
    config.DRY_RUN = True
    try:
        result = original[0]("999", "hello", os.path.join(WORK_DIR, "missing.jpg"))
        check("dry run returns dry-run", result == "dry-run")
        result = original[1]("a@example.com", "subject", "body", None)
        check("dry run email returns dry-run", result == "dry-run")
    finally:
        config.DRY_RUN = False

    # -------------------------------------------------------- export & backup
    export_dir = os.path.join(WORK_DIR, "exports")
    written = db.export_csv(export_dir)
    check("three csv files written", len(written) == 3 and all(os.path.exists(p) for p in written))
    with open(os.path.join(export_dir, "violations.csv"), "rb") as handle:
        head = handle.read()
    check("csv has a utf-8 bom for excel", head.startswith(b"\xef\xbb\xbf"))

    backup_path = os.path.join(WORK_DIR, "backup.db")
    db.backup(backup_path)
    check("backup file written", os.path.exists(backup_path))
    import sqlite3
    conn = sqlite3.connect(backup_path)
    try:
        total = conn.execute("SELECT count(*) FROM violations").fetchone()[0]
    finally:
        conn.close()
    check("backup readable with the same rows", total == db.stats()["violations"], "%s vs %s" % (total, db.stats()["violations"]))

    # ------------------------------------------------------ parallel writers
    errors = []

    def writer(index):
        try:
            for n in range(15):
                db.insert_violation("red_light", plate="ABC123", lane=(index % 2) + 1,
                                    photo_path=photo, note="thread %s item %s" % (index, n))
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append("%s: %s" % (type(exc).__name__, exc))

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    check("parallel writers do not lock the database", not errors, "; ".join(errors))
    check("all parallel rows stored", db.stats()["violations"] >= 8 + 60, str(db.stats()["violations"]))

    # ------------------------------------------------------------ ascii check
    package_dir = os.path.dirname(os.path.abspath(__file__))
    offenders = []
    for name in sorted(os.listdir(package_dir)):
        if not name.endswith((".py", ".md")):
            continue
        with open(os.path.join(package_dir, name), "rb") as handle:
            data = handle.read()
        if any(byte > 127 for byte in data):
            offenders.append(name)
    check("extension files are pure ascii", not offenders, ", ".join(offenders))
finally:
    restore(original)

shutil.rmtree(WORK_DIR, ignore_errors=True)

print("")
print("passed: %s   failed: %s" % (len(PASSES), len(FAILURES)))
if FAILURES:
    print("FAILED: %s" % ", ".join(FAILURES))
    print("TEST RESULT: FAILED")
    sys.exit(1)
print("TEST RESULT: OK")
