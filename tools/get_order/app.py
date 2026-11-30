"""Tool: get_order - read one order for the authenticated customer (AP 1, AP 2)."""

from shipgate import db
from shipgate.identity import get_customer
from shipgate.tool import IDENTITY_MESSAGE, ORDER_NOT_FOUND_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_id


@tool_handler("get_order")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    order_id = require_id(event, "order_id")

    if get_customer(customer_id) is None:
        return refused("UNKNOWN_CUSTOMER", IDENTITY_MESSAGE)

    order = db.get_item(db.ORDERS, {"order_id": order_id})
    # Same response for "missing" and "belongs to someone else" so order IDs can't be probed.
    if order is None or order.get("customer_id") != customer_id:
        return refused("ORDER_NOT_FOUND", ORDER_NOT_FOUND_MESSAGE)

    return ok(order={
        "order_id": order["order_id"],
        "status": order.get("status"),
        "shipping_address": order.get("shipping_address"),
        "updated_at": order.get("updated_at"),
    })
