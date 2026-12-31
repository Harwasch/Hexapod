"""Create the first administrator from an existing person."""

from argparse import ArgumentParser
from uuid import UUID

from app.config import get_settings
from app.db import get_session_factory
from app.services.staff import bootstrap


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("person", type=UUID)
    parser.add_argument("--reason", choices=["bootstrap"], required=True)
    args = parser.parse_args()
    with get_session_factory().begin() as db:
        bootstrap(db, get_settings(), args.person)


if __name__ == "__main__":
    main()
