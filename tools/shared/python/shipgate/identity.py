"""Customer verification: customer_id plus the email or phone number on file.

This is a knowledge check, not authentication. The harness caller is not
authenticated per customer, so treat it as a demo-level control.
"""

import hmac
import re

from shipgate import db

_PHONE_STRIP = re.compile(r"[\s\-().]")


def _normalize(contact: str) -> str:
    contact = contact.strip()
    if "@" in contact:
        return contact.lower()
    return _PHONE_STRIP.sub("", contact)


def verify_customer(customer_id: str, contact: str):
    """Return the PROFILE item if the contact matches, otherwise None."""
    profile = db.get_item(
        db.CUSTOMERS, {"customer_id": customer_id, "sk": "PROFILE"}, consistent=True
    )
    if profile is None:
        return None
    given = _normalize(contact)
    if not given:
        return None
    on_file = profile.get("email", "") if "@" in given else profile.get("phone", "")
    expected = _normalize(str(on_file))
    if expected and hmac.compare_digest(given.encode(), expected.encode()):
        return profile
    return None
