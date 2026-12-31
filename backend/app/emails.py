"""Sending email through Resend's HTTP API (https://resend.com/docs/api-reference/emails/send-email).

The only file that knows the provider, so it can be swapped. Never log an address, a code or the provider's
reply: the reply can repeat the address.
"""

import logging

import httpx

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"


class EmailError(Exception):
    pass


class Mailer:
    def __init__(self, api_key: str, sender: str, *, dev: bool = False, transport: httpx.BaseTransport | None = None):
        self._api_key = api_key
        self._sender = sender
        self._dev = dev and not api_key
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._api_key) or self._dev

    def send(self, to: str, subject: str, text: str) -> None:
        """Call from a worker thread. Raises EmailError if it certainly wasn't sent."""
        if self._dev:
            print(f"\n--- Email (not sent, dev login is on) ---\n{subject}\n\n{text}\n---", flush=True)
            return
        try:
            with httpx.Client(timeout=10, transport=self._transport) as client:
                r = client.post(
                    RESEND_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={"from": self._sender, "to": [to], "subject": subject, "text": text},
                )
        except httpx.ReadTimeout:
            log.warning("Email service didn't answer in time")  # it may still have been sent
            return
        except httpx.HTTPError as e:
            log.warning("Email not sent: %s", type(e).__name__)
            raise EmailError from e
        if r.is_error:
            log.warning("Email not sent: the email service answered %s", r.status_code)
            raise EmailError
