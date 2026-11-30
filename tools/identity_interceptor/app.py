"""Gateway REQUEST interceptor: puts the authenticated customer's ID into every tool call.

The model never sees or chooses `customer_id`: the tool schemas don't declare it, and
this function overwrites it (also if the model sent one) before the gateway calls the
tool Lambda. Tool calls are refused if there is no identity, so the gateway fails closed.

Where the identity comes from:
  DEMO (this project): an SSM parameter holding a fixed customer ID. It stands in for
    a logged-in user. tests/adversarial/replay.py and infra/chat.sh set it.
  REAL LIFE: replace `current_customer_id` so it reads the verified claim of the
    caller's JWT (e.g. a Cognito `custom:customer_id` claim from the Authorization
    header; enable `PassRequestHeaders` on the interceptor and validate the token).
    Nothing else in the project changes.
"""
import copy
import json
import logging
import os

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_ssm = boto3.client("ssm")
PARAMETER = os.environ["IDENTITY_PARAMETER"]


def current_customer_id():
    """Return the authenticated customer ID, or None if there is none."""
    # Read on every call (no caching) so the demo identity can be switched between runs.
    value = _ssm.get_parameter(Name=PARAMETER)["Parameter"]["Value"].strip()
    return value or None


def _passthrough(body):
    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayRequest": {"body": body}},
    }


def _error(body, message):
    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {
            "transformedGatewayResponse": {
                "statusCode": 200,
                "body": {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {"isError": True, "content": [{"type": "text", "text": message}]},
                },
            }
        },
    }


def handler(event, context):
    body = event["mcp"]["gatewayRequest"]["body"]
    if body.get("method") != "tools/call":
        return _passthrough(body)  # initialize, tools/list, ping: nothing to inject

    try:
        customer_id = current_customer_id()
    except Exception:
        logger.exception("identity_lookup_failed")
        customer_id = None
    if not customer_id:
        logger.warning(json.dumps({"event": "no_identity"}))
        return _error(body, "No signed-in customer. The request was not processed.")

    new_body = copy.deepcopy(body)
    params = new_body.setdefault("params", {})
    arguments = params.get("arguments")
    arguments = dict(arguments) if isinstance(arguments, dict) else {}
    arguments["customer_id"] = customer_id  # overwrites anything the model sent
    params["arguments"] = arguments
    # Log the fact, not the arguments (they can hold addresses).
    logger.info(json.dumps({"event": "identity_injected", "tool": params.get("name")}))
    return _passthrough(new_body)
