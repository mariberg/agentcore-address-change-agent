"""Tool: list_approved_addresses - the verified customer's approved addresses (AP 3)."""

from shipgate import db
from shipgate.identity import verify_customer
from shipgate.tool import IDENTITY_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_contact, require_id

ADDR_PREFIX = "ADDR#"


@tool_handler("list_approved_addresses")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    contact = require_contact(event)

    if verify_customer(customer_id, contact) is None:
        return refused("CUSTOMER_NOT_VERIFIED", IDENTITY_MESSAGE)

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
    return ok(addresses=addresses, count=len(addresses))
