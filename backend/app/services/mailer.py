"""Email to people, through the SMTP account in the server's settings. With
none configured nothing is sent - the caller carries on, and the log says so."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Iterable

from app.config import settings

log = logging.getLogger(__name__)


def configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def send(to: Iterable[str], subject: str, text: str) -> bool:
    """Whether the mail was handed to the mail server. Never raises."""
    people = [p for p in dict.fromkeys(to) if p]
    if not people:
        return False
    if not configured():
        log.warning("email not sent, no mail server is configured: %s", subject)
        return False
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings.smtp_from, ", ".join(people), subject
    message.set_content(text)
    try:
        if settings.smtp_port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=20, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
        with server:
            if settings.smtp_port != 465 and settings.smtp_starttls:
                server.starttls(context=ssl.create_default_context())
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password or "")
            server.send_message(message)
        return True
    except Exception:  # noqa: BLE001 - an alert that cannot be sent never stops the work it is about
        log.exception("email not sent: %s", subject)
        return False
