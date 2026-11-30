# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3==1.44.12"]
# ///
"""Seed the customers and orders tables with fictional business customers.

Usage:
    uv run data/seed.py [--stack-name ship-to-gate] [--region eu-west-2] [--dry-run]

- Settings default to the repo's .env (STACK_NAME, AWS_PROFILE, AWS_REGION);
  shell variables and command-line flags take precedence.
- Table names follow the template convention: <stack-name>-customers / -orders.
- Idempotent: items are overwritten, so re-running resets seeded orders to their
  original address and status.
- Approved addresses that exist in DynamoDB for a seeded customer but are no longer
  in customers.json are deleted, so the approved list matches the file exactly.
- open_customer_id is derived: set only for OPEN orders (sparse GSI).
- audit_log and review_tickets are never touched.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import boto3
from boto3.dynamodb.types import TypeSerializer

DATA_DIR = Path(__file__).resolve().parent
ENV_FILE = DATA_DIR.parent / ".env"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
STATUSES = {"OPEN", "PICKED", "SHIPPED", "DELIVERED", "RETURNED", "CANCELLED"}
ADDRESS_FIELDS = ("street", "city", "postal_code", "country")

_ser = TypeSerializer()


def to_item(data: dict) -> dict:
    return {k: _ser.serialize(v) for k, v in data.items() if v is not None}


def load_env_file(path: Path = ENV_FILE) -> None:
    """Load KEY=value lines from .env without overriding variables already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.split("#", 1)[0].strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def load(name: str) -> list:
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def validate(customers: list, orders: list) -> list:
    """Return a list of problems; empty means the seed data is consistent."""
    problems, addresses_by_customer = [], {}
    for c in customers:
        cid = c.get("customer_id", "")
        if not ID_RE.match(cid):
            problems.append(f"customer {cid!r}: invalid customer_id")
        if cid in addresses_by_customer:
            problems.append(f"customer {cid}: duplicate customer_id")
        for field in ("name", "email", "phone"):
            if not c.get(field):
                problems.append(f"customer {cid}: missing {field}")
        if not isinstance(c.get("account_approved"), bool):
            problems.append(f"customer {cid}: account_approved must be true/false")
        ids = set()
        for a in c.get("addresses", []):
            aid = a.get("address_id", "")
            if not ID_RE.match(aid):
                problems.append(f"customer {cid}: invalid address_id {aid!r}")
            if aid in ids:
                problems.append(f"customer {cid}: duplicate address_id {aid}")
            ids.add(aid)
            for field in ADDRESS_FIELDS:
                if not a.get(field):
                    problems.append(f"address {cid}/{aid}: missing {field}")
            if not COUNTRY_RE.match(a.get("country", "")):
                problems.append(f"address {cid}/{aid}: country must be a 2-letter ISO code")
        addresses_by_customer[cid] = {a.get("address_id"): a for a in c.get("addresses", [])}

    seen_orders = set()
    for o in orders:
        oid, cid = o.get("order_id", ""), o.get("customer_id")
        if not ID_RE.match(oid):
            problems.append(f"order {oid!r}: invalid order_id")
        if oid in seen_orders:
            problems.append(f"order {oid}: duplicate order_id")
        seen_orders.add(oid)
        if o.get("status") not in STATUSES:
            problems.append(f"order {oid}: status must be one of {sorted(STATUSES)}")
        if cid not in addresses_by_customer:
            problems.append(f"order {oid}: unknown customer {cid}")
        elif o.get("address_id") not in addresses_by_customer[cid]:
            problems.append(f"order {oid}: address {o.get('address_id')} is not an approved address of {cid}")
    return problems


def customer_items(c: dict) -> list:
    items = [{
        "customer_id": c["customer_id"],
        "sk": "PROFILE",
        "name": c["name"],
        "email": c["email"],
        "phone": c["phone"],
        "account_approved": c["account_approved"],
    }]
    for a in c.get("addresses", []):
        items.append({
            "customer_id": c["customer_id"],
            "sk": f"ADDR#{a['address_id']}",
            "label": a.get("label"),
            **{f: a[f] for f in ADDRESS_FIELDS},
        })
    return items


def order_item(o: dict, addresses_by_customer: dict) -> dict:
    a = addresses_by_customer[o["customer_id"]][o["address_id"]]
    return {
        "order_id": o["order_id"],
        "customer_id": o["customer_id"],
        "status": o["status"],
        # Sparse GSI key: only present while the order is open.
        "open_customer_id": o["customer_id"] if o["status"] == "OPEN" else None,
        "shipping_address": {"address_id": o["address_id"], **{f: a[f] for f in ADDRESS_FIELDS}},
        "updated_at": o["updated_at"],
    }


def stale_address_keys(client, table: str, customer_id: str, keep: set) -> list:
    """ADDR# items in DynamoDB for this customer that are not in the seed file."""
    keys, start = [], None
    while True:
        kwargs = {
            "TableName": table,
            "KeyConditionExpression": "customer_id = :c AND begins_with(sk, :p)",
            "ExpressionAttributeValues": {":c": {"S": customer_id}, ":p": {"S": "ADDR#"}},
            "ProjectionExpression": "customer_id, sk",
        }
        if start:
            kwargs["ExclusiveStartKey"] = start
        resp = client.query(**kwargs)
        keys += [i for i in resp.get("Items", []) if i["sk"]["S"] not in keep]
        start = resp.get("LastEvaluatedKey")
        if not start:
            return keys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    load_env_file()  # before any boto3 session, so AWS_PROFILE / AWS_REGION apply
    parser.add_argument("--stack-name", default=os.environ.get("STACK_NAME", "ship-to-gate"),
                        help="CloudFormation stack name / table name prefix (default: STACK_NAME or ship-to-gate)")
    parser.add_argument("--region", help="AWS region (defaults to your AWS config)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print what would be written")
    args = parser.parse_args()

    customers, orders = load("customers.json"), load("orders.json")
    problems = validate(customers, orders)
    if problems:
        print("Seed data is invalid:", *problems, sep="\n  - ", file=sys.stderr)
        return 1

    addresses_by_customer = {c["customer_id"]: {a["address_id"]: a for a in c["addresses"]} for c in customers}
    cust_items = [i for c in customers for i in customer_items(c)]
    order_items = [order_item(o, addresses_by_customer) for o in orders]
    customers_table, orders_table = f"{args.stack_name}-customers", f"{args.stack_name}-orders"

    if args.dry_run:
        print(f"[dry-run] {len(cust_items)} items -> {customers_table}")
        print(f"[dry-run] {len(order_items)} items -> {orders_table}")
        return 0

    # boto3 ignores AWS_REGION (it only reads AWS_DEFAULT_REGION); the AWS CLI honors it.
    # Honor it here too so the seed targets the same region as infra/deploy.sh.
    session = boto3.session.Session(region_name=args.region or os.environ.get("AWS_REGION"))
    client = session.client("dynamodb")
    print(f"Seeding stack '{args.stack_name}' in {session.region_name}")

    for table_name in (customers_table, orders_table):
        try:
            client.describe_table(TableName=table_name)
        except client.exceptions.ResourceNotFoundException:
            print(f"Table '{table_name}' not found in {session.region_name}. "
                  "Check --stack-name and --region / AWS_REGION.", file=sys.stderr)
            return 1

    deleted = 0
    for c in customers:
        keep = {f"ADDR#{a['address_id']}" for a in c["addresses"]}
        for key in stale_address_keys(client, customers_table, c["customer_id"], keep):
            client.delete_item(TableName=customers_table, Key=key)
            deleted += 1

    dynamodb = session.resource("dynamodb")
    for table_name, items in ((customers_table, cust_items), (orders_table, order_items)):
        with dynamodb.Table(table_name).batch_writer() as batch:
            for item in items:
                batch.put_item(Item={k: v for k, v in item.items() if v is not None})

    print(f"Seeded {len(cust_items)} customer items ({len(customers)} companies) into {customers_table}")
    print(f"Seeded {len(order_items)} orders into {orders_table}")
    if deleted:
        print(f"Removed {deleted} stale approved address(es)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
