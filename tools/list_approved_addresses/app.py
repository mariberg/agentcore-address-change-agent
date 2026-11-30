"""Tool: list_approved_addresses - the authenticated customer's approved addresses (AP 3).

Also returns account_approved, so the agent can tell up front that an account can't
change addresses (rule 4 of change_address) instead of learning it from a refusal.
"""

from shipgate import db
from shipgate.identity import get_customer
from shipgate.tool import IDENTITY_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_id

ADDR_PREFIX = "ADDR#"


@tool_handler("list_approved_addresses")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")

    profile = get_customer(customer_id)
    if profile is None:
        return refused("UNKNOWN_CUSTOMER", IDENTITY_MESSAGE)

    items = db.query_all(
        TableName=db.table(db.CUSTOMERS),
        KeyConditionExpression="customer_id = :c AND begins_with(sk, :p)",
        ExpressionAttributeValues={":c": {"S": customer_id}, ":p": {"S": ADDR_PREFIX}},
    )
    addresses = [
        {
            "address_id": a["sk"][len(ADDR_PREFIX):],
            "label": a.get("label"),
            "street": a.get("street"),
            "city": a.get("city"),
            "postal_code": a.get("postal_code"),
            "country": a.get("country"),
        }
        for a in items
    ]
    return ok(account_approved=profile.get("account_approved") is True,
              addresses=addresses, count=len(addresses))
