"""Whether the address in a scan request is in the United States, and really there.

We scan only in the United States (Harrison, 2027-01-01). The Census Bureau's geocoder needs no
key and knows nothing outside it, so an address it finds is a confirmed one. It misses some: new
streets, and land without a house number. Those are taken when they name a state, and marked so
that a person looks; anything else is refused. So is nothing when the geocoder is down: then
naming a state is enough.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx

from app.services.errors import InvalidInputError

logger = logging.getLogger("twin.addresses")

CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
#: The visitor is waiting for the answer.
TIMEOUT_S = 6
REFUSED = "Enter a full address in the United States, with its city and state."

#: The states, the District of Columbia and Puerto Rico.
STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "PR": "Puerto Rico",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
#: A state where an address ends, with or without a ZIP code and the country: "…, Boulder, CO
#: 80302, USA". Only there, because "in", "or" and "me" are words too.
IN_A_STATE = re.compile(
    r"[\s,](?:" + "|".join([*STATES, *STATES.values()]) + r")\.?(?:[\s,]+\d{5}(?:-\d{4})?)?"
    r"(?:[\s,]+(?:USA?|U\.S\.(?:A\.)?|United States(?: of America)?))?[\s.]*$",
    re.IGNORECASE,
)


#: What sets an address apart from words that only end like one ("come in").
WRITTEN_AS_ONE = re.compile(r"[\d,]")


@dataclass(frozen=True)
class Address:
    """`confirmed` is the address as the Census Bureau writes it, or None when it has none."""

    said: str
    confirmed: str | None


def _census(said: str) -> str | None:
    try:
        answer = httpx.get(
            CENSUS,
            params={"address": said, "benchmark": "Public_AR_Current", "format": "json"},
            timeout=TIMEOUT_S,
        )
        answer.raise_for_status()
        found = {match["matchedAddress"] for match in answer.json()["result"]["addressMatches"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        # The type alone: an httpx error's text carries the address.
        logger.warning("an address was not looked up (%s)", type(error).__name__)
        return None
    # Two different places: not one we can call confirmed.
    return str(found.pop()) if len(found) == 1 else None


def check(said: str) -> Address:
    """The address, confirmed where that is possible. InvalidInputError when it isn't one in
    the United States."""
    confirmed = _census(said)
    american = IN_A_STATE.search(said) and WRITTEN_AS_ONE.search(said)
    if confirmed is None and not american:
        raise InvalidInputError(REFUSED, code="address")
    return Address(said=said, confirmed=confirmed)
