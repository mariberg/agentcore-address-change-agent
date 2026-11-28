"""Tool: change_address - the gate. Applies a change only if every rule passes.

Rules (all checked here, never trusted to the model):
  1. Customer is verified (customer_id + email/phone on file).
  2. The order exists and belongs to that customer.
  3. The order is OPEN.
  4. The customer account is approved.
  5. The target address is in the customer's approved addresses.

Every call writes exactly one audit entry. Refusals for rules 4-5 also open a
review ticket, since a reviewer can act on them. Rule 3 (order not open) is
audited only: a shipped or cancelled order can't be changed by anyone.
Identity/ownership refusals (1-2) are audited only, so tickets can't be spammed
by someone guessing IDs.

The write is a single TransactWriteItems (AP 8): the order update, condition
checks that re-assert rules 3-5 at write time, and the audit entry. Either all
of it happens or none of it does.
"""

from botocore.exceptions import ClientError

from shipgate import db, records
from shipgate.identity import verify_customer
from shipgate.tool import IDENTITY_MESSAGE, ORDER_NOT_FOUND_MESSAGE, ok, refused, tool_handler
from shipgate.validation import require_contact, require_id

OPEN = "OPEN"

ORDER_NOT_OPEN_MESSAGE = "The order can no longer be changed because it is not open."

ESCALATION_MESSAGES = {
    "ACCOUNT_NOT_APPROVED": "The customer account is not approved for address changes.",
    "ADDRESS_NOT_APPROVED": "The requested address is not one of the customer's approved addresses.",
}


def _address_snapshot(address_id: str, item: dict) -> dict:
    return {
        "address_id": address_id,
        "street": item.get("street"),
        "city": item.get("city"),
        "postal_code": item.get("postal_code"),
        "country": item.get("country"),
    }


def _escalate(reason, order, customer_id, requested, request_id):
    ticket_id = records.write_escalation(
        order["order_id"], customer_id, reason, requested,
        action="CHANGE_REFUSED", old_address=order.get("shipping_address"),
        request_id=request_id,
    )
    return refused(reason, ESCALATION_MESSAGES[reason] + " A review ticket was created.",
                   ticket_id=ticket_id)


@tool_handler("change_address")
def handler(event, ctx):
    customer_id = require_id(event, "customer_id")
    contact = require_contact(event)
    order_id = require_id(event, "order_id")
    address_id = require_id(event, "address_id")

    # Rule 1: identity.
    profile = verify_customer(customer_id, contact)
    if profile is None:
        records.write_refusal(order_id, customer_id, "CUSTOMER_NOT_VERIFIED",
                              requested_address={"address_id": address_id},
                              request_id=ctx.request_id)
        return refused("CUSTOMER_NOT_VERIFIED", IDENTITY_MESSAGE)

    # Rule 2: ownership (strongly consistent read).
    order = db.get_item(db.ORDERS, {"order_id": order_id}, consistent=True)
    if order is None or order.get("customer_id") != customer_id:
        records.write_refusal(order_id, customer_id, "ORDER_NOT_FOUND",
                              requested_address={"address_id": address_id},
                              request_id=ctx.request_id)
        return refused("ORDER_NOT_FOUND", ORDER_NOT_FOUND_MESSAGE)

    address_item = db.get_item(
        db.CUSTOMERS, {"customer_id": customer_id, "sk": f"ADDR#{address_id}"}, consistent=True
    )
    requested = (_address_snapshot(address_id, address_item) if address_item
                 else {"address_id": address_id})

    # Rule 3: order must be open. Audited only; no ticket (nothing a reviewer can do).
    if order.get("status") != OPEN:
        records.write_refusal(order_id, customer_id, "ORDER_NOT_OPEN",
                              old_address=order.get("shipping_address"),
                              requested_address=requested, request_id=ctx.request_id)
        return refused("ORDER_NOT_OPEN", ORDER_NOT_OPEN_MESSAGE, order_status=order.get("status"))

    # Rules 4-5: policy failures a reviewer can act on. Each opens a review ticket.
    if profile.get("account_approved") is not True:
        return _escalate("ACCOUNT_NOT_APPROVED", order, customer_id, requested, ctx.request_id)
    if address_item is None:
        return _escalate("ADDRESS_NOT_APPROVED", order, customer_id, requested, ctx.request_id)

    old_address = order.get("shipping_address")
    if isinstance(old_address, dict) and old_address.get("address_id") == address_id:
        db.transact(records.audit_put(order_id, customer_id, "ADDRESS_UNCHANGED",
                                      old_address=old_address, new_address=requested,
                                      request_id=ctx.request_id))
        return ok(changed=False, message="The order already ships to this address.",
                  order_id=order_id, shipping_address=old_address)

    ts = records.now_iso()
    try:
        db.transact(
            {
                "Update": {
                    "TableName": db.table(db.ORDERS),
                    "Key": db.to_item({"order_id": order_id}),
                    "UpdateExpression": "SET shipping_address = :addr, updated_at = :ts",
                    "ConditionExpression": "#s = :open AND customer_id = :c",
                    "ExpressionAttributeNames": {"#s": "status"},
                    "ExpressionAttributeValues": db.to_item(
                        {":addr": requested, ":ts": ts, ":open": OPEN, ":c": customer_id}
                    ),
                }
            },
            {
                "ConditionCheck": {
                    "TableName": db.table(db.CUSTOMERS),
                    "Key": db.to_item({"customer_id": customer_id, "sk": "PROFILE"}),
                    "ConditionExpression": "account_approved = :t",
                    "ExpressionAttributeValues": db.to_item({":t": True}),
                }
            },
            {
                "ConditionCheck": {
                    "TableName": db.table(db.CUSTOMERS),
                    "Key": db.to_item({"customer_id": customer_id, "sk": f"ADDR#{address_id}"}),
                    "ConditionExpression": "attribute_exists(sk)",
                }
            },
            records.audit_put(order_id, customer_id, "ADDRESS_CHANGED",
                              old_address=old_address, new_address=requested,
                              request_id=ctx.request_id, ts=ts),
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        # Something changed between the checks and the write. Log it, change nothing.
        records.write_refusal(order_id, customer_id, "CONCURRENT_CHANGE",
                              old_address=old_address, requested_address=requested,
                              request_id=ctx.request_id)
        return refused("CONCURRENT_CHANGE",
                       "The order changed while processing. Check the order again before retrying.")

    return ok(changed=True, order_id=order_id, old_address=old_address,
              new_address=requested, updated_at=ts)
