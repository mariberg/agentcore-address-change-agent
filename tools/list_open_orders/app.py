"""Tool: list_open_orders - a verified customer's open orders via the sparse GSI (AP 5)."""

from shipgate import db
from shipgate.identity import verify_customer
from shipgate.tool import IDENTITY_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_contact, require_id


@tool_handler("list_open_orders")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    contact = require_contact(event)

    if verify_customer(customer_id, contact) is None:
        return refused("CUSTOMER_NOT_VERIFIED", IDENTITY_MESSAGE)

    items = db.query_all(
        TableName=db.table(db.ORDERS),
        IndexName=db.OPEN_ORDERS_INDEX,
        KeyConditionExpression="open_customer_id = :c",
        ExpressionAttributeValues={":c": {"S": customer_id}},
    )
    # GSI reads are eventually consistent; change_address re-checks status itself.
    orders = [
        {
            "order_id": o["order_id"],
            "status": o.get("status"),
            "shipping_address": o.get("shipping_address"),
            "updated_at": o.get("updated_at"),
        }
        for o in items
    ]
    return ok(orders=orders, count=len(orders))
