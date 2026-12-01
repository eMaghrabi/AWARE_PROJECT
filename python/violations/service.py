"""Background queue that stores violations and sends the notifications.

report() is called from the detection threads and only writes one database
row, so a slow network never blocks the camera loop. A single worker thread
resolves the plate owner and sends Telegram and email independently: one
channel failing does not stop the other.
"""
import queue
import threading
import traceback

try:
    from . import config, db, notifier, plate
except ImportError:  # running this file directly
    import config
    import db
    import notifier
    import plate


class ViolationService(object):
    def __init__(self):
        self._queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._active = set()
        self._started = False

    # --- lifecycle -------------------------------------------------------
    def start(self):
        with self._lock:
            if self._started:
                return
            self._stop.clear()
            db.init_db()
            self._thread = threading.Thread(target=self._run, name="ViolationWorker", daemon=True)
            self._thread.start()
            self._started = True

    def stop(self, timeout=5.0):
        self._stop.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        self._started = False

    # --- public API ------------------------------------------------------
    def report(self, kind, photo_path=None, plate=None, lane=None, location=None,
               occurred_at=None, note=None, crop_path=None):
        """Store one event and queue its notification. Never raises.

        The plate is resolved inside the worker, never in the camera thread:
        OCR takes about a second and must not stall the detection loop.
        """
        try:
            violation_id = db.insert_violation(
                kind=kind,
                plate=plate,
                lane=lane,
                location=location,
                photo_path=photo_path,
                occurred_at=occurred_at,
                note=note,
                crop_path=crop_path,
            )
        except Exception:
            print("[VIOLATIONS] could not store %s event: %s" % (kind, traceback.format_exc(limit=1)))
            return None
        if violation_id is not None:
            self._queue.put(violation_id)
        return violation_id

    def requeue(self, violation_id):
        """Re-check one stored violation (used after a plate is attached)."""
        self._queue.put(violation_id)

    def process_now(self, violation_id):
        """Send one stored violation synchronously (used by admin.py).

        If the worker is already running in this process it is left running.
        """
        with self._lock:
            already_running = self._started
        self.start()
        try:
            self._process(violation_id)
        finally:
            if not already_running:
                self.stop(timeout=10.0)
        return db.get_violation(violation_id)

    # --- worker ----------------------------------------------------------
    def _run(self):
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=max(1, config.WORKER_POLL_SECONDS))
            except queue.Empty:
                item = -1
            if item is None:
                break
            if item == -1:
                self._sweep()
                continue
            self._process(item)
        self._drain()

    def _read_plate(self, row):
        """Automatic plate reading, inside the worker thread."""
        try:
            result = plate.read_plate(row["crop_path"])
        except Exception:
            result = None
        try:
            db.mark_plate_attempt(row["id"], result)
        except Exception:
            print("[VIOLATIONS] could not store the plate for #%s: %s" % (
                row["id"], traceback.format_exc(limit=1)))
        return result

    def _drain(self):
        """Finish what is already queued before the worker exits."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            if item in (None, -1):
                continue
            self._process(item)

    def _sweep(self):
        """Retry rows whose backoff has expired."""
        try:
            for row in db.due_rows():
                self._process(row["id"], row=row)
        except Exception:
            print("[VIOLATIONS] retry sweep failed: %s" % traceback.format_exc(limit=1))

    def _process(self, violation_id, row=None):
        # The worker and process_now() can reach the same row: only one of them
        # may send it, otherwise the owner gets the same notice twice.
        with self._lock:
            if violation_id in self._active:
                return
            self._active.add(violation_id)
        try:
            if row is None:
                row = db.get_violation(violation_id)
            if row is None:
                return
            if row["status"] in ("sent", "skipped", "recorded"):
                return
            if not config.notify_enabled(row["kind"]):
                db.finalize_status(violation_id)
                return

            if row["plate"] is None and row["crop_path"] and config.PLATE_OCR_ENABLED \
                    and not row["plate_attempted"] and config.plate_ocr_enabled_for(row["kind"]):
                self._read_plate(row)
                row = db.get_violation(violation_id)
                if row is None:
                    return

            user = db.find_user_by_plate(row["plate"]) if row["plate"] else None
            label = config.kind_label(row["kind"])
            if user is not None:
                channels = (
                    ("telegram", user["telegram_chat_id"] or config.TELEGRAM_DEFAULT_CHAT_ID),
                    ("email", user["email"]),
                )
                caption = notifier.build_caption(row)
                subject = "Traffic violation #%s - %s - %s" % (
                    row["id"],
                    label,
                    row["plate"] or "not identified",
                )
            else:
                # No registered owner matches this plate, or the event is not
                # about a car at all (a pedestrian in the crosswalk). The event
                # is still sent, to the traffic control chat, instead of being
                # dropped silently.
                if not config.NOTIFY_OPERATOR_FALLBACK:
                    db.set_status(violation_id, "unregistered")
                    return
                channels = (
                    ("telegram", config.ALERT_TELEGRAM_CHAT_ID),
                    ("email", config.ALERT_EMAIL),
                )
                if not any(address for _, address in channels):
                    db.set_status(violation_id, "unregistered")
                    return
                caption = notifier.build_caption(row, for_operator=True)
                subject = "Traffic alert #%s - %s" % (row["id"], label)

            retry_at = None
            for name, address in channels:
                status_key = "%s_status" % name
                attempts_key = "%s_attempts" % name
                if row[status_key] in ("sent", "skipped"):
                    continue
                attempts = row[attempts_key] + 1
                try:
                    if name == "telegram":
                        notifier.send_telegram(address, caption, row["photo_path"])
                    else:
                        notifier.send_email(address, subject, caption, row["photo_path"])
                except notifier.NotConfigured as exc:
                    db.set_channel(violation_id, name, "skipped", attempts=0, error=str(exc))
                    row = db.get_violation(violation_id)
                    continue
                except Exception as exc:
                    message = "%s: %s" % (type(exc).__name__, exc)
                    if attempts >= config.MAX_ATTEMPTS:
                        db.set_channel(violation_id, name, "failed", attempts=attempts, error=message)
                    else:
                        db.set_channel(violation_id, name, "pending", attempts=attempts, error=message)
                        delay = min(
                            config.RETRY_BASE_SECONDS * (2 ** (attempts - 1)),
                            config.RETRY_MAX_SECONDS,
                        )
                        retry_at = db.now_iso(delay)
                else:
                    db.set_channel(violation_id, name, "sent", attempts=attempts, error=None)
                row = db.get_violation(violation_id)

            db.finalize_status(violation_id, next_attempt_at=retry_at)
        except Exception:
            print("[VIOLATIONS] worker error on #%s: %s" % (violation_id, traceback.format_exc(limit=1)))
        finally:
            with self._lock:
                self._active.discard(violation_id)


_service = ViolationService()


def start():
    _service.start()
    return _service


def stop(timeout=5.0):
    _service.stop(timeout=timeout)


def report(kind, **kwargs):
    return _service.report(kind, **kwargs)


def requeue(violation_id):
    _service.requeue(violation_id)


def process_now(violation_id):
    return _service.process_now(violation_id)
