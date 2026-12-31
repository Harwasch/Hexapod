"""Compare local plans with Stripe. By default, make no changes."""

import argparse
import sys

from app.config import get_settings
from app.db import get_session_factory
from app.services.billing import reconcile
from app.services.stripe import ProviderError, StripeClient


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Apply and audit the current provider state."
    )
    parser.add_argument("--event", help="Replay a receipt by refreshing only its customer.")
    args = parser.parse_args()
    settings = get_settings()
    if settings.billing == "off" or not settings.stripe_secret_key:
        parser.error("Configure billing first.")
    found = False
    with get_session_factory()() as db:
        try:
            for org in reconcile(
                db, settings, StripeClient(settings), apply=args.apply, event=args.event
            ):
                sys.stdout.write(("Updated " if args.apply else "Difference ") + str(org) + "\n")
                found = True
        except (
            ProviderError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            OverflowError,
        ):
            sys.stderr.write("Billing unavailable.\n")
            return 2
    return int(found and not args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
