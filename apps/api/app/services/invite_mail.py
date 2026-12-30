"""Delivery is injectable. Development prints neither credentials nor addresses."""

import logging
from typing import Protocol


class Sender(Protocol):
    def send(self, email: str, secret: str) -> None: ...


class ConsoleSender:
    def send(self, email: str, secret: str) -> None:
        logging.getLogger(__name__).info("Organization invite prepared (development)")
