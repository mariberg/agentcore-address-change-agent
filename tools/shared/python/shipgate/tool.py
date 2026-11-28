"""Handler wrapper: consistent responses, error handling and PII-free logging."""

import functools
import json
import logging

from shipgate import db
from shipgate.validation import ValidationError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

IDENTITY_MESSAGE = "The customer could not be verified with the details provided."
ORDER_NOT_FOUND_MESSAGE = "No matching order was found for this customer."


class ToolContext:
    def __init__(self, lambda_context):
        custom = {}
        client_context = getattr(lambda_context, "client_context", None)
        if client_context is not None and getattr(client_context, "custom", None):
            custom = client_context.custom
        self.request_id = custom.get("bedrockAgentCoreAwsRequestId") or getattr(
            lambda_context, "aws_request_id", None
        )


def ok(**data) -> dict:
    return {"status": "OK", **db.json_safe(data)}


def refused(reason: str, message: str, **data) -> dict:
    return {"status": "REFUSED", "reason": reason, "message": message, **db.json_safe(data)}


def tool_handler(tool_name: str):
    """Wrap a tool so it always returns JSON the gateway can pass to the model."""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(event, context):
            ctx = ToolContext(context)
            try:
                result = fn(event or {}, ctx)
            except ValidationError as exc:
                result = {"status": "INVALID_INPUT", "message": str(exc)}
            except Exception:  # never leak internals to the model
                logger.exception("tool_failed tool=%s request_id=%s", tool_name, ctx.request_id)
                result = {
                    "status": "ERROR",
                    "message": "Internal error. Do not retry more than once; escalate if it persists.",
                }
            # Log outcome only; never log contact details or addresses.
            logger.info(json.dumps({
                "tool": tool_name,
                "request_id": ctx.request_id,
                "status": result.get("status"),
                "reason": result.get("reason"),
            }))
            return result

        return wrapper

    return decorator
