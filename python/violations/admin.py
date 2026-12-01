"""Command line tool for the violation database.

Run it from the violations folder:

    python admin.py where
    python admin.py users
    python admin.py violations
    python admin.py add-user --name "Ahmed Hassan" --phone 01000000000 --telegram 123456789 --email ahmed@example.com
    python admin.py add-vehicle --plate ABC123 --user 1
    python admin.py attach-plate --violation 7 --plate ABC123
    python admin.py retry --violation 7
    python admin.py export --out exports
    python admin.py backup --out backup.db
"""
import argparse
import os
import sys

try:
    from . import config, db, notifier, plate, service
except ImportError:  # running this file directly
    import config
    import db
    import notifier
    import plate
    import service


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _cell(value, width=22):
    text = "" if value is None else str(value)
    if len(text) > width:
        text = text[: width - 3] + "..."
    return text.ljust(width)


def cmd_where(_args):
    db.init_db()
    counts = db.stats()
    print("database: %s" % config.DB_PATH)
    print("photos:   %s" % config.PROOF_DIR)
    print("exists:   %s" % os.path.exists(config.DB_PATH))
    print("rows:     users=%s vehicles=%s violations=%s" % (
        counts["users"], counts["vehicles"], counts["violations"]))
    if counts["by_status"]:
        for status in sorted(counts["by_status"]):
            print("  %-12s %s" % (status, counts["by_status"][status]))
    print("telegram: %s" % ("configured" if notifier.telegram_configured() else "not configured"))
    print("email:    %s" % ("configured" if notifier.email_configured() else "not configured"))
    print("dry run:  %s" % config.DRY_RUN)
    print("plate ocr: enabled=%s backend=%s min_confidence=%s" % (
        config.PLATE_OCR_ENABLED,
        plate.backend_name(),
        config.PLATE_MIN_CONFIDENCE))


def cmd_users(_args):
    db.init_db()
    rows = db.list_users()
    if not rows:
        print("no users yet. Add one with: python admin.py add-user --name \"Name\" --telegram CHAT_ID --email mail@example.com")
        return
    print(_cell("id", 5) + _cell("name", 24) + _cell("phone", 16) + _cell("telegram", 16) + _cell("email", 28) + "cars")
    for row in rows:
        print(_cell(row["id"], 5) + _cell(row["name"], 24) + _cell(row["phone"], 16) +
              _cell(row["telegram_chat_id"], 16) + _cell(row["email"], 28) + str(row["vehicle_count"]))


def cmd_violations(args):
    db.init_db()
    rows = db.list_violations(limit=args.limit)
    if not rows:
        print("no violations stored yet.")
        return
    print(_cell("id", 5) + _cell("kind", 14) + _cell("plate", 10) + _cell("how", 9) +
          _cell("conf", 6) + _cell("lane", 6) + _cell("time", 21) + _cell("status", 13) +
          "telegram/email")
    for row in rows:
        confidence = row["plate_confidence"]
        print(_cell(row["id"], 5) + _cell(row["kind"], 14) + _cell(row["plate"], 10) +
              _cell(row["plate_source"] or "-", 9) +
              _cell("-" if confidence is None else "%.2f" % confidence, 6) +
              _cell(row["lane"], 6) + _cell(row["occurred_at"], 21) + _cell(row["status"], 13) +
              "%s/%s" % (row["telegram_status"], row["email_status"]))
    print("\nproof frames: %s" % config.PROOF_DIR)
    print("event frames: %s" % config.EVENTS_DIR)


def cmd_add_user(args):
    db.init_db()
    user_id = db.add_user(
        name=args.name,
        phone=args.phone,
        telegram_chat_id=args.telegram,
        email=args.email,
    )
    print("added user %s (%s)" % (user_id, args.name))
    if not args.telegram and not args.email:
        print("warning: this user has no telegram chat id and no email, so no notice can be sent")


def cmd_add_vehicle(args):
    db.init_db()
    key = db.add_vehicle(args.plate, args.user)
    user = db.get_user(args.user)
    print("plate %s registered for user %s (%s)" % (key, args.user, user["name"]))


def cmd_attach_plate(args):
    db.init_db()
    if db.get_violation(args.violation) is None:
        print("violation %s does not exist" % args.violation)
        return 1
    key, queued = db.set_plate(args.violation, args.plate)
    print("violation %s now has plate %s" % (args.violation, key))
    if not queued:
        print("no notification: the plate is not registered to a user, or this event type does not notify")
        return 0
    row = service.process_now(args.violation)
    print("notification result: status=%s telegram=%s email=%s" % (
        row["status"], row["telegram_status"], row["email_status"]))
    if row["last_error"]:
        print("last error: %s" % row["last_error"])
    return 0


def cmd_retry(args):
    db.init_db()
    row = db.get_violation(args.violation)
    if row is None:
        print("violation %s does not exist" % args.violation)
        return 1
    db.set_channel(args.violation, "telegram", "pending", attempts=0)
    db.set_channel(args.violation, "email", "pending", attempts=0)
    db.finalize_status(args.violation, next_attempt_at=None)
    row = service.process_now(args.violation)
    print("violation %s retried: status=%s telegram=%s email=%s" % (
        args.violation, row["status"], row["telegram_status"], row["email_status"]))
    if row["last_error"]:
        print("last error: %s" % row["last_error"])
    return 0


def cmd_export(args):
    db.init_db()
    for path in db.export_csv(args.out):
        print("wrote %s" % path)


def cmd_backup(args):
    db.init_db()
    path = db.backup(args.out)
    print("wrote %s (consistent copy, safe while the program is running)" % path)
    print("copy the photo folders too: %s and %s" % (config.PROOF_DIR, config.EVENTS_DIR))


def build_parser():
    parser = argparse.ArgumentParser(description="Traffic violation database tool")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("where", help="show the database path and row counts")

    sub.add_parser("users", help="list users")

    violations = sub.add_parser("violations", help="list stored violations")
    violations.add_argument("--limit", type=int, default=50)

    add_user = sub.add_parser("add-user", help="create a user")
    add_user.add_argument("--name", required=True)
    add_user.add_argument("--phone", default=None)
    add_user.add_argument("--telegram", default=None, help="telegram chat id")
    add_user.add_argument("--email", default=None)

    add_vehicle = sub.add_parser("add-vehicle", help="register a plate to a user")
    add_vehicle.add_argument("--plate", required=True)
    add_vehicle.add_argument("--user", type=int, required=True)

    attach = sub.add_parser("attach-plate", help="set the plate of a stored violation and queue its notice")
    attach.add_argument("--violation", type=int, required=True)
    attach.add_argument("--plate", required=True)

    retry = sub.add_parser("retry", help="send one stored violation again")
    retry.add_argument("--violation", type=int, required=True)

    export = sub.add_parser("export", help="write users.csv, vehicles.csv and violations.csv")
    export.add_argument("--out", default="exports")

    backup = sub.add_parser("backup", help="write a consistent copy of the database")
    backup.add_argument("--out", default="backup.db")

    return parser


def main(argv=None):
    _utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    handlers = {
        "where": cmd_where,
        "users": cmd_users,
        "violations": cmd_violations,
        "add-user": cmd_add_user,
        "add-vehicle": cmd_add_vehicle,
        "attach-plate": cmd_attach_plate,
        "retry": cmd_retry,
        "export": cmd_export,
        "backup": cmd_backup,
    }
    return handlers[args.command](args) or 0


if __name__ == "__main__":
    sys.exit(main())
