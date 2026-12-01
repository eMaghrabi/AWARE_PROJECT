# Violation extension (database + owner notifications)

Adds a small database and a notification path to the traffic project:

- `users` - name, phone, Telegram chat id, email
- `vehicles` - plate -> user
- `violations` - violation number, type, plate, lane, location, time, photo path,
  and the delivery state of each channel

When the detection pipeline sees a violation it saves the photo, stores one row
and queues a Telegram message (photo + caption) and an email (photo attached).
Both channels are tried independently: if one fails the other still goes out,
and the failed one is retried later.

Everything here is plain ASCII English, on purpose.

## Violation types

Every type your `main.py` detects is stored **and** notified. Each one has its
own English label, which is what the owner sees in Telegram and in the email
subject.

| kind | label in the message | comes from | car crop for plate reading |
| --- | --- | --- | --- |
| `red_light` | Red light violation | car crosses the stop line on red | yes |
| `wrong_way` | Wrong-way driving | car moving against the lane flow | yes |
| `stalled` | Stalled vehicle | car standing still for `STALL_SECONDS` | yes |
| `accident` | Possible accident | two cars overlapping for `ACCIDENT_CONFIRM_SECONDS` | yes (the union box) |
| `pedestrian` | Pedestrian on crosswalk | pedestrian inside the crosswalk zone | no, there is no car |

The list lives in `config.VIOLATION_KINDS` and `config.KIND_LABELS`. All of them
notify by default. To notify only some of them, set:

```
TRAFFIC_NOTIFY_KINDS="red_light,wrong_way"
```

`all` (the default) or an empty value means every type. A type left out is still
stored in the database, it just does not send anything. The pedestrian event is
stored once per lane per `PEDESTRIAN_EVENT_COOLDOWN_SECONDS` (30 s) so a crowd
does not fill the database.

## Who receives the message

1. The registered owner of the plate, on Telegram and by email, when the plate
   matches a car in `vehicles`.
2. Otherwise the traffic control chat, when `TRAFFIC_ALERT_CHAT_ID` or
   `TRAFFIC_ALERT_EMAIL` is set. This is what carries pedestrian events and
   accidents where no plate could be read, so nothing is lost silently.
3. Otherwise the row stays `unregistered` and a person decides.

Turn the fallback off with `TRAFFIC_NOTIFY_OPERATOR=0`.

## Files

| file | what it does |
| --- | --- |
| `config.py` | all settings, read from environment variables |
| `db.py` | SQLite schema, plate normalization, queries, CSV export, backup |
| `notifier.py` | Telegram `sendPhoto` and SMTP email |
| `service.py` | background worker: store, look up the owner, send, retry |
| `plate.py` | finds the plate in the photo and reads it (EasyOCR or Tesseract) |
| `plate_benchmark.py` | measures the reader on your own plate photos |
| `admin.py` | command line tool for the database |
| `sample_run.py` | demo with fake data, dry run, no credentials needed |
| `test_all.py` | self test of this package |
| `test_pipeline.py` | simulation of the whole pipeline including `main.py` |
| `test_plate.py` | tests for the plate reader (parsing, validation, database) |
| `test_kinds.py` | one event per violation type, through the notification path |
| `MANUAL_STEPS.md` | everything you must set up by hand, in order (in the project root) |

## Where the data lives

- database: `python/traffic.db` (next to `main.py`)
- photos: `python/dataset/violations/` (violation proof frames and the car crop)
  and `python/dataset/events/` (wrong-way, stalled and accident snapshots). The
  database stores the absolute path of each photo it references.

The default database path is absolute and anchored to the code, so starting the
program from another folder cannot create a second empty database. Change it
with `TRAFFIC_DB`.

## Settings

| variable | default | meaning |
| --- | --- | --- |
| `TRAFFIC_DB` | `python/traffic.db` | database file |
| `TRAFFIC_DRY_RUN` | `0` | `1` prints the messages instead of sending |
| `TELEGRAM_BOT_TOKEN` | - | token from @BotFather |
| `TELEGRAM_CHAT_ID` | - | fallback chat id when a user has none |
| `SMTP_HOST` | `smtp.gmail.com` | mail server |
| `SMTP_PORT` | `587` | mail server port |
| `SMTP_USER` | - | mailbox login |
| `SMTP_PASSWORD` | - | Gmail App Password, not the normal password |
| `SMTP_FROM` | `SMTP_USER` | sender address |
| `TRAFFIC_LOCATION_1` / `_2` | `Lane 1 - main intersection` | place name used in the message |
| `TRAFFIC_NOTIFY_KINDS` | `all` | event types that notify (`all` = every type) |
| `TRAFFIC_NOTIFY_OPERATOR` | `1` | send to the control chat when no owner matches |
| `TRAFFIC_ALERT_CHAT_ID` | `TELEGRAM_CHAT_ID` | control chat for events with no owner |
| `TRAFFIC_ALERT_EMAIL` | - | control mailbox for events with no owner |
| `TRAFFIC_PLATE_OCR_KINDS` | `red_light,wrong_way,stalled,accident` | types that run plate OCR |
| `TRAFFIC_MAX_ATTEMPTS` | `5` | tries per channel before giving up |
| `PLATE_OCR_ENABLED` | `1` | read the plate automatically |
| `PLATE_MIN_CONFIDENCE` | `0.55` | below this the plate is not trusted |
| `PLATE_OCR_LANGS` | `ar,en` | EasyOCR languages |
| `PLATE_OCR_TARGET_WIDTH` | `650` | resize before OCR (this size tested best) |
| `PLATE_OCR_RETRY_WIDTH` | `900` | second try at another size |
| `PLATE_OCR_MAX_CANDIDATES` | `3` | regions tried per photo |
| `PLATE_OCR_TIME_BUDGET` | `15` | seconds the worker may spend reading one photo |

PowerShell (VS Code terminal):

```
$env:TELEGRAM_BOT_TOKEN = "123456:ABC..."
$env:SMTP_USER = "yourmail@gmail.com"
$env:SMTP_PASSWORD = "the 16 character app password"
python main.py
```

Linux / Raspberry Pi:

```
export TELEGRAM_BOT_TOKEN="123456:ABC..."
export SMTP_USER="yourmail@gmail.com"
export SMTP_PASSWORD="the 16 character app password"
python3 main.py --headless
```

`--headless` runs without the two OpenCV windows, which is what you want on a
Pi without a monitor.

## Run the demo first

```
cd python\violations
python sample_run.py
```

It creates `sample_data/sample.db`, adds two users and two cars, draws a sample
car photo and runs four events in dry run. Delete the `sample_data` folder to
start from zero.

## Daily use

```
python admin.py where          # database path, row counts, channels configured?
python admin.py users
python admin.py violations
python admin.py add-user --name "Ahmed Hassan" --phone 01000000000 --telegram 123456789 --email ahmed@example.com
python admin.py add-vehicle --plate "ABC 123" --user 1
python admin.py export --out exports      # users.csv, vehicles.csv, violations.csv
python admin.py backup --out backup.db    # consistent copy, safe while running
```

Backup: use `admin.py backup`, then copy `dataset/violations` and
`dataset/events` too. Do not copy a live `traffic.db` on its own: the database
runs in WAL mode and recent commits can sit in `traffic.db-wal`.

View the data by hand: open `traffic.db` with the VS Code "SQLite Viewer"
extension, or with DB Browser for SQLite.

## Automatic plate reading

Egyptian plates carry 3 or 4 Arabic-Indic digits and 2 or 3 Arabic letters, and
the traffic authority uses a fixed set of 17 letters with a fixed Latin
equivalent (alef=A, beh=B, jeem=G, dal=D, reh=R, seen=S, sad=C, tah=T, ain=E,
feh=F, qaf=K, lam=L, meem=M, noon=N, heh=H, waw=W, yeh=Y).

`plate.py` does three things, all inside the notification worker so the camera
loop never waits:

1. finds plate sized rectangles inside the car crop (the bright rectangle, plus
   an edge based search, plus the whole crop as a last chance)
2. reads the region with EasyOCR (Arabic + English). Tesseract with `ara` data
   is used instead when pytesseract is installed and EasyOCR is not.
3. keeps only characters that belong on a plate, drops the country/category
   band ("EGYPT", the Arabic word for Egypt, "PRIVATE", ...), checks the shape
   (3-4 digits, 2-3 letters), reads the letters right to left like Arabic, and
   converts them to the Latin key.

The result is stored with its confidence and its source (`easyocr`,
`tesseract`, `manual`), and the owner lookup runs as usual.

Install the reader:

```
pip install easyocr          # about 1 GB with torch; works on a Raspberry Pi 4
pip install pytesseract      # lighter, needs: sudo apt install tesseract-ocr tesseract-ocr-ara
```

Without any reader the pipeline still runs: every violation is stored with its
photo and stays `unregistered`.

### One key for every spelling

A plate is stored as digits first, then the Latin form of the letters:

```
"8840 GSI", "GSI 8840" and the Arabic spelling  ->  8840GSI
"2594" + the Arabic letters seen, jeem          ->  2594SG
```

The lookup also tries the letters in the other order, so an OCR result and a
manually typed plate still meet.

### What to expect

Measured here on a laptop CPU (real EasyOCR, no GPU):

| photo | plate width | result | confidence | time |
| --- | --- | --- | --- | --- |
| official plate image, 4 digits + 2 letters | 520 px | 2594SG | 1.00 | 2.8 s |
| official plate image, 3 digits + 3 letters | 520 px | 259SGT | 0.79 | 2.7 s |
| that plate pasted in a car photo | 300 px | 2594SG | 0.75 | 2.8 s |
| same, smaller | 180 px | 2594SG | 1.00 | 2.9 s |
| same, smaller again | 110 px | 2594SG | 0.98 | 2.9 s |
| same 180 px with motion blur and noise | 180 px | not read | - | - |

5 of 6 exact. The failure is the blurred one, and that is the honest picture:

- a plate needs roughly 90-100 pixels of width to be readable at all
- motion blur, night, rain, a dirty plate, a steep angle or a plate half hidden
  behind a car in front will fail
- the letter part is the weak side; digits are read reliably
- an ESP32-CAM at a normal intersection distance gives a plate of maybe 40-70
  pixels, which is not enough. Either aim a camera closer at the plate line, or
  add a second camera for the plate, or crop from a higher resolution stream.

This is a general purpose OCR, not a plate recognition system. The accurate
route is a small detector trained on your own frames (YOLOv8n on a few hundred
hand labelled plate crops from your two cameras) plus an OCR fine tuned on the
same crops. `plate.register_detector(fn)` and `plate.register_reader(fn)` are
there so that model can be dropped in without touching the rest.

Measure your own photos before trusting it:

```
python plate_benchmark.py --images plate_samples --truth plate_samples/truth.csv
```

The truth file is two columns: file name, plate (any spelling).

### When the reader is not sure

Below `PLATE_MIN_CONFIDENCE` the plate is not stored. The violation stays
`unregistered` and a person reads the photo:

```
python admin.py attach-plate --violation 7 --plate "2594 SG"
```

The notice is sent right after the plate is attached.

## Testing status

`python test_all.py` covers the package with a temporary database and fake
network objects (nothing is sent). `python test_kinds.py` pushes one event of
every violation type through the notification path and checks that each label
reaches the Telegram caption and the email subject. `python test_plate.py` covers the plate
reader with fake OCR tokens. `python test_pipeline.py` drives the real `main.py`
functions with a fake YOLO model and a synthetic frame, so the integration is
exercised without a camera. `python plate_benchmark.py` measures the real OCR
on your own photos.

Not covered by any test here: the real camera streams, the real ESP32 boards,
the Raspberry Pi itself, and real Telegram / Gmail delivery (no credentials).
