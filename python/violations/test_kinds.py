"""Every violation kind is stored AND notified. Run: python test_kinds.py

One event per kind goes through service.report(), and the test checks that the
row is stored with its kind, that the English label of that kind reaches the
Telegram caption and the email subject, and that both channels end as sent.
The operator fallback (event with no registered owner) and the configurable
notify list are checked too.

Nothing leaves the machine: the network calls are replaced by a recorder.
Success prints "KINDS TEST OK" and exits 0.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

WORK_DIR = tempfile.mkdtemp(prefix="kinds_test_")
os.environ["TRAFFIC_DB"] = os.path.join(WORK_DIR, "kinds.db")
os.environ["TRAFFIC_DRY_RUN"] = "0"
os.environ["TELEGRAM_BOT_TOKEN"] = "test-token"
os.environ["TELEGRAM_CHAT_ID"] = ""
os.environ["TRAFFIC_ALERT_CHAT_ID"] = "operator-chat"
os.environ["TRAFFIC_ALERT_EMAIL"] = "control@example.com"
os.environ["SMTP_HOST"] = "smtp.example.com"
os.environ["SMTP_USER"] = "bot@example.com"
os.environ["SMTP_PASSWORD"] = "secret"
os.environ["SMTP_FROM"] = "bot@example.com"

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)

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

    def send_telegram(self, chat_id, caption, photo_path=None):
        self.telegram.append((chat_id, caption, photo_path))
        return "sent"

    def send_email(self, to_address, subject, body, photo_path=None):
        self.email.append((to_address, subject, body, photo_path))
        return "sent"


# ------------------------------------------------------------ the kind list
check("every kind has an English label",
      all(config.KIND_LABELS.get(kind) for kind in config.VIOLATION_KINDS),
      str(list(config.VIOLATION_KINDS)))
check("labels are distinct",
      len(set(config.KIND_LABELS[kind] for kind in config.VIOLATION_KINDS)) == len(config.VIOLATION_KINDS))
check("every kind notifies by default",
      config.NOTIFY_KINDS == set(config.VIOLATION_KINDS),
      str(sorted(config.NOTIFY_KINDS)))
check("labels are plain English (ascii)",
      all(all(ord(ch) < 128 for ch in label) for label in config.KIND_LABELS.values()))

# ------------------------------------------------- main.py reports each kind
with open(os.path.join(PROJECT_DIR, "main.py"), "r", encoding="utf-8") as handle:
    main_source = handle.read()
reported = set(re.findall(r'report_violation\(\s*"([a-z_]+)"', main_source))
check("main.py reports exactly the kinds the extension knows",
      reported == set(config.VIOLATION_KINDS), "main.py: %s" % sorted(reported))
check("the crosswalk alert is reported, not only drawn on screen",
      'report_violation("pedestrian"' in main_source)
check("car events hand over a crop for plate reading",
      main_source.count("save_vehicle_crop(") >= 4, str(main_source.count("save_vehicle_crop(")))
check("pedestrian events never run plate OCR",
      not config.plate_ocr_enabled_for("pedestrian"))
check("car events run plate OCR",
      all(config.plate_ocr_enabled_for(kind)
          for kind in ("red_light", "wrong_way", "stalled", "accident")))

# ------------------------------------------------------ one event per kind
db.init_db()
owner_id = db.add_user("Ahmed Hassan", telegram_chat_id="owner-chat", email="ahmed@example.com")
db.add_vehicle("ABC 123", owner_id)
photo = make_photo()

recorder = Recorder()
original = (notifier.send_telegram, notifier.send_email)
notifier.send_telegram = recorder.send_telegram
notifier.send_email = recorder.send_email
try:
    for kind in config.VIOLATION_KINDS:
        label = config.KIND_LABELS[kind]
        del recorder.telegram[:]
        del recorder.email[:]
        violation_id = db.insert_violation(kind, plate="ABC123", photo_path=photo, lane=1,
                                           note="kind test")
        row = service.process_now(violation_id)
        check("[%s] stored with its kind" % kind, row is not None and row["kind"] == kind,
              row["kind"] if row else "missing")
        check("[%s] owner resolved" % kind, row["user_id"] == owner_id, str(row["user_id"]))
        check("[%s] notice sent" % kind, row["status"] == "sent", row["status"])
        check("[%s] telegram reached the owner" % kind,
              len(recorder.telegram) == 1 and recorder.telegram[0][0] == "owner-chat",
              str(recorder.telegram[0][0] if recorder.telegram else "none"))
        check("[%s] email reached the owner" % kind,
              len(recorder.email) == 1 and recorder.email[0][0] == "ahmed@example.com",
              str(recorder.email[0][0] if recorder.email else "none"))
        check("[%s] caption carries its label" % kind,
              recorder.telegram and ("Type: %s" % label) in recorder.telegram[0][1],
              recorder.telegram[0][1][:80] if recorder.telegram else "none")
        check("[%s] subject carries its label" % kind,
              recorder.email and label in recorder.email[0][1],
              recorder.email[0][1] if recorder.email else "none")
        check("[%s] subject names the violation number" % kind,
              recorder.email and ("#%s" % violation_id) in recorder.email[0][1])
        check("[%s] caption carries the plate" % kind,
              recorder.telegram and "123ABC" in recorder.telegram[0][1])

    # ------------------------------------------- no owner: traffic control chat
    del recorder.telegram[:]
    del recorder.email[:]
    pedestrian_id = db.insert_violation("pedestrian", photo_path=photo, lane=1,
                                        note="2 pedestrian(s) in the crosswalk, signal GREEN")
    row = service.process_now(pedestrian_id)
    label = config.KIND_LABELS["pedestrian"]
    check("pedestrian event without a car is still sent", row["status"] == "sent", row["status"])
    check("pedestrian alert goes to the traffic control chat",
          recorder.telegram and recorder.telegram[0][0] == "operator-chat",
          str(recorder.telegram[0][0] if recorder.telegram else "none"))
    check("pedestrian alert email goes to the control address",
          recorder.email and recorder.email[0][0] == "control@example.com")
    check("pedestrian alert carries its label",
          recorder.telegram and label in recorder.telegram[0][1])
    check("pedestrian alert says the plate was not identified",
          recorder.telegram and "Plate: not identified" in recorder.telegram[0][1])
    check("operator alert says there is no registered owner",
          recorder.telegram and "Registered owner: none found" in recorder.telegram[0][1])
    check("pedestrian alert email subject carries the label",
          recorder.email and label in recorder.email[0][1])

    del recorder.telegram[:]
    del recorder.email[:]
    unknown_plate_id = db.insert_violation("stalled", plate="ZZZ 999", photo_path=photo, lane=2)
    row = service.process_now(unknown_plate_id)
    check("a car with no registered owner still raises an alert",
          row["status"] == "sent", row["status"])
    check("that alert goes to the control chat",
          recorder.telegram and recorder.telegram[0][0] == "operator-chat")
    check("that alert keeps the plate it read",
          recorder.telegram and "999ZZZ" in recorder.telegram[0][1],
          recorder.telegram[0][1] if recorder.telegram else "none")
finally:
    notifier.send_telegram, notifier.send_email = original

# ------------------------------------------- the notify list is configurable
script = (
    "import sys; sys.path.insert(0, %r)\n"
    "import config, db\n"
    "db.init_db()\n"
    "vid = db.insert_violation('stalled', plate='ABC123', photo_path=None)\n"
    "print(sorted(config.NOTIFY_KINDS))\n"
    "print(db.get_violation(vid)['status'])\n"
) % HERE
env = dict(os.environ)
env["TRAFFIC_NOTIFY_KINDS"] = "red_light"
result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env)
lines = [line.strip() for line in (result.stdout or "").strip().splitlines() if line.strip()]
check("TRAFFIC_NOTIFY_KINDS restricts the list", lines[:1] == ["['red_light']"], str(lines[:1]))
check("a kind outside the restricted list is only recorded",
      lines[1:2] == ["recorded"], str(lines[1:2]))
check("restricted run did not crash", result.returncode == 0, (result.stderr or "")[-300:])

env["TRAFFIC_NOTIFY_KINDS"] = "all"
result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env)
lines = [line.strip() for line in (result.stdout or "").strip().splitlines() if line.strip()]
check("TRAFFIC_NOTIFY_KINDS=all notifies every kind",
      len(eval(lines[0])) == len(config.VIOLATION_KINDS) if lines else False, str(lines[:1]))

# ------------------------------------------------------------- database view
counts = {}
for row in db.list_violations(limit=200):
    counts[row["kind"]] = counts.get(row["kind"], 0) + 1
check("every kind has at least one row",
      all(counts.get(kind, 0) >= 1 for kind in config.VIOLATION_KINDS), str(counts))

shutil.rmtree(WORK_DIR, ignore_errors=True)

print("")
print("passed: %s   failed: %s" % (len(PASSES), len(FAILURES)))
if FAILURES:
    print("FAILED: %s" % ", ".join(FAILURES))
    print("KINDS TEST FAILED")
    sys.exit(1)
print("KINDS TEST OK")
