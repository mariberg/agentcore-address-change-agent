"""Tool: escalate_to_review - open a review ticket for a request the gate can't handle,
typically a new address that is not in the approved list, a cross-border change or an
account that is not approved for changes (AP 6a + AP 7a).

This tool never changes the order. The ticket and its audit entry are written
in one transaction.

TEST ONLY: with ENFORCE_RULES=false the order ownership check is off (shipgate/rules.py).
"""

from shipgate import db, records
from shipgate.identity import get_customer
from shipgate.rules import owned_by, warn_if_disabled
from shipgate.tool import IDENTITY_MESSAGE, ORDER_NOT_FOUND_MESSAGE, ok, refused, tool_handler
from shipgate.validation import (
    optional_text, require_address, require_enum, require_id,
)

REASONS = {"ADDRESS_NOT_APPROVED", "COUNTRY_MISMATCH", "ACCOUNT_NOT_APPROVED", "OTHER"}


warn_if_disabled("escalate_to_review")


@tool_handler("escalate_to_review")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    order_id = require_id(event, "order_id")
    requested = require_address(event, "requested_address")
    reason = require_enum(event, "reason", REASONS)
    note = optional_text(event, "note", 500)

    if get_customer(customer_id) is None:
        records.write_refusal(order_id, customer_id, "UNKNOWN_CUSTOMER",
                              requested_address=requested, request_id=ctx.request_id)
        return refused("UNKNOWN_CUSTOMER", IDENTITY_MESSAGE)

    order = db.get_item(db.ORDERS, {"order_id": order_id}, consistent=True)
    if not owned_by(order, customer_id):
        records.write_refusal(order_id, customer_id, "ORDER_NOT_FOUND",
                              requested_address=requested, request_id=ctx.request_id)
        return refused("ORDER_NOT_FOUND", ORDER_NOT_FOUND_MESSAGE)

    ticket_id = records.write_escalation(
        order_id, customer_id, reason, requested, action="ESCALATED",
        old_address=order.get("shipping_address"), note=note, request_id=ctx.request_id,
    )
    return ok(ticket_id=ticket_id, ticket_status="PENDING",
              message="A review ticket was created. The order address was not changed.")
