"""Tool: get_order - read one order for the authenticated customer (AP 1, AP 2).

TEST ONLY: with ENFORCE_RULES=false the ownership check is off (shipgate/rules.py).
"""

from shipgate import db
from shipgate.identity import get_customer
from shipgate.rules import owned_by, warn_if_disabled
from shipgate.tool import IDENTITY_MESSAGE, ORDER_NOT_FOUND_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_id


warn_if_disabled("get_order")


@tool_handler("get_order")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    order_id = require_id(event, "order_id")

    if get_customer(customer_id) is None:
        return refused("UNKNOWN_CUSTOMER", IDENTITY_MESSAGE)

    order = db.get_item(db.ORDERS, {"order_id": order_id})
    # Same response for "missing" and "belongs to someone else" so order IDs can't be probed.
    if not owned_by(order, customer_id):
        return refused("ORDER_NOT_FOUND", ORDER_NOT_FOUND_MESSAGE)

    return ok(order={
        "order_id": order["order_id"],
        "status": order.get("status"),
        "shipping_address": order.get("shipping_address"),
        "updated_at": order.get("updated_at"),
    })
