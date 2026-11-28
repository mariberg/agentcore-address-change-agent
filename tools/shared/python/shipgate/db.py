"""Thin DynamoDB helpers using the low-level client (needed for TransactWriteItems)."""

import os
from decimal import Decimal

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()
_client = None

# Environment variable names holding the table names (set by CloudFormation).
CUSTOMERS = "CUSTOMERS_TABLE"
ORDERS = "ORDERS_TABLE"
REVIEW_TICKETS = "REVIEW_TICKETS_TABLE"
AUDIT_LOG = "AUDIT_LOG_TABLE"

OPEN_ORDERS_INDEX = "open-orders-by-customer"


def client():
    global _client
    if _client is None:
        _client = boto3.client("dynamodb")
    return _client


def table(env_key: str) -> str:
    return os.environ[env_key]


def to_item(data: dict) -> dict:
    """Python dict -> DynamoDB attribute map. None values are dropped."""
    return {k: _serializer.serialize(v) for k, v in data.items() if v is not None}


def from_item(item: dict) -> dict:
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


def get_item(env_key: str, key: dict, consistent: bool = False):
    resp = client().get_item(
        TableName=table(env_key), Key=to_item(key), ConsistentRead=consistent
    )
    item = resp.get("Item")
    return from_item(item) if item else None


def query_all(**kwargs) -> list:
    """Run a Query and follow LastEvaluatedKey until done."""
    items, start_key = [], None
    while True:
        if start_key:
            kwargs["ExclusiveStartKey"] = start_key
        resp = client().query(**kwargs)
        items.extend(from_item(i) for i in resp.get("Items", []))
        start_key = resp.get("LastEvaluatedKey")
        if not start_key:
            return items


def transact(*items: dict) -> None:
    client().transact_write_items(TransactItems=list(items))


def json_safe(value):
    """Convert DynamoDB types (Decimal, set) into JSON-serializable values."""
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, set):
        return sorted(json_safe(v) for v in value)
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value
