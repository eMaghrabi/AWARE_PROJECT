# Manual steps

Everything the code cannot do by itself, in the order that works. Steps 1-5 are
enough to see the system run. Steps 6-10 make the notices and the plate reading
work for real.

Commands are shown for Windows (PowerShell, VS Code terminal) and for Linux /
Raspberry Pi. Run the `admin.py` commands from the `python/violations` folder.

---

## 1. Copy the files into your project

Copy these into your project, keeping the same structure:

```
python/main.py                     (replaces yours)
python/requirements.txt            (new)
python/violations/                 (new folder, whole thing)
CHANGES.md, MANUAL_STEPS.md        (notes only, not needed to run)
```

Nothing else in your project changes: the ESP32 code, the streams, the lane
geometry and the YOLO settings are yours, untouched.

## 2. Install the Python packages

Windows:

```
cd python
pip install -r requirements.txt
```

Raspberry Pi / Linux:

```
cd python
python3 -m pip install -r requirements.txt
```

On a Pi, if `opencv-python` fails to build (no desktop), install the headless
one instead:

```
python3 -m pip install ultralytics lap numpy requests
python3 -m pip install opencv-python-headless
```

`lap` is needed by YOLO tracking; it is not always pulled in automatically.

## 3. Install the plate reader (optional but this is the new feature)

Recommended:

```
pip install easyocr
```

About 1 GB with torch. The first run downloads the OCR models (about 100 MB),
after that it works offline. On a Raspberry Pi 4 it works on the CPU, about 3-5
seconds per photo, and it runs in the background worker so the video does not
stop.

Lighter alternative:

```
pip install pytesseract
sudo apt install tesseract-ocr tesseract-ocr-ara      # Pi / Linux
```

Without either one the pipeline still runs: every violation is stored with its
photo and the plate is attached by hand (step 10).

Check:

```
python -c "import easyocr; print('easyocr ok')"
```

## 4. Telegram bot

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username.
   It answers with a token like `123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ`.
   That is `TELEGRAM_BOT_TOKEN`.
2. **Open your new bot's chat and press Start (send it any message).** A bot
   cannot write to someone who never started it; without this the send fails
   with "chat not found" or "bot can't initiate conversation".
3. Get your numeric chat id: send a message to the bot, then open
   `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser and read
   `"chat":{"id":123456789`. That number is the chat id of the person who wrote.
   For a group: add the bot to the group, send a message there, and use the
   negative id (it starts with `-`).
4. Every user you register needs their own chat id in
   `python admin.py add-user --telegram <id>`. Each of them must press Start on
   your bot once, otherwise their notice cannot be delivered.

## 5. Gmail / SMTP (for email notices)

1. Google account -> Security -> turn on **2-Step Verification**.
2. Security -> **App passwords** -> create one for "Mail". Copy the 16
   characters (spaces do not matter).
3. Use it as `SMTP_PASSWORD`. The normal Google password does **not** work.

`SMTP_HOST` (`smtp.gmail.com`) and `SMTP_PORT` (`587`) are already the defaults.
`SMTP_USER` and `SMTP_FROM` are your Gmail address.

## 6. Where the values go

Two ways, pick one.

**A. Environment variables before starting** (nothing is written into the code):

Windows PowerShell:

```
$env:TELEGRAM_BOT_TOKEN = "123456789:ABC..."
$env:TRAFFIC_ALERT_CHAT_ID = "123456789"
$env:SMTP_USER = "yourmail@gmail.com"
$env:SMTP_PASSWORD = "the16charapppassword"
$env:SMTP_FROM = "yourmail@gmail.com"
python main.py
```

Raspberry Pi / Linux:

```
export TELEGRAM_BOT_TOKEN="123456789:ABC..."
export TRAFFIC_ALERT_CHAT_ID="123456789"
export SMTP_USER="yourmail@gmail.com"
export SMTP_PASSWORD="the16charapppassword"
export SMTP_FROM="yourmail@gmail.com"
python3 main.py --headless
```

**B. Defaults inside the code**: `python/violations/config.py`. Every setting is
there with the environment variable name next to it. Do not commit real secrets
to GitHub if the repository is public.

Settings you will most likely touch:

| variable | what to put |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | token from BotFather |
| `TRAFFIC_ALERT_CHAT_ID` | your own chat id: receives pedestrian and accident alerts, and anything with no registered owner |
| `TRAFFIC_ALERT_EMAIL` | optional mailbox for the same alerts |
| `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Gmail address + app password |
| `TRAFFIC_LOCATION_1`, `TRAFFIC_LOCATION_2` | the place name written in the message |
| `TRAFFIC_NOTIFY_KINDS` | `all` (default) or e.g. `red_light,wrong_way` |
| `TRAFFIC_DRY_RUN` | `1` prints the messages instead of sending them |
| `TRAFFIC_DB` | database file, default `python/traffic.db` |

## 7. Register the people and their cars

```
cd python/violations
python admin.py add-user --name "Ahmed Hassan" --phone 01000000000 --telegram 123456789 --email ahmed@example.com
python admin.py add-vehicle --plate "2594 SG" --user 1
```

- `--user` is the number printed by `python admin.py users`.
- One `add-vehicle` per car. The plate can be typed in Arabic or in Latin; both
  become the same key (`2594 SG` -> `2594SG`).
- Check what is stored: `python admin.py where` and `python admin.py users`.

## 8. Camera, ESP32 and geometry settings in `main.py`

These are yours and unchanged; they must match your site:

| name in `main.py` | what it is |
| --- | --- |
| `CAM1_URL`, `CAM2_URL` | the two ESP32-CAM MJPEG streams (port 81) |
| `ESP32_URL` | the ESP32 main controller (`/update`, port 80) |
| `MODEL_PATH` | `python/yolov8n.pt`, the file must be there |
| `LANE_LINES` | the stop line of each lane (still the placeholder points) |
| `LANE_FLOW_VECTORS` | the correct direction of each lane, used by wrong-way |
| `CROSSWALK_ZONES` | the crosswalk polygon of each lane, used by the pedestrian alert |
| `STALL_SECONDS`, `ACCIDENT_CONFIRM_SECONDS` | how long before an event counts |
| `PEDESTRIAN_EVENT_COOLDOWN_SECONDS` | 30 s: do not store the same crowd again and again |

Wrong-way and pedestrian events depend on the geometry, so adjust those two
before trusting them.

## 9. Plate size and camera placement (the honest part)

The reader needs the plate to be about **90-100 pixels wide** in the frame.

How to check on your own camera: run once, then open a crop from
`python/dataset/violations/` (`*_crop.jpg`) and look at the plate width in
pixels (any image viewer shows the size, or use Paint / `python -c` with OpenCV).

If the plate is smaller than that:

- aim a camera closer to the plate line, or
- use a higher resolution stream, or
- add a second camera for the plate, or
- accept the manual step: `python admin.py attach-plate` (step 10).

An ESP32-CAM at normal intersection distance usually gives 40-70 pixels, which
is not enough. Night, motion blur, rain and a dirty plate also fail. This is a
general OCR, not a trained plate recognition system.

## 10. First run: dry run, then real

Dry run (nothing is sent, the messages are printed in the console):

```
set TRAFFIC_DRY_RUN=1          # Windows cmd
$env:TRAFFIC_DRY_RUN = "1"     # PowerShell
export TRAFFIC_DRY_RUN="1"     # Pi / Linux
python main.py
```

When the text looks right, remove the variable and run again for real sending.

On a Pi without a monitor, add `--headless` so the two OpenCV windows are not
opened:

```
python3 main.py --headless
```

## 11. When the plate could not be read

```
python admin.py violations
python admin.py attach-plate --violation 7 --plate "2594 SG"
```

The notice goes out right after that. `python admin.py retry --violation 7`
sends a stored violation again.

## 12. Start it automatically on the Pi (optional)

`/etc/systemd/system/traffic.service`:

```
[Unit]
Description=Traffic monitoring
After=network-online.target

[Service]
WorkingDirectory=/home/pi/AWARE-project/python
ExecStart=/usr/bin/python3 /home/pi/AWARE-project/python/main.py --headless
Restart=always
Environment=TELEGRAM_BOT_TOKEN=123456789:ABC...
Environment=TRAFFIC_ALERT_CHAT_ID=123456789
Environment=SMTP_USER=yourmail@gmail.com
Environment=SMTP_PASSWORD=the16charapppassword

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload
sudo systemctl enable --now traffic
journalctl -u traffic -f
```

## 13. Backup

```
python admin.py backup --out backup.db
```

Then copy `python/dataset/violations/` and `python/dataset/events/` as well.
Do not copy a live `traffic.db` on its own: it runs in WAL mode.

---

## Not automatic (by design)

- No plate detector model is included; the OCR is general purpose.
- Nothing was tested on a real camera, a real Raspberry Pi, real Telegram or
  real Gmail, and no real street frames were used.
- The geometry (`LANE_LINES`, `LANE_FLOW_VECTORS`, `CROSSWALK_ZONES`) is still
  the placeholder from your code.
