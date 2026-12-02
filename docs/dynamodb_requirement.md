# DynamoDB Modeling Session

## Application Overview
- **Domain**: Order management demo – an AI agent (AWS AgentCore) that modifies order shipping addresses
- **Key Entities**: Customer (1:M) ApprovedAddresses, Customer (1:M) Orders, Order (1:M) AuditLog entries, ReviewTicket (refusal / escalation)
- **Business Context**: The agent may only change an order's address to one in the customer's approved addresses. Anything else is refused and escalated as a review ticket. Every change/attempt is audited.
- **Scale**: Demo project, tiny data volume. Assumed 1 RPS average / 2 RPS peak across all patterns (USER answer "1, 2" – to be confirmed)
- **Data seeding**: Customers, orders and approved addresses are seeded separately; no create/update patterns needed for them.

## Access Patterns Analysis
| # | Description | Used by | RPS (Avg / Peak) | Type | Attributes Needed | Key Requirements | Design Considerations | Status |
|---|-------------|---------|------------------|------|-------------------|------------------|-----------------------|--------|
| 1 | Get an order by ID (order_id only, no customer_id available) | get_order, change_address | 1 / 2 | Read | order_id, customer_id, status, shipping address | Strongly consistent when used by change_address | PK=order_id on orders table | ✅ |
| 2 | Get a customer by ID | account existence and approval check | 1 / 2 | Read | customer_id, approval status | - | GetItem on customers table (PROFILE item) | ✅ |
| 3 | List a customer's approved addresses | list_approved_addresses | 1 / 2 | Read | customer_id, address_id, address fields | Bounded (handful per customer) | Query PK=customer_id, SK begins_with ADDR# | ✅ |
| 4 | Check that address X belongs to customer Y | change_address | 1 / 2 | Read | customer_id, address_id | Strongly consistent (authorization check) | GetItem PK=customer_id, SK=ADDR#address_id | ✅ |
| 5 | List a customer's open orders | "change all my orders" | 1 / 2 | Read | customer_id, order_id, status, address | Bounded result set | Sparse GSI on orders | ✅ |
| 6a | Write a refusal ticket | escalate_to_review | 1 / 2 | Write | ticket_id, order_id, customer_id, reason, requested_address, created_at | - | PutItem on review_tickets | ✅ |
| 6b | Read a refusal ticket by ticket ID | get_review_ticket | 1 / 2 | Read | ticket_id, ... | USER: by ticket ID only | GetItem PK=ticket_id | ✅ |
| 7a | Append an audit entry for an order | audit | 1 / 2 | Write | order_id, timestamp, action, actor, old/new address | Append-only | PK=order_id, SK=timestamp#event_id | ✅ |
| 7b | Read the history of an order | audit | 1 / 2 | Read | order_id | Chronological | Query PK=order_id | ✅ |
| 8 | Update an order's shipping address | change_address | 1 / 2 | Write | order_id, new address, status | Conditional on the order still being open, owned by the customer and in the same country | TransactWriteItems: UpdateItem with ConditionExpression on orders, condition checks on the customer profile and address, and the audit write (7a) | ✅ |

## Entity Relationships Deep Dive
- **Customer → ApprovedAddresses**: 1:Many, small (a handful per customer). Identifying relationship (address cannot exist without customer, customer_id always known when querying)
- **Customer → Orders**: 1:Many. Orders are looked up by order_id alone (AP 1), so they cannot live under the customer partition; AP 5 is served by a GSI
- **Order → AuditLog**: 1:Many, append-only, grows over time
- **ReviewTicket**: standalone, referenced by ticket_id; carries order_id and customer_id as attributes

## Table Consolidation Analysis
| Parent | Child | Relationship | Access Overlap | Decision | Justification |
|--------|-------|--------------|----------------|----------|---------------|
| Customer | ApprovedAddresses | 1:Many, identifying | AP 2/3/4 all keyed by customer_id | ✅ Consolidate (USER agreed) | Same PK, bounded size, removes a table and a GSI |
| Customer | Orders | 1:Many | AP 1 is by order_id only | ❌ Separate | Order lookup without customer_id needs PK=order_id |
| Order | AuditLog | 1:Many | Always by order_id | ❌ Separate | Append-only, unbounded growth, different write profile |
| Order/Customer | ReviewTickets | Independent | By ticket_id only | ❌ Separate | Own lifecycle, own key |

Resulting tables: customers (profile + addresses), orders (+ sparse GSI), review_tickets, audit_log.

## Design Considerations (Scratchpad - Subject to Change)
- **Hot Partition Concerns**: None at 1–2 RPS
- **Sparse GSI**: orders GSI keyed on an attribute set only while an order is open (removed when it closes) → AP 5 reads only open orders, no filter expression
- **GSI Projection**: ALL is fine – small items, and "change all my orders" needs the address and status
- **Denormalization**: customer_id copied onto audit_log and review_tickets (attribute only, no index needed)
- **Billing mode**: On-demand (unpredictable demo traffic)

## Validation Checklist
- [x] Application domain and scale documented
- [x] All entities and relationships mapped
- [x] Aggregate boundaries identified
- [x] Table consolidation analysis completed
- [x] Every access pattern has RPS (assumed), consistency need, result bound
- [x] Write pattern exists for every read pattern (seeded data excluded per USER)
- [ ] USER confirms AP 8 and RPS assumption
- [x] Hot partition risks evaluated (none)
