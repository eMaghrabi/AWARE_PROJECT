"""Standalone demo: run it in VS Code with no camera and no credentials.

    cd python\\violations
    python sample_run.py

It uses its own sample_data folder and DRY RUN, so nothing is sent anywhere.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_DIR = os.path.join(HERE, "sample_data")
os.makedirs(SAMPLE_DIR, exist_ok=True)
os.environ.setdefault("TRAFFIC_DB", os.path.join(SAMPLE_DIR, "sample.db"))
os.environ.setdefault("TRAFFIC_DRY_RUN", "1")

sys.path.insert(0, HERE)

import numpy as np                       # noqa: E402
import cv2                               # noqa: E402

import config                            # noqa: E402
import db                                # noqa: E402
import service                           # noqa: E402


def make_sample_car(path):
    """Draw a simple car picture so the demo has a real JPEG to attach."""
    image = np.full((360, 560, 3), 210, dtype=np.uint8)
    cv2.rectangle(image, (40, 40), (520, 90), (60, 60, 60), -1)
    cv2.rectangle(image, (110, 110), (450, 260), (30, 30, 160), -1)
    cv2.rectangle(image, (160, 130), (400, 200), (180, 220, 240), -1)
    cv2.circle(image, (160, 265), 34, (20, 20, 20), -1)
    cv2.circle(image, (400, 265), 34, (20, 20, 20), -1)
    cv2.rectangle(image, (215, 290), (345, 335), (240, 240, 240), -1)
    cv2.putText(image, "ABC 123", (228, 322), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    cv2.putText(image, "SAMPLE VIOLATION PHOTO", (150, 355), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (90, 90, 90), 1)
    ok = cv2.imwrite(path, image)
    if not ok:
        raise SystemExit("could not write the sample image to %s" % path)
    return path


def main():
    print("=" * 62)
    print("Traffic violation extension - sample run (DRY RUN, no sending)")
    print("=" * 62)
    print("database: %s" % config.DB_PATH)
    print("photos:   %s" % config.PROOF_DIR)
    print("")

    db.init_db()

    if db.stats()["users"] == 0:
        ahmed = db.add_user("Ahmed Hassan", phone="01000000001",
                            telegram_chat_id="111111111", email="ahmed@example.com")
        db.add_user("Mona Ali", phone="01000000002",
                    telegram_chat_id="222222222", email="mona@example.com")
        db.add_vehicle("ABC 123", ahmed)
        db.add_vehicle("XYZ 987", 2)
        print("sample users and vehicles created")
    else:
        print("using the users already in the sample database")

    photo = make_sample_car(os.path.join(SAMPLE_DIR, "sample_car.jpg"))
    print("sample car photo: %s" % photo)
    print("delete the sample_data folder to start from zero")
    print("")

    worker = service.start()

    first = service.report("red_light", photo_path=photo, plate="abc123", lane=1,
                           note="sample: registered plate")
    second = service.report("red_light", photo_path=photo, plate=None, lane=2,
                            note="sample: plate could not be read")
    third = service.report("wrong_way", photo_path=photo, plate="XYZ 987", lane=2,
                           note="sample: wrong-way driving")
    fourth = service.report("stalled", photo_path=photo, plate="ABC123", lane=1,
                            note="sample: stalled vehicle")
    fifth = service.report("pedestrian", photo_path=photo, lane=1,
                           note="sample: pedestrian in the crosswalk")

    print("")
    print("waiting for the notification worker...")
    service.stop(timeout=10.0)

    print("")
    print("-" * 62)
    print("stored violations")
    print("-" * 62)
    for row in db.list_violations(limit=10):
        print("#%-3s %-11s plate=%-8s lane=%s status=%-12s telegram=%-8s email=%s" % (
            row["id"], row["kind"], row["plate"] or "-", row["lane"], row["status"],
            row["telegram_status"], row["email_status"]))

    print("")
    print("-" * 62)
    print("what happened")
    print("-" * 62)
    print("violation %s: plate ABC123 is registered, so Telegram and email were prepared" % first)
    print("violation %s: no plate and no control chat, so it stays 'unregistered'" % second)
    print("violation %s: wrong-way notice prepared for the second user" % third)
    print("violation %s: stalled vehicle, notified like every other type" % fourth)
    print("violation %s: pedestrian event, no car, so it goes to the control chat" % fifth)

    print("")
    print("Attach a plate later and the notice is sent right away:")
    print("    python admin.py attach-plate --violation %s --plate ABC123" % second)
    print("")
    print("Other commands: python admin.py where | users | violations | export | backup")
    print("")
    print("SAMPLE RUN OK")
    print("note: DRY RUN prints the messages instead of sending them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
