"""Says that a scan request came in, to one address of our own choosing.

The message holds nothing about who asked: names and emails stay in our database, and the admin
console shows them. It is sent after the visitor has their answer, once, and whatever goes wrong
with it never costs the request.
"""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger("twin.request_alerts")

MESSAGE = "New Teloverse scan request. Open the Requests page to read it."


def send(url: str) -> None:
    """Slack's incoming webhooks and ntfy.sh both take it: one reads `text`, the other shows the
    body as it is, so ntfy gets the words alone."""
    try:
        if url.startswith("https://ntfy.sh/"):
            answer = httpx.post(url, content=MESSAGE, timeout=5)
        else:
            answer = httpx.post(url, json={"text": MESSAGE}, timeout=5)
        answer.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        # The type alone: an httpx error's text carries the address, which is a secret.
        logger.warning("a scan request alert was not sent (%s)", type(error).__name__)
