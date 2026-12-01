"""Simulation of the whole pipeline: main.py + the violation extension.

No camera, no ESP32, no YOLO weights: the model is a fake object that returns
fixed boxes on a synthetic frame. Run it from the python folder:

    python violations/test_pipeline.py

Success prints "PIPELINE SIMULATION OK" and exits 0.
"""
import os
import shutil
import sys
import tempfile
import time
import types

WORK_DIR = tempfile.mkdtemp(prefix="pipeline_")
os.environ["TRAFFIC_DB"] = os.path.join(WORK_DIR, "pipeline.db")
os.environ["TRAFFIC_DRY_RUN"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(HERE)
sys.path.insert(0, PROJECT_DIR)
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402


def _stub_heavy_dependencies():
    """The simulation does not need torch or ultralytics, only their names."""
    try:
        import ultralytics  # noqa: F401
    except Exception:
        module = types.ModuleType("ultralytics")

        class YOLO(object):
            def __init__(self, *args, **kwargs):
                pass

            def track(self, *args, **kwargs):
                raise RuntimeError("stub YOLO: the simulation injects its own model")

        module.YOLO = YOLO
        sys.modules["ultralytics"] = module
    try:
        import torch  # noqa: F401
    except Exception:
        module = types.ModuleType("torch")
        module.cuda = types.SimpleNamespace(is_available=lambda: False)
        sys.modules["torch"] = module


_stub_heavy_dependencies()

import cv2  # noqa: E402
import main  # noqa: E402

# Import the same package objects main.py uses. Importing "db" and "service"
# directly would create a second copy of the worker and its settings.
from violations import db, plate, service  # noqa: E402

FAILURES = []
PASSES = []


def check(name, condition, detail=""):
    if condition:
        PASSES.append(name)
        print("PASS  %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL  %s  %s" % (name, detail))


class FakeTensor(object):
    def __init__(self, array):
        self.array = array

    def __getitem__(self, index):
        return FakeTensor(self.array[index])

    def __iter__(self):
        for value in self.array:
            yield value

    def __len__(self):
        return len(self.array)

    def cpu(self):
        return self

    def numpy(self):
        return self.array

    def item(self):
        return self.array.item()


class FakeBox(object):
    def __init__(self, class_id, bbox, track_id):
        self.cls = np.array([class_id])
        self.xyxy = FakeTensor(np.array([bbox], dtype=float))
        self.id = None if track_id is None else FakeTensor(np.array([track_id]))


class FakeResults(object):
    def __init__(self, boxes, frame):
        self.boxes = boxes
        self._frame = frame

    def plot(self):
        return self._frame.copy()


class FakeModel(object):
    def __init__(self):
        self.boxes = []

    def track(self, source=None, **kwargs):
        return [FakeResults(self.boxes, source)]


def wait_for(predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def frame_with_car():
    frame = np.full((540, 960, 3), 120, dtype=np.uint8)
    cv2.rectangle(frame, (150, 430), (450, 500), (40, 40, 40), -1)
    return frame


def rows_by_kind():
    counts = {}
    for row in db.list_violations(limit=500):
        counts[row["kind"]] = counts.get(row["kind"], 0) + 1
    return counts


def main_simulation():
    main.force_utf8_console()
    main.VIOLATIONS_DIR = os.path.join(WORK_DIR, "violations")
    main.EVENTS_DIR = os.path.join(WORK_DIR, "events")
    os.makedirs(main.VIOLATIONS_DIR, exist_ok=True)
    os.makedirs(main.EVENTS_DIR, exist_ok=True)

    db.init_db()
    # keep the simulation fast and deterministic: no real OCR here, the
    # benchmark script measures the real backend on real photos
    plate.register_reader(lambda image_path: None)
    worker = service.start()

    model = FakeModel()
    frame = frame_with_car()

    # ---------------------------------------------------- red light violation
    model.boxes = [FakeBox(2, (200, 180, 260, 240), 7)]
    count, ambulance, annotated = main.process_frame(model, frame, 1, "RED", 5)
    check("process_frame returns an annotated frame", annotated is not None and annotated.shape[:2] == frame.shape[:2])
    check("vehicle counted", count == 1, str(count))
    red = [row for row in db.list_violations(limit=50) if row["kind"] == "red_light"]
    check("red light violation stored", len(red) == 1, str(len(red)))
    check("violation photo saved", red and red[0]["photo_path"] and os.path.exists(red[0]["photo_path"]))
    check("violation keeps the lane", red and red[0]["lane"] == 1)
    check("violation has the lane location", red and "Lane 1" in (red[0]["location"] or ""))
    check("violation waits for a plate",
          red and red[0]["status"] in ("pending", "unregistered"),
          red[0]["status"] if red else "")

    # ------------------------------------------------- same car, no duplicate
    main.process_frame(model, frame, 1, "RED", 4)
    red = [row for row in db.list_violations(limit=50) if row["kind"] == "red_light"]
    check("one violation per track id", len(red) == 1, str(len(red)))

    # ------------------------------------------------------------- wrong way
    model.boxes = [FakeBox(2, (600, 300, 700, 360), 8)]
    main.process_frame(model, frame, 2, "GREEN", 9)
    model.boxes = [FakeBox(2, (800, 300, 900, 360), 8)]
    main.process_frame(model, frame, 2, "GREEN", 8)
    wrong = [row for row in db.list_violations(limit=50) if row["kind"] == "wrong_way"]
    check("wrong-way event stored", len(wrong) == 1, str(len(wrong)))
    check("wrong-way photo saved", wrong and wrong[0]["photo_path"] and os.path.exists(wrong[0]["photo_path"]))

    # --------------------------------------------------------------- stalled
    now = time.time()
    info = [(21, (100, 100, 200, 200), (150, 200))]
    main.update_stalled_and_accidents(1, info, now, 960, frame)
    main.update_stalled_and_accidents(1, info, now + main.STALL_SECONDS + 1.5, 960, frame)
    stalled = [row for row in db.list_violations(limit=50) if row["kind"] == "stalled"]
    check("stalled event stored", len(stalled) == 1, str(len(stalled)))
    check("stalled event is queued, not only recorded",
          stalled and stalled[0]["status"] != "recorded", stalled[0]["status"] if stalled else "")
    check("stalled event has a car crop for plate reading",
          stalled and stalled[0]["crop_path"] and os.path.exists(stalled[0]["crop_path"]))

    # -------------------------------------------------------------- accident
    pair = [(31, (300, 300, 400, 400), (350, 400)), (32, (320, 310, 420, 410), (370, 410))]
    main.update_stalled_and_accidents(1, pair, now, 960, frame)
    main.update_stalled_and_accidents(1, pair, now + main.ACCIDENT_CONFIRM_SECONDS + 1.0, 960, frame)
    accidents = [row for row in db.list_violations(limit=50) if row["kind"] == "accident"]
    check("accident event stored", len(accidents) == 1, str(len(accidents)))
    check("accident event is queued, not only recorded",
          accidents and accidents[0]["status"] != "recorded", accidents[0]["status"] if accidents else "")

    # ------------------------------------------------------------ pedestrian
    model.boxes = [FakeBox(0, (150, 200, 190, 240), 41)]
    main.process_frame(model, frame, 1, "GREEN", 9)
    pedestrians = [row for row in db.list_violations(limit=50) if row["kind"] == "pedestrian"]
    check("pedestrian event stored", len(pedestrians) == 1, str(len(pedestrians)))
    check("pedestrian event has its photo",
          pedestrians and pedestrians[0]["photo_path"] and os.path.exists(pedestrians[0]["photo_path"]))
    check("pedestrian event is queued, not only recorded",
          pedestrians and pedestrians[0]["status"] != "recorded",
          pedestrians[0]["status"] if pedestrians else "")
    main.process_frame(model, frame, 1, "GREEN", 9)
    pedestrians = [row for row in db.list_violations(limit=50) if row["kind"] == "pedestrian"]
    check("pedestrian event is not stored every frame", len(pedestrians) == 1, str(len(pedestrians)))
    model.boxes = []

    # --------------------------------------------------- plate and notice
    user_id = db.add_user("Ahmed Hassan", telegram_chat_id="111111111", email="ahmed@example.com")
    db.add_vehicle("ABC 123", user_id)
    red_id = red[0]["id"]
    db.set_plate(red_id, "abc123")
    row = service.process_now(red_id)
    check("notice sent after the plate is attached", row["status"] == "sent", row["status"])
    check("telegram marked sent", row["telegram_status"] == "sent", row["telegram_status"])
    check("email marked sent", row["email_status"] == "sent", row["email_status"])

    # --------------------------------------- automatic plate reading (worker)
    calls = []

    def reader(image_path):
        calls.append(image_path)
        return "ABC 123"

    plate.register_reader(reader)
    model.boxes = [FakeBox(2, (200, 180, 260, 240), 9)]
    main.process_frame(model, frame, 1, "RED", 3)
    latest_id = db.list_violations(limit=1)[0]["id"]
    check("car crop handed to the worker", db.get_violation(latest_id)["crop_path"] is not None)
    read_done = wait_for(lambda: db.get_violation(latest_id)["plate"] is not None)
    check("worker read the plate", read_done, str(db.get_violation(latest_id)["plate"]))
    check("reader was called with the crop", len(calls) == 1, str(calls))
    latest = db.get_violation(latest_id)
    check("plate from the reader is stored", latest["plate"] == "123ABC", str(latest["plate"]))
    check("plate source recorded", latest["plate_source"] == "text", str(latest["plate_source"]))
    check("reader plate resolves the owner", latest["user_id"] == user_id, str(latest["user_id"]))
    check("notice sent without manual work", wait_for(
        lambda: db.get_violation(latest_id)["status"] == "sent"),
        db.get_violation(latest_id)["status"])
    plate.register_reader(lambda image_path: None)

    # ------------------------------------------ extension disabled stays safe
    main.VIOLATION_EXTENSION = False
    before = db.stats()["violations"]
    paths = main.trigger_violation(frame, (100, 100, 160, 160), 99, 1)
    check("violation still saved when the extension is off", paths[0] and os.path.exists(paths[0]))
    check("nothing stored when the extension is off", db.stats()["violations"] == before)
    main.VIOLATION_EXTENSION = True

    # ------------------------------------------------- no reader, no crash
    plate.register_reader(lambda image_path: None)
    result = main.report_violation("red_light", None, 1, crop_path=None)
    check("report without a photo does not crash", result is None or isinstance(result, int))

    service.stop(timeout=10.0)
    counts = rows_by_kind()
    print("")
    print("events stored: %s" % counts)
    print("database: %s" % db.stats())


try:
    main_simulation()
finally:
    shutil.rmtree(WORK_DIR, ignore_errors=True)

print("")
print("passed: %s   failed: %s" % (len(PASSES), len(FAILURES)))
if FAILURES:
    print("FAILED: %s" % ", ".join(FAILURES))
    print("PIPELINE SIMULATION FAILED")
    sys.exit(1)
print("PIPELINE SIMULATION OK")
