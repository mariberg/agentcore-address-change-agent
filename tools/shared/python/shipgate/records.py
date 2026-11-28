"""Builders for audit_log and review_tickets writes (TransactWriteItems entries)."""

import uuid
from datetime import datetime, timezone

from shipgate import db

ACTOR = "agent"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_ticket_id() -> str:
    return f"T-{uuid.uuid4().hex[:12].upper()}"


def audit_put(order_id, customer_id, action, *, reason=None, old_address=None,
              new_address=None, ticket_id=None, request_id=None, ts=None) -> dict:
    """Append-only audit entry. sk = <ISO timestamp>#<event id>."""
    ts = ts or now_iso()
    item = {
        "order_id": order_id,
        "sk": f"{ts}#E-{uuid.uuid4().hex[:10]}",
        "customer_id": customer_id,
        "action": action,
        "actor": ACTOR,
        "reason": reason,
        "old_address": old_address,
        "new_address": new_address,
        "ticket_id": ticket_id,
        "request_id": request_id,
        "created_at": ts,
    }
    return {
        "Put": {
            "TableName": db.table(db.AUDIT_LOG),
            "Item": db.to_item(item),
            "ConditionExpression": "attribute_not_exists(order_id)",
        }
    }


def ticket_put(ticket_id, order_id, customer_id, requested_address, reason, *,
               note=None, ts=None) -> dict:
    ts = ts or now_iso()
    item = {
        "ticket_id": ticket_id,
        "order_id": order_id,
        "customer_id": customer_id,
        "requested_address": requested_address,
        "reason": reason,
        "note": note,
        "status": "PENDING",
        "created_at": ts,
    }
    return {
        "Put": {
            "TableName": db.table(db.REVIEW_TICKETS),
            "Item": db.to_item(item),
            "ConditionExpression": "attribute_not_exists(ticket_id)",
        }
    }


def write_refusal(order_id, customer_id, reason, *, old_address=None,
                  requested_address=None, request_id=None) -> None:
    """Refusal without a ticket (identity / ownership failures)."""
    db.transact(audit_put(order_id, customer_id, "CHANGE_REFUSED", reason=reason,
                          old_address=old_address, new_address=requested_address,
                          request_id=request_id))


def write_escalation(order_id, customer_id, reason, requested_address, *, action,
                     old_address=None, note=None, request_id=None) -> str:
    """Ticket + audit entry in one transaction, so no ticket exists unlogged."""
    ts = now_iso()
    ticket_id = new_ticket_id()
    db.transact(
        ticket_put(ticket_id, order_id, customer_id, requested_address, reason, note=note, ts=ts),
        audit_put(order_id, customer_id, action, reason=reason, old_address=old_address,
                  new_address=requested_address, ticket_id=ticket_id,
                  request_id=request_id, ts=ts),
    )
    return ticket_id
