"""Telegram and email delivery for a violation notice.

Both functions raise NotConfigured when a channel has no credentials, so the
service can mark that channel as skipped instead of retrying forever.
"""
import os
import smtplib
from email.message import EmailMessage

import requests

try:
    from . import config
except ImportError:  # running this file directly
    import config


class NotConfigured(Exception):
    """The channel has no credentials or the user has no address for it."""


def telegram_configured():
    return bool(config.TELEGRAM_BOT_TOKEN)


def email_configured():
    return bool(config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD and config.SMTP_FROM)


def build_caption(violation, for_operator=False):
    """Short English text used for the Telegram caption and the email body.

    Every kind gets its own English label, so the reader sees at once what
    happened: red light, wrong way, stalled, accident or pedestrian.
    """
    lines = [
        "Traffic violation #%s" % violation["id"],
        "Type: %s" % config.kind_label(violation["kind"]),
        "Plate: %s" % (violation["plate"] or "not identified"),
        "Location: %s" % (violation["location"] or "unknown"),
        "Time: %s" % violation["occurred_at"],
    ]
    if violation["note"]:
        lines.append("Note: %s" % violation["note"])
    if for_operator:
        lines.append("Registered owner: none found, this alert goes to the traffic control chat.")
    lines.append("")
    lines.append("The photo of the event is attached.")
    return "\n".join(lines)


def send_telegram(chat_id, caption, photo_path=None):
    """Send the notice as a photo with caption. Falls back to text if needed."""
    if not chat_id:
        raise NotConfigured("this user has no telegram chat id")
    caption = caption[: config.CAPTION_MAX_CHARS]
    if config.DRY_RUN:
        print("[DRY RUN] telegram -> %s photo=%s" % (chat_id, photo_path))
        print(caption)
        return "dry-run"
    if not config.TELEGRAM_BOT_TOKEN:
        raise NotConfigured("TELEGRAM_BOT_TOKEN is not set")

    base = "https://api.telegram.org/bot%s" % config.TELEGRAM_BOT_TOKEN
    has_photo = bool(photo_path) and os.path.exists(photo_path) and \
        os.path.getsize(photo_path) <= config.TELEGRAM_MAX_PHOTO_BYTES
    if has_photo:
        with open(photo_path, "rb") as handle:
            response = requests.post(
                base + "/sendPhoto",
                data={"chat_id": str(chat_id), "caption": caption},
                files={"photo": (os.path.basename(photo_path), handle, "image/jpeg")},
                timeout=config.TELEGRAM_TIMEOUT,
            )
    else:
        text = caption
        if photo_path:
            text += "\n\n(photo not attached)"
        response = requests.post(
            base + "/sendMessage",
            data={"chat_id": str(chat_id), "text": text},
            timeout=config.TELEGRAM_TIMEOUT,
        )

    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code == 200 and payload.get("ok"):
        return "sent"
    description = payload.get("description") or response.text[:200]
    raise RuntimeError("telegram error %s: %s" % (response.status_code, description))


def send_email(to_address, subject, body, photo_path=None):
    """Send the notice by SMTP. The body is always UTF-8 base64."""
    if not to_address:
        raise NotConfigured("this user has no email address")
    if config.DRY_RUN:
        print("[DRY RUN] email -> %s subject=%s photo=%s" % (to_address, subject, photo_path))
        print(body)
        return "dry-run"
    if not email_configured():
        raise NotConfigured("SMTP_HOST/SMTP_USER/SMTP_PASSWORD are not set")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.SMTP_FROM
    message["To"] = to_address
    message.set_content(body, subtype="plain", charset="utf-8", cte="base64")

    if photo_path and os.path.exists(photo_path):
        with open(photo_path, "rb") as handle:
            data = handle.read()
        message.add_attachment(
            data,
            maintype="image",
            subtype="jpeg",
            filename=os.path.basename(photo_path),
        )

    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=config.SMTP_TIMEOUT) as smtp:
        smtp.ehlo()
        if config.SMTP_USE_TLS:
            smtp.starttls()
            smtp.ehlo()
        smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(message)
    return "sent"
