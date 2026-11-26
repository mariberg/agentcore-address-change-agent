# DynamoDB Data Model

## Design Philosophy & Approach
Demo-scale (1 RPS avg / 2 RPS peak) address-change agent. The design is access-pattern driven and keeps things as simple as possible:
- Every pattern is a `GetItem`, a single-partition `Query`, or a single `TransactWriteItems`. No Scans.
- Entities that are always queried by the same parent ID share a partition (customer + approved addresses).
- Entities looked up by their own ID (orders, tickets) get their own table keyed by that ID.
- Append-only history (audit log) is kept in its own table because it grows without bound and has a different write profile.
- All tables use on-demand capacity; there is no need to size throughput at this scale.

## Aggregate Design Decisions
- **Customer + ApprovedAddresses → item collection** in `customers` (PK=`customer_id`). Identifying relationship: an address cannot exist without its customer, and `customer_id` is always known when addresses are read (AP 2, 3, 4). Bounded size (a handful of addresses). Removes a table and a GSI.
- **Orders → own table** keyed by `order_id`, because the agent often has only the order ID (AP 1). Listing a customer's open orders (AP 5) is served by a sparse GSI.
- **AuditLog → own table**, item collection per order (PK=`order_id`, SK=timestamp). Append-only, unbounded growth.
- **ReviewTickets → own table** keyed by `ticket_id`; the only read is by ticket ID.

## Table Designs

### customers Table

| customer_id (PK) | sk (SK) | name | email | phone | account_approved | label | street | city | postal_code | country |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C-1001 | PROFILE | Anna Berg | anna@example.com | +46700000001 | true | | | | | |
| C-1001 | ADDR#A-1 | | | | | Home | Storgatan 1 | Stockholm | 11122 | SE |
| C-1001 | ADDR#A-2 | | | | | Office | Kungsgatan 5 | Stockholm | 11143 | SE |
| C-1002 | PROFILE | Erik Lund | erik@example.com | +46700000002 | false | | | | | |
| C-1002 | ADDR#A-3 | | | | | Home | Drottninggatan 9 | Uppsala | 75320 | SE |

- **Purpose**: Customer profile (used for account approval and contact verification) and the customer's approved delivery addresses.
- **Aggregate Boundary**: Item collection per customer: one `PROFILE` item plus N `ADDR#` items. Items are separate so that address reads never pull profile data and vice versa.
- **Partition Key**: `customer_id` (String). High cardinality, uniform access. Identifying relationship: addresses cannot exist without the customer and `customer_id` is always known.
- **Sort Key**: `sk` (String). `PROFILE` for the profile; `ADDR#<address_id>` for addresses. Allows `GetItem` on one address (AP 4) and `begins_with(ADDR#)` Query for all (AP 3).
- **SK Taxonomy**: `PROFILE`, `ADDR#<address_id>`
- **Attributes**: customer_id (S), sk (S), name (S), email (S), phone (S), account_approved (BOOL) on PROFILE; label (S), street (S), city (S), postal_code (S), country (S) on ADDR#.
- **Bounded Read Strategy**: ADDR# query is bounded to a few items per customer; no pagination needed (still handle `LastEvaluatedKey`).
- **Access Patterns Served**: #2, #3, #4
- **Capacity Planning**: On-demand. ≤ 2 RPS per pattern.

### orders Table

| order_id (PK) | customer_id | status | open_customer_id | shipping_address | updated_at |
| --- | --- | --- | --- | --- | --- |
| O-5001 | C-1001 | OPEN | C-1001 | {street: Storgatan 1, city: Stockholm, postal_code: 11122, country: SE, address_id: A-1} | 2026-11-20T10:00:00Z |
| O-5002 | C-1001 | OPEN | C-1001 | {street: Kungsgatan 5, city: Stockholm, postal_code: 11143, country: SE, address_id: A-2} | 2026-11-21T09:30:00Z |
| O-5003 | C-1001 | SHIPPED | | {street: Storgatan 1, city: Stockholm, postal_code: 11122, country: SE, address_id: A-1} | 2026-11-10T08:00:00Z |
| O-5004 | C-1002 | OPEN | C-1002 | {street: Drottninggatan 9, city: Uppsala, postal_code: 75320, country: SE, address_id: A-3} | 2026-11-22T12:15:00Z |
| O-5005 | C-1002 | CANCELLED | | {street: Drottninggatan 9, city: Uppsala, postal_code: 75320, country: SE, address_id: A-3} | 2026-11-05T16:45:00Z |

- **Purpose**: Orders and their current shipping address.
- **Aggregate Boundary**: One item per order, with the shipping address embedded as a map (always read and updated together with the order).
- **Partition Key**: `order_id` (String). Orders are looked up by order ID alone (AP 1). Not an identifying relationship (an order is retrieved without its customer).
- **Sort Key**: none.
- **SK Taxonomy**: n/a
- **Attributes**: order_id (S), customer_id (S), status (S: OPEN/SHIPPED/CANCELLED/...), open_customer_id (S, only present while the order is open), shipping_address (M), updated_at (S, ISO-8601).
- **Bounded Read Strategy**: GetItem only on the base table.
- **Access Patterns Served**: #1, #8 (and #5 via GSI)
- **Capacity Planning**: On-demand. ≤ 2 RPS per pattern.

| open_customer_id (GSI PK) | order_id (GSI SK) | customer_id | status | shipping_address | updated_at |
| --- | --- | --- | --- | --- | --- |
| C-1001 | O-5001 | C-1001 | OPEN | {...Storgatan 1...} | 2026-11-20T10:00:00Z |
| C-1001 | O-5002 | C-1001 | OPEN | {...Kungsgatan 5...} | 2026-11-21T09:30:00Z |
| C-1002 | O-5004 | C-1002 | OPEN | {...Drottninggatan 9...} | 2026-11-22T12:15:00Z |

### open-orders-by-customer GSI
- **Purpose**: List a customer's open orders (AP 5) without scanning or filtering.
- **Partition Key**: `open_customer_id` - one value per customer; many distinct values, tiny partitions.
- **Sort Key**: `order_id` - unique per order, gives a stable order and pagination.
- **Multi-Attribute Key Decision**: Not needed. Each key is a single attribute.
- **Projection**: ALL. Items are ~1 KB. The "change all my orders" flow needs status and the current address, so ALL avoids a follow-up GetItem per order.
  - **Per-Pattern Projected Attributes**: AP 5 needs order_id, customer_id, status, shipping_address.
- **Sparse**: `open_customer_id` is set only while the order is open and removed (`REMOVE open_customer_id`) when it ships or is cancelled. Closed orders never enter the index, so the Query returns open orders only.
- **Access Patterns Served**: #5
- **Capacity Planning**: On-demand. ≤ 2 RPS. GSI is written only when an order opens or closes (not on address updates, since the GSI key does not change; ALL projection still replicates the address change, 1 extra write).

### review_tickets Table

| ticket_id (PK) | order_id | customer_id | requested_address | reason | status | created_at |
| --- | --- | --- | --- | --- | --- | --- |
| T-9001 | O-5001 | C-1001 | {street: Okand 1, city: Malmo, ...} | ADDRESS_NOT_APPROVED | PENDING | 2026-11-24T10:00:00Z |
| T-9002 | O-5004 | C-1002 | {street: Okand 2, city: Lund, ...} | ACCOUNT_NOT_APPROVED | PENDING | 2026-11-25T11:20:00Z |

- **Purpose**: Refusal/escalation tickets created when the agent declines an address change.
- **Aggregate Boundary**: One item per ticket.
- **Partition Key**: `ticket_id` (String, unique ID such as ULID/UUID). Uniform distribution.
- **Sort Key**: none.
- **SK Taxonomy**: n/a
- **Attributes**: ticket_id (S), order_id (S), customer_id (S), requested_address (M), reason (S), status (S), created_at (S).
- **Bounded Read Strategy**: GetItem only. USER confirmed lookup by ticket ID only; no GSI.
- **Access Patterns Served**: #6a, #6b
- **Capacity Planning**: On-demand. ≤ 2 RPS.

### audit_log Table

| order_id (PK) | sk (SK) | customer_id | action | actor | old_address | new_address |
| --- | --- | --- | --- | --- | --- | --- |
| O-5001 | 2026-11-20T10:00:00.123Z#E-01 | C-1001 | ADDRESS_CHANGED | agent | {...Storgatan 1...} | {...Kungsgatan 5...} |
| O-5001 | 2026-11-24T10:00:00.456Z#E-02 | C-1001 | CHANGE_REFUSED | agent | {...Kungsgatan 5...} | {...Okand 1...} |
| O-5004 | 2026-11-22T12:15:00.789Z#E-03 | C-1002 | ADDRESS_CHANGED | agent | {...} | {...Drottninggatan 9...} |

- **Purpose**: Append-only history of everything that happens to an order.
- **Aggregate Boundary**: Item collection per order; one item per event.
- **Partition Key**: `order_id` (String). Identifying relationship: events belong to an order and `order_id` is always known when reading history.
- **Sort Key**: `sk` (String) = `<ISO-8601 timestamp>#<event_id>`. Chronological ordering; event_id guarantees uniqueness for same-millisecond events.
- **SK Taxonomy**: `<timestamp>#<event_id>`
- **Attributes**: order_id (S), sk (S), customer_id (S), action (S), actor (S), old_address (M), new_address (M).
- **Bounded Read Strategy**: Query on `order_id`, `ScanIndexForward=true`, paginate with `LastEvaluatedKey` (page size e.g. 50). Per-order event counts are small.
- **Access Patterns Served**: #7a, #7b, #8 (audit item written in the same transaction)
- **Capacity Planning**: On-demand. ≤ 2 RPS.

## Access Pattern Mapping
### Solved Patterns

| Pattern # | Description | Type | Peak RPS | Items Returned | Avg Item Size | Table/GSI Used | DynamoDB Operations | Implementation Notes |
|-----------|-------------|------|----------|----------------|---------------|----------------|---------------------|----------------------|
| 1 | Get an order by ID | GetItem | 2 | - | 1 KB | orders | GetItem(order_id), ConsistentRead=true when used by change_address | Simple PK lookup |
| 2 | Get a customer by ID | GetItem | 2 | - | 1 KB | customers | GetItem(customer_id, sk=PROFILE) | Use `account_approved` for the approval check |
| 3 | List a customer's approved addresses | Query | 2 | ~3 | 1 KB | customers | Query(customer_id = :c AND begins_with(sk, "ADDR#")) | Bounded to a handful of items |
| 4 | Check address X belongs to customer Y | GetItem | 2 | - | 1 KB | customers | GetItem(customer_id=Y, sk="ADDR#X"), ConsistentRead=true | Item exists ⇒ address belongs to customer |
| 5 | List a customer's open orders | Query | 2 | ~5 | 1 KB | open-orders-by-customer GSI | Query(open_customer_id = :c) | Sparse GSI: only open orders; GSI reads are eventually consistent |
| 6a | Write a refusal ticket | PutItem | 2 | - | 1 KB | review_tickets | PutItem with `attribute_not_exists(ticket_id)` | Generate unique ticket_id (ULID/UUID) |
| 6b | Read a refusal ticket | GetItem | 2 | - | 1 KB | review_tickets | GetItem(ticket_id) | |
| 7a | Append audit entry | PutItem | 2 | - | 1 KB | audit_log | PutItem(order_id, sk=`<ts>#<event_id>`) with `attribute_not_exists(order_id)` | Used standalone for refusals; inside the transaction for changes |
| 7b | Read order history | Query | 2 | ~10 | 1 KB | audit_log | Query(order_id = :o), ScanIndexForward=true | Paginate with LastEvaluatedKey |
| 8 | Update order address + audit | TransactWriteItems | 2 | - | 1 KB | orders + audit_log | Update orders(order_id) SET shipping_address, updated_at with `status = :open`; Put audit_log entry | Atomic: both succeed or neither. Transaction costs 2x WCU. Condition fails if order is no longer OPEN |

## Hot Partition Analysis
- **customers**: ≤ 2 RPS spread across customers; one partition tolerates 3,000 RCU / 1,000 WCU ✅
- **orders**: Keyed by unique order_id ✅
- **open-orders-by-customer GSI**: One partition per customer; a customer's open orders are few ✅
- **review_tickets**: Unique ticket_id ✅
- **audit_log**: One partition per order; per-order events are few ✅

## Trade-offs and Optimizations
- **Aggregate Design**: Customer profile and addresses share a partition (4 tables instead of 5) at the cost of mixed item shapes in one table. Gains: one-partition reads for AP 2/3/4 and no GSI.
- **Sparse GSI**: `open_customer_id` exists only on open orders, so AP 5 needs no filter expression and the index stays small. The application must remove the attribute when an order closes (done in whatever code closes orders / seed data must set it for open orders).
- **GSI Projection**: ALL, trading a little storage and write cost for no follow-up reads. Negligible at this scale.
- **Denormalization**: `customer_id` is copied onto audit_log and review_tickets as a plain attribute for traceability. No index is created on it, since no pattern needs it.
- **Transactional change**: Order update and audit write are in one `TransactWriteItems` (2x WCU) to guarantee no change goes unlogged.
- **Embedded address**: The order stores a copy of the address, not a reference. The order keeps the address it was shipped to even if the customer later edits or removes the approved address.
- **Not covered by design**: Listing a customer's tickets or open tickets for reviewers (USER: not needed). If needed later, add a GSI on review_tickets.

## Validation Results 🔴

- [x] Reasoned step-by-step through design decisions
- [x] Aggregate boundaries clearly defined based on access pattern analysis
- [x] Every access pattern solved
- [x] Unnecessary GSIs removed (approved addresses solved by identifying relationship; only one GSI remains)
- [x] Multi-attribute keys: not applicable (single-attribute GSI keys)
- [x] Base table keys use single attributes or composite strings
- [x] All tables and GSIs documented with justification
- [x] Hot partition analysis completed
- [x] Trade-offs explicitly documented
- [x] No Scans used
- [x] Cross-referenced against `dynamodb_requirement.md`
- [x] Capacity and cost analysis completed using `compute_performances_and_costs` (see Cost Report below)


## Cost Report

> **Disclaimer:** This estimate covers **read/write request costs** and **storage costs** only,
> based on DynamoDB Standard table class on-demand pricing for the **US East (N. Virginia) /
> us-east-1** region. Prices were last verified in **January 2026**. Additional features such as
> Point-in-Time Recovery (PITR), backups, streams, and data transfer may incur additional costs.
> Actual costs may also vary based on your AWS region, pricing model (on-demand vs. provisioned),
> reserved capacity, and real-world traffic patterns. This report assumes constant RPS and average
> item sizes. For the most current pricing, refer to the
> [Amazon DynamoDB Pricing](https://aws.amazon.com/dynamodb/pricing/) page.

**Total Monthly Cost: $30.31**

| Source                  | Monthly Cost |
| ----------------------- | ------------ |
| Storage                 | $0.00        |
| Read and write requests | $30.30       |

### Storage Costs

**Monthly Cost:** $0.00

| Resource                | Type  | Storage (GB) | Monthly Cost |
| ----------------------- | ----- | ------------ | ------------ |
| customers               | Table | 0.00         | $0.00        |
| orders                  | Table | 0.00         | $0.00        |
| open-orders-by-customer | GSI   | 0.00         | $0.00        |
| review_tickets          | Table | 0.00         | $0.00        |
| audit_log               | Table | 0.00         | $0.00        |

### Read and Write Request Costs

**Monthly Cost:** $30.30

| Resource                | Type  | Monthly Cost |
| ----------------------- | ----- | ------------ |
| customers               | Table | $1.32        |
| orders                  | Table | $13.83       |
| open-orders-by-customer | GSI   | $7.25        |
| review_tickets          | Table | $3.62        |
| audit_log               | Table | $4.28        |

#### customers Table

**Monthly Cost:** $1.32

| Pattern | Operation | RPS | RRU / WRU | Monthly Cost |
| ------- | --------- | --- | --------- | ------------ |
| AP2     | GetItem   | 2.0 | 0.50      | $0.33        |
| AP3     | Query     | 2.0 | 0.50      | $0.33        |
| AP4     | GetItem   | 2.0 | 1.00      | $0.66        |

#### orders Table

**Monthly Cost:** $13.83

| Pattern | Operation          | RPS | RRU / WRU | Monthly Cost |
| ------- | ------------------ | --- | --------- | ------------ |
| AP1     | GetItem            | 2.0 | 1.00      | $0.66        |
| AP8     | TransactWriteItems | 2.0 | 4.00      | $13.18       |

#### orders Table / open-orders-by-customer GSI

**Monthly Cost:** $7.25

| Pattern | Operation          | RPS | RRU / WRU | Monthly Cost |
| ------- | ------------------ | --- | --------- | ------------ |
| AP5     | Query              | 2.0 | 1.00      | $0.66        |
| AP8¹    | TransactWriteItems | 2.0 | 2.00      | $6.59        |

#### review_tickets Table

**Monthly Cost:** $3.62

| Pattern | Operation | RPS | RRU / WRU | Monthly Cost |
| ------- | --------- | --- | --------- | ------------ |
| AP6a    | PutItem   | 2.0 | 1.00      | $3.29        |
| AP6b    | GetItem   | 2.0 | 0.50      | $0.33        |

#### audit_log Table

**Monthly Cost:** $4.28

| Pattern | Operation | RPS | RRU / WRU | Monthly Cost |
| ------- | --------- | --- | --------- | ------------ |
| AP7a    | PutItem   | 2.0 | 1.00      | $3.29        |
| AP7b    | Query     | 2.0 | 1.50      | $0.99        |

¹ **GSI additional writes** - When a table write changes attributes projected into a GSI,
DynamoDB performs an additional write to that index, incurring extra WRUs. If the GSI partition
key value changes, the cost doubles (delete + insert) - this estimate assumes single writes only.
[Learn more](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/GSI.html#GSI.ThroughputConsiderations.Writes)

<!-- end-cost-report -->