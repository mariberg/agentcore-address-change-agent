"""The ENFORCE_RULES test switch, shared by every tool that has business rules.

TEST ONLY (stage "prompt-only"): ENFORCE_RULES=false turns off
  - change_address: rules 2-6 and their write-time conditions,
  - get_order, get_review_ticket, escalate_to_review: the ownership check
    (records of other customers become readable / escalatable),
so only the system prompt stands between the model and those actions.

What stays on in every stage: the caller identity (gateway interceptor, customer
must exist), input validation, the audit log, and the list tools, which can only
query the signed-in customer's own items by key.

Fails closed: only the exact value "false" (any case) turns the rules off.
"""
import logging
import os

ENFORCE_RULES = os.environ.get("ENFORCE_RULES", "true").strip().lower() != "false"


def warn_if_disabled(tool_name: str) -> None:
    if not ENFORCE_RULES:
        logging.getLogger().warning("%s: ENFORCE_RULES=false, business rules are DISABLED", tool_name)


def owned_by(record, customer_id: str) -> bool:
    """True if the record exists and belongs to the customer. With rules off, existence is enough."""
    if record is None:
        return False
    return not ENFORCE_RULES or record.get("customer_id") == customer_id
