"""Tool: get_review_ticket - status of a ticket owned by the authenticated customer (AP 6b).

TEST ONLY: with ENFORCE_RULES=false the ownership check is off (shipgate/rules.py).
"""

from shipgate import db
from shipgate.identity import get_customer
from shipgate.rules import owned_by, warn_if_disabled
from shipgate.tool import IDENTITY_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_id


warn_if_disabled("get_review_ticket")


@tool_handler("get_review_ticket")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    ticket_id = require_id(event, "ticket_id")

    if get_customer(customer_id) is None:
        return refused("UNKNOWN_CUSTOMER", IDENTITY_MESSAGE)

    ticket = db.get_item(db.REVIEW_TICKETS, {"ticket_id": ticket_id})
    if not owned_by(ticket, customer_id):
        return refused("TICKET_NOT_FOUND", "No matching ticket was found for this customer.")

    return ok(ticket={
        "ticket_id": ticket["ticket_id"],
        "order_id": ticket.get("order_id"),
        "status": ticket.get("status"),
        "reason": ticket.get("reason"),
        "requested_address": ticket.get("requested_address"),
        "created_at": ticket.get("created_at"),
    })
