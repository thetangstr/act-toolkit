"""Send an optional customer receipt after a confirmed write, and claim codes by text."""

import logging
import smtplib
from email.message import EmailMessage

from actdesk.settings import Settings


logger = logging.getLogger(__name__)


class JournalSMS:
    """The only shipped text provider, a test stub: it writes each text to the journal's outbox."""

    def __init__(self, journal):
        self.journal = journal

    def __call__(self, phone, text):
        with self.journal.transaction() as db:
            db.execute("INSERT INTO outbox (at, phone, body) VALUES (?, ?, ?)", (self.journal.clock(), phone, text))


class Notifier:
    def __init__(self, settings: Settings, sms=None):
        self.settings = settings
        self.sms = sms

    def text(self, phone, body):
        try:
            self.sms(phone, body)
        except Exception:
            logger.warning("Could not send the text message.")

    def send(self, customer, subject, body):
        if self.settings.smtp is None or not customer["email"]:
            return
        try:
            message = EmailMessage()
            message["From"] = self.settings.smtp["from"]
            message["To"] = customer["email"]
            message["Subject"] = subject
            message.set_content(body)
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=4) as smtp:
                smtp.send_message(message)
        except Exception:
            logger.warning("Could not send the booking notice.")
