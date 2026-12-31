"""Stripe boundary. A delivery is an authenticated hint to refresh one customer.

Only the fixed API origin receives credentials. Provider errors and responses never
become problem details. Invoice and session URLs are resolved on demand.
"""

from __future__ import annotations

import hmac
import json
import re
import time
from typing import Any, Protocol
from uuid import UUID

import httpx

from app.config import Offer, Settings

VERSION = "2025-03-31.basil"
HOSTS = {
    "checkout": "checkout.stripe.com",
    "portal": "billing.stripe.com",
    "invoice": "invoice.stripe.com",
}
TYPES = ("customer.subscription.", "invoice.", "checkout.session.")
Data = dict[str, Any]


class ProviderError(Exception):
    """An unavailable or inconsistent provider response."""


class Client(Protocol):
    def customer(self, account: UUID) -> str: ...
    def erase(self, customer: str) -> None: ...
    def checkout(
        self, customer: str, offer: Offer, attempt: str, trial: bool
    ) -> tuple[str, int, str]: ...
    def portal(self, customer: str) -> str: ...
    def invoice(self, customer: str, invoice: str) -> str: ...
    def snapshot(self, customer: str) -> Data: ...
    def expire(self, customer: str, session: str) -> None: ...
    def event_customer(self, event: str) -> str | None: ...
    def renewal(self, customer: str, subscription: str, stop: bool) -> None: ...


def verify(settings: Settings, body: bytes, header: str) -> tuple[str, str] | None:
    secret = settings.stripe_webhook_secret
    if not secret or settings.billing == "off":
        raise ProviderError
    fields = [part.strip().partition("=") for part in header.split(",")]
    times = [value for key, _, value in fields if key == "t"]
    if (
        len(times) != 1
        or not re.fullmatch("[0-9]{1,12}", times[0])
        or abs(int(time.time()) - int(times[0])) > 300
    ):
        raise ValueError
    digest = hmac.digest(
        secret.get_secret_value().encode(), times[0].encode() + b"." + body, "sha256"
    ).hex()
    if not any(
        hmac.compare_digest(value.encode(), digest.encode())
        for key, _, value in fields
        if key == "v1"
    ):
        raise ValueError
    return event_identity(settings, json.loads(body))


def event_identity(settings: Settings, event: Data) -> tuple[str, str] | None:
    if (
        event["livemode"] is not (settings.billing == "live")
        or event["api_version"] != VERSION
        or not re.fullmatch("evt_[A-Za-z0-9]{1,120}", event["id"])
    ):
        raise ValueError
    if not isinstance(event["type"], str) or not event["type"].startswith(TYPES):
        return None
    customer = event["data"]["object"]["customer"]
    if not re.fullmatch("cus_[A-Za-z0-9]{1,120}", customer):
        raise ValueError
    return event["id"], customer


def destination(kind: str, url: str) -> str:
    # Exact scheme, authority and slash. Reject parser-dependent separators and whitespace.
    if not url.startswith("https://" + HOSTS[kind] + "/") or re.search(r"[\x00-\x20\x7f\\]", url):
        raise ProviderError
    return url


class StripeClient:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self.transport = transport

    def _request(
        self,
        path: str,
        *,
        form: Data | None = None,
        params: Data | None = None,
        key: str | None = None,
        delete: bool = False,
        optional: bool = False,
    ) -> Data:
        secret = self.settings.stripe_secret_key
        if not secret or self.settings.billing == "off":
            raise ProviderError
        headers = {
            "Stripe-Version": VERSION,
            "Authorization": "Bearer " + secret.get_secret_value(),
        }
        if key:
            headers["Idempotency-Key"] = key
        try:
            with httpx.Client(
                transport=self.transport, trust_env=False, follow_redirects=False, timeout=3
            ) as client:
                response = client.request(
                    "DELETE" if delete else "POST" if form is not None else "GET",
                    "https://api.stripe.com/v1/" + path,
                    headers=headers,
                    data=form,
                    params=params,
                )
                if (
                    (delete or optional)
                    and response.status_code == 404
                    and response.json().get("error", {}).get("code") == "resource_missing"
                ):
                    return {"deleted": True, "id": path.split("/")[-1]} if delete else {}
                if not response.is_success:
                    raise ProviderError
                data = response.json()
        except (httpx.HTTPError, ValueError):
            raise ProviderError from None
        if not isinstance(data, dict):
            raise ProviderError
        return data

    def _check(self, row: Data, customer: str | None = None) -> None:
        if row["livemode"] is not (self.settings.billing == "live") or (
            customer and row["customer"] != customer
        ):
            raise ProviderError

    def customer(self, account: UUID) -> str:
        data = self._request("customers", form={}, key=f"customer-{account}")
        self._check(data)
        if not re.fullmatch("cus_[A-Za-z0-9]{1,120}", data["id"]):
            raise ProviderError
        return str(data["id"])

    def erase(self, customer: str) -> None:
        if not re.fullmatch("cus_[A-Za-z0-9]{1,120}", customer):
            raise ProviderError
        data = self._request("customers/" + customer, delete=True)
        if data.get("id") != customer or data.get("deleted") is not True:
            raise ProviderError

    def checkout(
        self, customer: str, offer: Offer, attempt: str, trial: bool
    ) -> tuple[str, int, str]:
        form = {
            "mode": "subscription",
            "customer": customer,
            "line_items[0][price]": offer.price_id,
            "line_items[0][quantity]": "1",
            "automatic_tax[enabled]": "true",
            "customer_update[address]": "auto",
            "success_url": self.settings.billing_return_url,
            "cancel_url": self.settings.billing_return_url,
        }
        if trial and offer.trial_days:
            form["subscription_data[trial_period_days]"] = str(offer.trial_days)
        data = self._request("checkout/sessions", form=form, key=attempt)
        self._check(data, customer)
        if not re.fullmatch("cs_[A-Za-z0-9_]+", data["id"]):
            raise ProviderError
        return destination("checkout", data["url"]), int(data["expires_at"]), data["id"]

    def expire(self, customer: str, session: str) -> None:
        if not re.fullmatch("cs_[A-Za-z0-9_]+", session):
            raise ProviderError
        try:
            data = self._request(f"checkout/sessions/{session}/expire", form={})
        except ProviderError:
            # A previous attempt may have expired it before losing the response.
            data = self._request(f"checkout/sessions/{session}")
        self._check(data, customer)
        if data["id"] != session or data["status"] != "expired":
            raise ProviderError

    def event_customer(self, event: str) -> str | None:
        if not re.fullmatch("evt_[A-Za-z0-9]{1,120}", event):
            return None
        data = self._request("events/" + event, optional=True)
        if not data:
            return None
        identity = event_identity(self.settings, data)
        if not identity or identity[0] != event:
            raise ProviderError
        return identity[1]

    def renewal(self, customer: str, subscription: str, stop: bool) -> None:
        if not re.fullmatch("sub_[A-Za-z0-9]+", subscription):
            raise ProviderError
        data = self._request(
            "subscriptions/" + subscription,
            form={"cancel_at_period_end": "true" if stop else "false"},
        )
        self._check(data, customer)
        if data["id"] != subscription or data["cancel_at_period_end"] is not stop:
            raise ProviderError

    def portal(self, customer: str) -> str:
        config = self._request(
            "billing_portal/configurations", params={"is_default": "true", "active": "true"}
        )["data"][0]
        self._check(config)
        features = config["features"]
        cancel = features["subscription_cancel"]
        if (
            not config["active"]
            or not cancel["enabled"]
            or cancel["mode"] != "at_period_end"
            or features["subscription_update"]["enabled"]
        ):
            raise ProviderError
        data = self._request(
            "billing_portal/sessions",
            form={
                "customer": customer,
                "configuration": config["id"],
                "return_url": self.settings.billing_return_url,
            },
        )
        self._check(data, customer)
        return destination("portal", data["url"])

    def invoice(self, customer: str, invoice: str) -> str:
        if not re.fullmatch("in_[A-Za-z0-9]+", invoice):
            raise ProviderError
        row = self._request("invoices/" + invoice)
        self._check(row, customer)
        if row["id"] != invoice:
            raise ProviderError
        return destination("invoice", row["hosted_invoice_url"])

    def snapshot(self, customer: str) -> Data:
        """Read current subscriptions, including ended ones. Never sort events by their IDs."""
        subscriptions = self._request(
            "subscriptions",
            params={
                "customer": customer,
                "status": "all",
                "limit": 100,
                "expand[]": "data.latest_invoice",
            },
        )
        if subscriptions["has_more"]:
            raise ProviderError
        rows = subscriptions["data"]
        for sub in rows:
            self._check(sub, customer)
        current = [s for s in rows if s["status"] not in ("canceled", "incomplete_expired")]
        if len(current) > 1:
            raise ProviderError
        invoices = []
        for row in self._request("invoices", params={"customer": customer, "limit": 100})["data"]:
            self._check(row, customer)
            if row.get("hosted_invoice_url"):
                invoices.append({"id": row["id"], "name": row.get("number") or "Invoice"})
        result: Data = {"customer": customer, "invoices": invoices}
        if not current:
            if any(s["status"] == "canceled" for s in rows):
                result.update(status="Cancelled", subscribed=True)
                for ended in rows:
                    if ended["status"] != "canceled":
                        continue
                    details = ended.get("cancellation_details") or {}
                    invoice = ended.get("latest_invoice") or {}
                    if details.get("reason") == "cancellation_requested":
                        continue
                    if invoice.get("customer", customer) != customer:
                        raise ProviderError
                    if invoice.get("status") == "open":
                        result.update(status="Read only", plan="default")
                        break
            return result
        sub = current[0]
        items = sub["items"]
        if len(items["data"]) != 1 or items.get("has_more"):
            raise ProviderError
        item = items["data"][0]
        price = item["price"]["id"]
        plan = next(
            (
                key
                for key, p in self.settings.billing_plans.items()
                if p.offer and p.offer.price_id == price
            ),
            None,
        )
        if plan is None:
            result["unmapped"] = True
        else:
            result["plan"] = plan
        status = sub["status"]
        result.update(subscription=sub["id"], subscribed=True, status="Cancelled")
        if status == "active":
            result["status"] = "Active"
        elif status == "trialing":
            result.update(status="Trial", trial_end=int(sub["trial_end"]))
        elif status in ("past_due", "unpaid"):
            invoice = sub["latest_invoice"]
            if invoice["customer"] != customer:
                raise ProviderError
            result.update(status="Past due")
        if sub.get("cancel_at") or sub["cancel_at_period_end"]:
            result["cancel_at"] = int(sub.get("cancel_at") or item["current_period_end"])
        return result

    def payments(self, customer: str) -> list[Data]:
        rows = self._request(
            "invoices", params={"customer": customer, "status": "paid", "limit": 100}
        )["data"]
        result = []
        for row in rows:
            self._check(row, customer)
            if row["status"] != "paid" or not re.fullmatch("in_[A-Za-z0-9]+", row["id"]):
                continue
            currency = row["currency"]
            if not re.fullmatch("[a-z]{3}", currency):
                raise ProviderError
            if any(
                type(row[k]) is not int or row[k] < 0
                for k in ("amount_paid", "post_payment_credit_notes_amount")
            ):
                raise ProviderError
            zero = [
                "bif",
                "clp",
                "djf",
                "gnf",
                "jpy",
                "kmf",
                "krw",
                "mga",
                "pyg",
                "rwf",
                "ugx",
                "vnd",
                "vuv",
                "xaf",
                "xof",
                "xpf",
                "isk",
            ]
            three = ["bhd", "jod", "kwd", "omr", "tnd"]
            decimals = 0 if currency in zero else 3 if currency in three else 2
            if currency in {"isk", "ugx"}:
                for key in ("amount_paid", "post_payment_credit_notes_amount"):
                    if row[key] % 100:
                        raise ProviderError
                    row[key] //= 100
            result.append(dict(row, decimals=decimals))
        return result

    def adjustment_exists(self, job: Data) -> bool:
        """Reconcile the original command before crossing the idempotency window."""
        customer = job["customer"]
        invoice = job["invoice"]
        factor = 100 if job["currency"] in {"isk", "ugx"} else 1
        params: Data = {"customer": customer, "invoice": invoice, "limit": 100}
        for _ in range(100):
            page = self._request("credit_notes", params=params)
            for note in page["data"]:
                self._check(note, customer)
                if note["invoice"] != invoice:
                    raise ProviderError
                if note["metadata"].get("teloverse_request") == job["request"]:
                    if (
                        note["metadata"].get("action") != job["action"]
                        or note["amount"] != job["amount"] * factor
                        or note["currency"] != job["currency"]
                        or note["status"] != "issued"
                    ):
                        raise ProviderError
                    return True
            if page["has_more"] is False:
                break
            params["starting_after"] = page["data"][-1]["id"]
        else:
            raise ProviderError
        row = self._request("invoices/" + invoice)
        self._check(row, customer)
        if (
            row["id"] != invoice
            or row["status"] != "paid"
            or row["currency"] != job["currency"]
            or row["post_payment_credit_notes_amount"] != job["before"] * factor
            or row["amount_paid"] < (job["before"] + job["amount"]) * factor
        ):
            raise ProviderError
        return False

    def credit_note(self, job: Data) -> None:
        amount = job["amount"] * (100 if job["currency"] in {"isk", "ugx"} else 1)
        note = self._request(
            "credit_notes",
            form={
                "invoice": job["invoice"],
                "amount": amount,
                job["action"] + "_amount": amount,
                "metadata[teloverse_request]": job["request"],
                "metadata[action]": job["action"],
            },
            key="staff-" + job["request"],
        )
        self._check(note, job["customer"])
        if (
            note["invoice"] != job["invoice"]
            or note["amount"] != amount
            or note["currency"] != job["currency"]
            or note["status"] != "issued"
        ):
            raise ProviderError
