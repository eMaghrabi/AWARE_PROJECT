# What changed

The detection pipeline is the same as your `main.py`; the violation extension is
added around it. Nothing was pushed to GitHub: this folder is the code, upload
it yourself.

## Every violation type is stored and notified

- All five types your `main.py` detects are now stored **and** sent: red light,
  wrong way, stalled, accident, pedestrian. Each has its own English label in
  the Telegram caption and in the email subject (`config.KIND_LABELS`).
- The notify list is still configurable: `TRAFFIC_NOTIFY_KINDS="all"` (default,
  every type) or e.g. `"red_light,wrong_way"`. A type left out is stored only.
- The pedestrian crosswalk alert is now stored as an event too (it used to be
  only a line on the screen). It is stored once per lane per
  `PEDESTRIAN_EVENT_COOLDOWN_SECONDS` (30 s).
- Wrong-way, stalled and accident events now hand over a car crop, so the plate
  can be read and the owner found for those types as well.
- When no registered owner matches (or there is no car at all, like the
  pedestrian event) the alert goes to the traffic control chat
  (`TRAFFIC_ALERT_CHAT_ID`, `TRAFFIC_ALERT_EMAIL`) instead of being dropped.
  Turn that off with `TRAFFIC_NOTIFY_OPERATOR=0`.
- `violations/test_kinds.py` sends one event of every type through the
  notification path and checks the label, both channels and the fallback.
- `MANUAL_STEPS.md`: the numbered list of what you must do by hand.

## Added

- `python/violations/` - the extension: SQLite database (users, vehicles,
  violations), Telegram + email notice with the car photo, background worker
  with retries, `admin.py` command line tool, plate normalization, optional
  plate reader hook.
- `python/violations/README.md` - setup, commands, where the data lives.
- `python/violations/plate_benchmark.py` - measures the plate reader on your
  own photos, with a truth file.
- `python/violations/sample_run.py` - demo with fake data in dry run.
- `python/violations/test_all.py` - self test of the extension.
- `python/violations/test_pipeline.py` - simulation of the whole pipeline with
  a fake model and a synthetic frame.
- `python/violations/test_plate.py` - tests for the plate reader.
- `python/requirements.txt` - packages used by the project.
- `CHANGES.md` - this file.

## Changed in `python/main.py`

- `trigger_violation()` now returns the photo paths and stores the violation
  (type, lane, location, time, photo) and queues the owner notice, with the car
  crop for automatic plate reading.
- Wrong-way, stalled, accident and pedestrian events are stored and notified
  like the red light violation, each with its own label.
- `MODEL_PATH`, `VIOLATIONS_DIR`, `EVENTS_DIR` are absolute paths next to the
  file, so starting the program from another folder no longer writes to a
  different place or fails to find the model.
- `cv2.imwrite` results are checked; a failed write is logged instead of
  silently producing a violation with no photo.
- `--headless` flag: run without the two OpenCV windows (Raspberry Pi without a
  monitor).
- Console is set to UTF-8 at startup, so the existing Arabic log lines cannot
  crash a Windows cp1252 console or a redirected log file.
- Removed the deprecated `half=` argument from `model.track()` (ultralytics now
  prints a warning for it on every frame and picks half precision itself on
  CUDA).
- Old track ids are pruned from memory after `TRACK_PRUNE_SECONDS`; the
  violation and accident sets used to grow for the whole run.

## Automatic plate reading

- `violations/plate.py` finds the plate inside the car crop, reads it with
  EasyOCR (Arabic + English) or Tesseract, keeps only plate characters, checks
  the Egyptian shape (3-4 digits, 2-3 letters), reads the letters right to left
  and converts them with the official letter table (sad=C, ain=E, ...).
- Reading happens in the notification worker, never in the camera thread.
- New columns: `crop_path`, `plate_confidence`, `plate_source`,
  `plate_attempted`. Existing databases are migrated automatically.
- Plate keys are canonical: digits first, then the Latin letters, so "8840 GSI",
  "GSI 8840" and the Arabic spelling are one key. The lookup also tries the
  letters reversed, so OCR and manual entry meet.
- Below `PLATE_MIN_CONFIDENCE` the plate is not stored and
  `admin.py attach-plate` remains the fallback.

## Not changed

- The ESP32 code, the camera streams, the lane geometry, the timers and the
  YOLO settings are untouched.
- The plate reader is a general OCR, not a trained plate recognition system:
  see the accuracy table in `python/violations/README.md` before relying on it
  in the field.
