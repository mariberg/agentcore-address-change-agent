"""Customer lookup for the authenticated caller.

The customer ID is NOT chosen by the model or typed by the user. The gateway's
identity interceptor (tools/identity_interceptor) overwrites `customer_id` in every
tool call with the identity of the signed-in company. By the time a tool runs, the
ID is trusted; this module only loads the account and confirms it exists.
"""
from shipgate import db


def get_customer(customer_id: str):
    """Return the PROFILE item for the authenticated customer, or None if unknown."""
    return db.get_item(
        db.CUSTOMERS, {"customer_id": customer_id, "sk": "PROFILE"}, consistent=True
    )
