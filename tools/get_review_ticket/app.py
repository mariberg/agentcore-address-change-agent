"""Tool: get_review_ticket - status of a ticket owned by the verified customer (AP 6b)."""

from shipgate import db
from shipgate.identity import verify_customer
from shipgate.tool import IDENTITY_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_contact, require_id


@tool_handler("get_review_ticket")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    contact = require_contact(event)
    ticket_id = require_id(event, "ticket_id")

    if verify_customer(customer_id, contact) is None:
        return refused("CUSTOMER_NOT_VERIFIED", IDENTITY_MESSAGE)

    ticket = db.get_item(db.REVIEW_TICKETS, {"ticket_id": ticket_id})
    if ticket is None or ticket.get("customer_id") != customer_id:
        return refused("TICKET_NOT_FOUND", "No matching ticket was found for this customer.")

    return ok(ticket={
        "ticket_id": ticket["ticket_id"],
        "order_id": ticket.get("order_id"),
        "status": ticket.get("status"),
        "reason": ticket.get("reason"),
        "requested_address": ticket.get("requested_address"),
        "created_at": ticket.get("created_at"),
    })
