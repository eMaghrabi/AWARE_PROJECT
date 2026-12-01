"""Tests for automatic plate reading (no camera, no network).

Run: python test_plate.py     success prints "PLATE TEST RESULT: OK".

The OCR backend is replaced by fake tokens, so these tests check the parsing,
the validation, the confidence gate and the database wiring. A separate script,
plate_benchmark.py, measures the real EasyOCR backend on real photos.
"""
import os
import shutil
import sys
import tempfile

WORK_DIR = tempfile.mkdtemp(prefix="plate_test_")
os.environ["TRAFFIC_DB"] = os.path.join(WORK_DIR, "test.db")
os.environ["TRAFFIC_DRY_RUN"] = "1"
os.environ["TELEGRAM_BOT_TOKEN"] = "test-token"
os.environ["SMTP_HOST"] = "smtp.example.com"
os.environ["SMTP_USER"] = "bot@example.com"
os.environ["SMTP_PASSWORD"] = "secret"
os.environ["SMTP_FROM"] = "bot@example.com"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
import cv2  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
import notifier  # noqa: E402
import plate  # noqa: E402
import service  # noqa: E402

FAILURES = []
PASSES = []


def check(name, condition, detail=""):
    if condition:
        PASSES.append(name)
        print("PASS  %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL  %s  %s" % (name, detail))


def make_photo(name="car.jpg", plate_box=None):
    path = os.path.join(WORK_DIR, name)
    image = np.full((600, 800, 3), 90, dtype=np.uint8)
    cv2.rectangle(image, (150, 200), (650, 560), (40, 40, 45), -1)
    if plate_box:
        x1, y1, x2, y2 = plate_box
        cv2.rectangle(image, (x1, y1), (x2, y2), (245, 245, 240), -1)
    cv2.imwrite(path, image)
    return path


# ------------------------------------------------------------------ parsing
tokens = [("\u0662\u0665\u0669\u0664", 0.92, 120.0, 160.0),
          ("\u0633\u062c", 0.88, 330.0, 160.0)]
digits, letters, confidence, used = plate.parse_tokens(tokens, height=288)
check("digits parsed from arabic-indic", digits == "2594", digits)
check("letters parsed", letters == "\u0633\u062c", letters)
check("confidence is the weakest token", abs(confidence - 0.88) < 1e-6, str(confidence))
check("valid egyptian pattern", plate.valid_pattern(digits, letters))
check("key built with latin letters", plate.build_key(digits, letters) == "2594SG",
      plate.build_key(digits, letters))

header = [("EGYPT", 0.99, 120.0, 20.0),
          ("\u0645\u0635\u0631", 0.95, 200.0, 30.0),
          ("\u0662\u0665\u0669", 0.9, 120.0, 160.0),
          ("\u0633 \u062c \u0637", 0.8, 330.0, 160.0)]
digits, letters, confidence, used = plate.parse_tokens(header, height=288)
check("country band ignored", digits == "259" and letters == "\u0633\u062c\u0637", (digits, letters))
check("header word never becomes letters", "EGYPT" not in used)

low_header = [("\u0645\u0635\u0631", 0.95, 200.0, 200.0),
              ("\u0662\u0665\u0669", 0.9, 120.0, 200.0),
              ("\u0633\u062c", 0.9, 330.0, 200.0)]
digits, letters, _, _ = plate.parse_tokens(low_header, height=288)
check("header word filtered anywhere", digits == "259" and letters == "\u0633\u062c", (digits, letters))

order = [("\u0637", 0.9, 400.0, 160.0),
         ("\u062c", 0.9, 300.0, 160.0),
         ("\u0633", 0.9, 200.0, 160.0)]
digits, letters, _, _ = plate.parse_tokens(order, height=288)
check("letters read right to left", letters == "\u0637\u062c\u0633", letters)

digits_order = [("\u0663", 0.9, 300.0, 160.0),
                ("\u0661", 0.9, 100.0, 160.0),
                ("\u0662", 0.9, 200.0, 160.0)]
digits, letters, _, _ = plate.parse_tokens(digits_order, height=288)
check("digits read left to right", digits == "123", digits)

long_word = [("PRIVATE", 0.9, 200.0, 160.0),
             ("\u0662\u0665\u0669", 0.9, 120.0, 160.0),
             ("\u0633\u062c", 0.9, 330.0, 160.0)]
digits, letters, _, _ = plate.parse_tokens(long_word, height=288)
check("long latin word is not a letter block", letters == "\u0633\u062c", letters)

check("2 digits rejected", not plate.valid_pattern("12", "\u0633\u062c"))
check("5 digits rejected", not plate.valid_pattern("12345", "\u0633\u062c"))
check("4 digits 3 letters accepted", plate.valid_pattern("8840", "\u0635\u0637\u0623"))
check("1 letter rejected", not plate.valid_pattern("123", "\u0633"))
check("4 letters rejected", not plate.valid_pattern("123", "\u0633\u062c\u0637\u0623"))

check("official letter mapping", plate.letters_to_latin("\u0635\u0637\u0639\u0649") == "CTEY",
      plate.letters_to_latin("\u0635\u0637\u0639\u0649"))
check("latin letters pass through", plate.letters_to_latin("GSI") == "GSI")

result = plate.plate_from_text("2594 \u0633 \u062c")
check("plain text becomes a plate", result is not None and result.plate == "2594SG",
      result.plate if result else "None")
check("garbage text is rejected", plate.plate_from_text("hello there") is None)
check("short text is rejected", plate.plate_from_text("12") is None)

# --------------------------------------------------------------- detection
image = cv2.imread(make_photo("locate.jpg", plate_box=(250, 420, 550, 520)))
boxes = plate.find_plate_candidates(image)
check("plate sized region found", any(
    abs((b[0] + b[2]) / 2 - 400) < 90 and abs((b[1] + b[3]) / 2 - 470) < 70 for b in boxes),
    str(boxes[:3]))
check("whole image is always a candidate", boxes[-1] == (0, 0, 800, 600), str(boxes[-1]))

# ------------------------------------------------------------------- read
photo = make_photo("read.jpg", plate_box=(250, 420, 550, 520))
original_ocr = plate._ocr_easyocr
original_reader = plate._custom_reader
try:
    plate._custom_reader = None
    plate._ocr_easyocr = lambda image: [("\u0662\u0665\u0669\u0664", 0.95, 120.0, 160.0),
                                        ("\u0633\u062c", 0.91, 330.0, 160.0)]
    found = plate.read_plate(photo)
    check("read_plate returns a plate", found is not None and found.plate == "2594SG",
          found.plate if found else "None")
    check("read_plate reports confidence", found is not None and found.confidence >= 0.9,
          str(found.confidence) if found else "")
    check("read_plate reports the backend", found is not None and found.backend == "easyocr",
          found.backend if found else "")

    plate._ocr_easyocr = lambda image: [("\u0662\u0665\u0669\u0664", 0.31, 120.0, 160.0),
                                        ("\u0633\u062c", 0.30, 330.0, 160.0)]
    check("low confidence is refused", plate.read_plate(photo) is None)

    plate._ocr_easyocr = lambda image: [("EGYPT", 0.99, 50.0, 20.0), ("PRIVATE", 0.9, 300.0, 20.0)]
    check("no plate in the photo returns None", plate.read_plate(photo) is None)

    plate._ocr_easyocr = lambda image: None
    check("missing backend returns None", plate.read_plate(photo) is None)
    check("missing file returns None", plate.read_plate(os.path.join(WORK_DIR, "nope.jpg")) is None)

    plate.register_reader(lambda image_path: "2594 \u0633 \u062c")
    custom = plate.read_plate(photo)
    check("registered reader wins", custom is not None and custom.plate == "2594SG",
          custom.plate if custom else "None")
    plate.register_reader(lambda image_path: "nonsense")
    check("registered reader with garbage is refused", plate.read_plate(photo) is None)
    plate.register_reader(None)
finally:
    plate._ocr_easyocr = original_ocr
    plate._custom_reader = original_reader

# ------------------------------------------------------------- database
db.init_db()
user_id = db.add_user("Ahmed Hassan", telegram_chat_id="111111111", email="ahmed@example.com")
db.add_vehicle("2594 \u0633 \u062c", user_id)
check("arabic plate registered", db.find_user_by_plate("2594SG") is not None)
check("reversed letter order still finds the owner",
      db.find_user_by_plate("2594GS") is not None)

recorder = []
original_telegram = notifier.send_telegram
original_email = notifier.send_email
notifier.send_telegram = lambda chat_id, caption, photo_path=None: recorder.append(("telegram", caption)) or "sent"
notifier.send_email = lambda to, subject, body, photo_path=None: recorder.append(("email", subject)) or "sent"
original_read = plate.read_plate
try:
    plate.read_plate = lambda image_path, min_confidence=None: plate.PlateResult(
        "2594SG", 0.88, raw_text="2594 SG", backend="easyocr")

    violation_id = db.insert_violation("red_light", lane=1, photo_path=photo, crop_path=photo)
    row = db.get_violation(violation_id)
    check("violation starts without a plate", row["plate"] is None)
    check("violation starts pending, waiting for the plate", row["status"] == "pending", row["status"])

    row = service.process_now(violation_id)
    check("worker reads the plate", row["plate"] == "2594SG", str(row["plate"]))
    check("plate source stored", row["plate_source"] == "easyocr", str(row["plate_source"]))
    check("plate confidence stored", row["plate_confidence"] is not None and
          abs(row["plate_confidence"] - 0.88) < 1e-6, str(row["plate_confidence"]))
    check("owner resolved from the plate", row["user_id"] == user_id)
    check("notice sent automatically", row["status"] == "sent", row["status"])
    check("notice reached both channels", len(recorder) == 2, str(recorder))

    calls = {"n": 0}

    def counted(image_path, min_confidence=None):
        calls["n"] += 1
        return plate.PlateResult("2594SG", 0.9)

    plate.read_plate = counted
    service.process_now(violation_id)
    check("ocr is not repeated for a finished violation", calls["n"] == 0, str(calls["n"]))

    plate.read_plate = lambda image_path, min_confidence=None: None
    missed_id = db.insert_violation("red_light", lane=2, photo_path=photo, crop_path=photo)
    row = service.process_now(missed_id)
    check("unreadable plate stays unregistered", row["status"] == "unregistered", row["status"])
    check("failed attempt is remembered", row["plate_attempted"] == 1)
    check("no notice without a plate", len(recorder) == 2, str(recorder))
    db.set_plate(missed_id, "2594 \u0633 \u062c", source="manual", confidence=None)
    row = service.process_now(missed_id)
    check("manual plate still sends the notice", row["status"] == "sent", row["status"])
    check("manual plate source stored", row["plate_source"] == "manual", str(row["plate_source"]))
finally:
    notifier.send_telegram = original_telegram
    notifier.send_email = original_email
    plate.read_plate = original_read

# ------------------------------------------------------------- migration
import sqlite3  # noqa: E402
conn = sqlite3.connect(config.DB_PATH)
try:
    columns = set(row[1] for row in conn.execute("PRAGMA table_info(violations)"))
finally:
    conn.close()
check("new columns exist", {"crop_path", "plate_confidence", "plate_source",
                            "plate_attempted"}.issubset(columns), str(sorted(columns)))

shutil.rmtree(WORK_DIR, ignore_errors=True)
print("")
print("passed: %s   failed: %s" % (len(PASSES), len(FAILURES)))
if FAILURES:
    print("FAILED: %s" % ", ".join(FAILURES))
    print("PLATE TEST RESULT: FAILED")
    sys.exit(1)
print("PLATE TEST RESULT: OK")
