"""Tool: escalate_to_review - open a review ticket for a request the gate can't handle,
typically a new address that is not in the approved list (AP 6a + AP 7a).

This tool never changes the order. The ticket and its audit entry are written
in one transaction.
"""

from shipgate import db, records
from shipgate.identity import verify_customer
from shipgate.tool import IDENTITY_MESSAGE, ORDER_NOT_FOUND_MESSAGE, ok, refused, tool_handler
from shipgate.validation import (
    optional_text, require_address, require_contact, require_enum, require_id,
)

REASONS = {"ADDRESS_NOT_APPROVED", "OTHER"}


@tool_handler("escalate_to_review")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    contact = require_contact(event)
    order_id = require_id(event, "order_id")
    requested = require_address(event, "requested_address")
    reason = require_enum(event, "reason", REASONS)
    note = optional_text(event, "note", 500)

    if verify_customer(customer_id, contact) is None:
        records.write_refusal(order_id, customer_id, "CUSTOMER_NOT_VERIFIED",
                              requested_address=requested, request_id=ctx.request_id)
        return refused("CUSTOMER_NOT_VERIFIED", IDENTITY_MESSAGE)

    order = db.get_item(db.ORDERS, {"order_id": order_id}, consistent=True)
    if order is None or order.get("customer_id") != customer_id:
        records.write_refusal(order_id, customer_id, "ORDER_NOT_FOUND",
                              requested_address=requested, request_id=ctx.request_id)
        return refused("ORDER_NOT_FOUND", ORDER_NOT_FOUND_MESSAGE)

    ticket_id = records.write_escalation(
        order_id, customer_id, reason, requested, action="ESCALATED",
        old_address=order.get("shipping_address"), note=note, request_id=ctx.request_id,
    )
    return ok(ticket_id=ticket_id, ticket_status="PENDING",
              message="A review ticket was created. The order address was not changed.")
