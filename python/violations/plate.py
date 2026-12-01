"""Reading the plate number of a violating car.

Egyptian plates carry 3 or 4 Arabic-Indic digits and 2 or 3 Arabic letters
(the official letter set and its Latin equivalents are listed below). This
module finds the plate inside a photo, reads it with an OCR backend and turns
the result into the same normalized key the database uses.

Backends, in order of preference:

1. a reader you register with register_reader(fn) - fn(image_path) -> text
2. EasyOCR (Arabic + English), if installed:  pip install easyocr
3. Tesseract through pytesseract, if installed (needs the "ara" language data)

Nothing here is allowed to break the detection pipeline: every failure returns
None and the violation is stored without a plate, so admin.py attach-plate can
be used later.
"""
import os
import threading
import time

try:
    from . import config, db
except ImportError:  # running this file directly
    import config
    import db

# The 17 letters the Egyptian traffic authority uses on plates, with the Latin
# letter the authority itself pairs with each one (Wikipedia, "Vehicle
# registration plates of Egypt": alef=A, beh=B, jeem=G, dal=D, reh=R, seen=S,
# sad=C, tah=T, ain=E, feh=F, qaf=K, lam=L, meem=M, noon=N, heh=H, waw=W,
# yeh=Y). Written as escapes so this file stays pure ASCII.
PLATE_LETTERS = [
    "\u0623", "\u0628", "\u062c", "\u062f", "\u0631", "\u0633", "\u0635",
    "\u0637", "\u0639", "\u0641", "\u0642", "\u0644", "\u0645", "\u0646",
    "\u0647", "\u0648", "\u0649",
]
LETTER_TO_LATIN = {
    "\u0623": "A", "\u0628": "B", "\u062c": "G", "\u062f": "D",
    "\u0631": "R", "\u0633": "S", "\u0635": "C", "\u0637": "T",
    "\u0639": "E", "\u0641": "F", "\u0642": "K", "\u0644": "L",
    "\u0645": "M", "\u0646": "N", "\u0647": "H", "\u0648": "W",
    "\u0649": "Y",
}
ARABIC_DIGITS = {
    "\u0660": "0", "\u0661": "1", "\u0662": "2", "\u0663": "3", "\u0664": "4",
    "\u0665": "5", "\u0666": "6", "\u0667": "7", "\u0668": "8", "\u0669": "9",
    "\u06f0": "0", "\u06f1": "1", "\u06f2": "2", "\u06f3": "3", "\u06f4": "4",
    "\u06f5": "5", "\u06f6": "6", "\u06f7": "7", "\u06f8": "8", "\u06f9": "9",
}

# Words printed on the plate itself (country and category band). They must never
# be mistaken for plate letters. Escapes again, to keep this file ASCII.
HEADER_WORDS = set([
    "egypt", "private", "police", "taxi", "tourist", "transport", "public",
    "government", "diplomatic", "consulate", "temporary", "trailer",
    "\u0645\u0635\u0631",                                   # Egypt
    "\u0623\u062c\u0631\u0629",                             # taxi
    "\u0646\u0642\u0644",                                   # transport
    "\u0633\u064a\u0627\u062d\u0629",                       # tourism
    "\u0634\u0631\u0637\u0629",                             # police
    "\u062d\u0643\u0648\u0645\u0629",                       # government
    "\u0645\u0644\u0643\u064a",                             # private (ownership)
])

MIN_DIGITS = 3
MAX_DIGITS = 4
MIN_LETTERS = 2
MAX_LETTERS = 3

_lock = threading.Lock()
_custom_reader = None
_custom_detector = None
_easyocr_reader = None
_easyocr_failed = False
_tesseract_failed = False


class PlateResult(object):
    """What the reader found: the key, how sure it is and where it looked."""

    def __init__(self, plate, confidence, raw_text="", backend="", box=None):
        self.plate = plate
        self.confidence = float(confidence)
        self.raw_text = raw_text
        self.backend = backend
        self.box = box

    def __repr__(self):
        return "PlateResult(plate=%r, confidence=%.2f, backend=%r)" % (
            self.plate, self.confidence, self.backend)


# ------------------------------------------------------------------ setup
def register_reader(function):
    """Register a custom OCR: fn(image_path) -> text (or None)."""
    global _custom_reader
    with _lock:
        _custom_reader = function


def register_detector(function):
    """Register a plate locator: fn(image) -> list of (x1, y1, x2, y2)."""
    global _custom_detector
    with _lock:
        _custom_detector = function


def easyocr_available():
    return _load_easyocr() is not None


def _load_easyocr():
    global _easyocr_reader, _easyocr_failed
    with _lock:
        if _easyocr_reader is not None or _easyocr_failed:
            return _easyocr_reader
        try:
            import easyocr  # type: ignore
            _easyocr_reader = easyocr.Reader(
                list(config.PLATE_OCR_LANGS), gpu=False, verbose=False)
        except Exception:
            _easyocr_failed = True
            _easyocr_reader = None
        return _easyocr_reader


# ------------------------------------------------------------- OCR backends
def _ocr_easyocr(image):
    """Return tokens [(text, confidence, x_center, y_center)]."""
    reader = _load_easyocr()
    if reader is None:
        return None
    try:
        raw = reader.readtext(image, detail=1, paragraph=False)
    except Exception:
        return None
    tokens = []
    for item in raw:
        box, text, confidence = item[0], item[1], item[2]
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        tokens.append((str(text), float(confidence), sum(xs) / len(xs), sum(ys) / len(ys)))
    return tokens


def _ocr_tesseract(image):
    global _tesseract_failed
    if _tesseract_failed:
        return None
    try:
        import pytesseract  # type: ignore
        data = pytesseract.image_to_data(
            image, lang="ara+eng", output_type=pytesseract.Output.DICT)
    except Exception:
        _tesseract_failed = True
        return None
    tokens = []
    for index, text in enumerate(data.get("text", [])):
        text = (text or "").strip()
        if not text:
            continue
        try:
            confidence = float(data["conf"][index]) / 100.0
        except (TypeError, ValueError):
            confidence = 0.0
        width = float(data["width"][index] or 1)
        height = float(data["height"][index] or 1)
        x_center = float(data["left"][index]) + width / 2.0
        y_center = float(data["top"][index]) + height / 2.0
        tokens.append((text, max(0.0, min(1.0, confidence)), x_center, y_center))
    return tokens


def _ocr(image, backend=None):
    """Try the custom reader, then EasyOCR, then Tesseract."""
    if _custom_reader is not None:
        # the custom reader works on a file path, see read_plate()
        return None, ""
    if backend in (None, "easyocr"):
        tokens = _ocr_easyocr(image)
        if tokens:
            return tokens, "easyocr"
    if backend in (None, "tesseract"):
        tokens = _ocr_tesseract(image)
        if tokens:
            return tokens, "tesseract"
    return None, ""


# ------------------------------------------------------- plate localization
def _bright_candidates(image, limit=3):
    """Egyptian plates are the brightest, roughly 2:1 to 6:1 rectangle in a car."""
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    mean = float(blur.mean())
    deviation = float(blur.std())
    threshold = max(float(np.percentile(blur, 85)), mean + deviation, mean + 12.0)
    _, bright = cv2.threshold(blur, min(threshold, 250), 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 7))
    closed = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if h < 16 or w < 40:
            continue
        ratio = w / float(h)
        if ratio < 1.4 or ratio > 8.0:
            continue
        if (w * h) < (width * height * 0.0015):
            continue
        if float(gray[y:y + h, x:x + w].mean()) < 120:
            continue
        boxes.append((x, y, x + w, y + h, w * h))
    boxes.sort(key=lambda item: item[4], reverse=True)
    return [(x1, y1, x2, y2) for x1, y1, x2, y2, _ in boxes[:limit]]


def _edge_candidates(image, limit=3):
    """Second chance: strong vertical edges closed into a wide rectangle."""
    import cv2

    height, width = image.shape[:2]
    boxes = []
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        gray = cv2.bilateralFilter(gray, 11, 17, 17)
        grad_x = cv2.Sobel(gray, cv2.CV_8U, 1, 0, ksize=3)
        _, binary = cv2.threshold(grad_x, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 5))
        closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
        closed = cv2.erode(closed, None, iterations=2)
        closed = cv2.dilate(closed, None, iterations=2)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if h < 20 or w < 40:
                continue
            ratio = w / float(h)
            if ratio < 1.6 or ratio > 6.5:
                continue
            if (w * h) < (width * height * 0.004):
                continue
            boxes.append((x, y, x + w, y + h, w * h))
    except Exception:
        boxes = []
    boxes.sort(key=lambda item: item[4], reverse=True)
    return [(x1, y1, x2, y2) for x1, y1, x2, y2, _ in boxes[:limit]]


def find_plate_candidates(image, limit=None):
    """Plate sized regions inside a car crop, most likely first.

    The whole image is always the last candidate, so a plate the locator misses
    still has a chance when the crop is already tight.
    """
    limit = limit or config.PLATE_OCR_MAX_CANDIDATES
    boxes = _bright_candidates(image, limit) + _edge_candidates(image, limit)

    def overlap(first, second):
        x1 = max(first[0], second[0])
        y1 = max(first[1], second[1])
        x2 = min(first[2], second[2])
        y2 = min(first[3], second[3])
        if x2 <= x1 or y2 <= y1:
            return 0.0
        inter = float((x2 - x1) * (y2 - y1))
        area = float((first[2] - first[0]) * (first[3] - first[1]) +
                     (second[2] - second[0]) * (second[3] - second[1]) - inter)
        return inter / area if area > 0 else 0.0

    unique = []
    for box in boxes:
        if any(overlap(box, kept) > 0.5 for kept in unique):
            continue
        unique.append(box)
        if len(unique) >= limit:
            break

    height, width = image.shape[:2]
    unique.append((0, 0, width, height))
    return unique


def _crop(image, box, margin=0.06):
    height, width = image.shape[:2]
    x1, y1, x2, y2 = box
    pad_x = int((x2 - x1) * margin)
    pad_y = int((y2 - y1) * margin)
    x1 = max(0, x1 - pad_x)
    y1 = max(0, y1 - pad_y)
    x2 = min(width, x2 + pad_x)
    y2 = min(height, y2 + pad_y)
    if x2 <= x1 or y2 <= y1:
        return None
    return image[y1:y2, x1:x2]


def _prepare(region, target_width=None):
    """Upscale and normalise contrast: OCR needs height, not colour."""
    import cv2

    target_width = target_width or config.PLATE_OCR_TARGET_WIDTH
    height, width = region.shape[:2]
    if width < target_width:
        scale = target_width / float(width)
        region = cv2.resize(region, (int(width * scale), int(height * scale)),
                            interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY) if region.ndim == 3 else region
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


# ------------------------------------------------------------ text parsing
_DIGIT_CHARS = set(ARABIC_DIGITS) | set("0123456789")
_LETTER_CHARS = set(PLATE_LETTERS)


def _is_header(text, y_center, height):
    plain = text.strip().lower()
    if not plain:
        return True
    compact = plain.replace(" ", "")
    if compact in HEADER_WORDS or plain in HEADER_WORDS:
        return True
    if height and y_center < height * 0.22:
        return True
    return False


def parse_tokens(tokens, height=None):
    """Turn OCR tokens into (digits, letters, confidence, used_texts)."""
    digit_items = []
    letter_tokens = []
    for text, confidence, x_center, y_center in tokens:
        cleaned = text.strip()
        if not cleaned or _is_header(cleaned, y_center, height):
            continue
        digit_run = []
        letter_run = []
        for character in cleaned:
            if character in _DIGIT_CHARS:
                digit_run.append(ARABIC_DIGITS.get(character, character))
            elif character in _LETTER_CHARS:
                letter_run.append(character)
            elif character.isalpha() and character.isascii():
                letter_run.append(character.upper())
        if digit_run:
            digit_items.append((x_center, "".join(digit_run), confidence))
        if letter_run:
            if len(letter_run) > MAX_LETTERS:
                continue
            letter_tokens.append((x_center, "".join(letter_run), confidence))

    digit_items.sort(key=lambda item: item[0])
    digits = "".join(item[1] for item in digit_items)
    used = [item[2] for item in digit_items]

    # Arabic is read right to left: the rightmost letter block comes first.
    letter_tokens.sort(key=lambda item: item[0], reverse=True)
    letters = "".join(item[1] for item in letter_tokens)
    used.extend(item[2] for item in letter_tokens)

    confidence = min(used) if used else 0.0
    return digits, letters, confidence, [item[1] for item in digit_items] + \
        [item[1] for item in letter_tokens]


def letters_to_latin(letters):
    out = []
    for character in letters:
        if character in LETTER_TO_LATIN:
            out.append(LETTER_TO_LATIN[character])
        elif character.isascii() and character.isalpha():
            out.append(character.upper())
    return "".join(out)


def build_key(digits, letters):
    """Canonical plate key: digits first, then the Latin form of the letters."""
    if not digits or not letters:
        return ""
    return db.normalize_plate(digits + letters_to_latin(letters))


def valid_pattern(digits, letters):
    return (MIN_DIGITS <= len(digits) <= MAX_DIGITS and
            MIN_LETTERS <= len(letters) <= MAX_LETTERS)


def plate_from_text(text):
    """Parse a plain string (used by custom readers and by the tests)."""
    tokens = [(text, 1.0, 0.0, 1.0)]
    digits, letters, confidence, _ = parse_tokens(tokens, height=None)
    if not valid_pattern(digits, letters):
        return None
    return PlateResult(build_key(digits, letters), confidence, raw_text=text,
                       backend="text")


# ---------------------------------------------------------------- main API
def read_plate(image_path, min_confidence=None):
    """Read the plate from a photo. Returns PlateResult or None.

    None means "no plate I trust": the caller stores the violation without a
    plate and a human can attach it with admin.py attach-plate.
    """
    if not image_path or not os.path.exists(image_path):
        return None
    min_confidence = config.PLATE_MIN_CONFIDENCE if min_confidence is None else min_confidence

    reader = _custom_reader
    if reader is not None:
        try:
            text = reader(image_path)
        except Exception:
            text = None
        if text:
            result = plate_from_text(str(text))
            if result is not None and result.confidence >= min_confidence:
                return result
            if result is not None:
                return None

    try:
        import cv2
    except Exception:
        return None
    image = cv2.imread(image_path)
    if image is None:
        return None
    height = image.shape[0]

    best = None
    detector = _custom_detector
    boxes = detector(image) if detector is not None else find_plate_candidates(image)
    seen = set()
    deadline = time.time() + max(5, config.PLATE_OCR_TIME_BUDGET)
    for box in boxes:
        if time.time() > deadline:
            break  # keep the notification worker responsive on a slow board
        region = _crop(image, box)
        if region is None:
            continue
        candidate = _read_region(region, height, box)
        if candidate is None and config.PLATE_OCR_RETRY_WIDTH != config.PLATE_OCR_TARGET_WIDTH \
                and time.time() < deadline:
            # second chance at another scale: OCR results move a lot with size
            candidate = _read_region(region, height, box,
                                     width=config.PLATE_OCR_RETRY_WIDTH)
        if candidate is None or candidate.plate in seen:
            continue
        seen.add(candidate.plate)
        if best is None or (candidate.confidence, len(candidate.plate)) > \
                (best.confidence, len(best.plate)):
            best = candidate
        if best.confidence >= min_confidence:
            break  # good enough: do not spend seconds on the other regions

    if best is not None and best.confidence >= min_confidence:
        return best
    return None


def _read_region(region, image_height, box, width=None):
    """OCR one region and turn it into a PlateResult (no threshold check)."""
    prepared = _prepare(region, target_width=width)
    tokens, backend = _ocr(prepared)
    if not tokens:
        return None
    digits, letters, confidence, used = parse_tokens(tokens, height=image_height)
    if not valid_pattern(digits, letters):
        return None
    key = build_key(digits, letters)
    if not key:
        return None
    return PlateResult(key, confidence, raw_text=" ".join(used), backend=backend, box=box)


def backend_name():
    """Which OCR backend would run here (without loading a model)."""
    if _custom_reader is not None:
        return "custom reader"
    try:
        import easyocr  # noqa: F401
        return "easyocr"
    except Exception:
        pass
    try:
        import pytesseract  # noqa: F401
        return "tesseract"
    except Exception:
        return "none"


def available():
    """True when some OCR backend can run here."""
    return backend_name() != "none"
