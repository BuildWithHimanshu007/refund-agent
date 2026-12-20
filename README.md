# Refund Agent

Google ADK assistant with MongoDB lookups and guarded refund-request creation. Creates requests only; it never transfers funds.

## Setup

Use Python 3.12. From this repository:

```sh
python -m venv .venv
# Activate the environment for your shell.
pip install -r requirements-dev.txt
# Copy .env.example to .env and supply your own credentials.
python -m pytest -q
adk web .
```

The model is configurable with GEMINI_MODEL. Verify model availability for your Google account before running live requests. Imports do not connect to MongoDB. Database operations have bounded network timeouts and sanitized errors.

## Required host integration

This is a review-ready library/demo, not a deployed customer portal. The host must authenticate customers and populate `authenticated_customer_id` in ADK session state from its verified identity mapping, never from chat text or client-supplied session updates. Tools expose no customer ID argument to the model. The default ADK playground has no authenticated customer mapping and therefore fails closed.

After an authenticated customer explicitly confirms an order in a trusted UI, the host may set `confirmed_refund` to `{"order_id": "O1", "customer_id": "C1"}` for that session. This one-use confirmation is consumed before an attempt. No tool lets the model grant itself confirmation. Do not expose arbitrary session-state writes to clients. Serialize requests per session. A transient failure requires fresh confirmation; look up existing status before retrying.

## Data and policy

Collections: customers, orders, payments, shipments, refund_policies, refund_requests. IDs are nonempty strings. Orders include customer_id and category. Payments use completed status and a finite positive numeric amount. Shipments use delivered status and a UTC datetime or ISO timestamp. Naive timestamps are interpreted as UTC. Policies require an integer return_window_days from 0 to 3650. The exact elapsed window is enforced; future delivery dates fail closed.

A unique index on refund_requests.order_id enforces **one request per order for all statuses**, including rejected requests. This conservative change prevents duplicate submissions and repeated refunds. Resolve existing duplicates before deployment. Requests ensure the index before insertion; production operators should provision it during migration. Partial refunds and reopened requests need a separate reviewed design. Policy reads and the insert are not a multi-collection transaction: payment/policy changes during an operation need transactional integration before production use. Amounts currently follow the original numeric schema; production currency accounting should use integer minor units or an agreed Decimal128 schema.

## Verification

Tests use an isolated in-memory MongoDB substitute and the installed ADK schema generator, with no live credentials or model calls. They cover ownership, missing data, malformed inputs, invalid amounts/policies/dates, sanitized outages, duplicate-index enforcement, trusted confirmation and ADK tool schemas. A real MongoDB concurrency test and authenticated end-to-end model run remain deployment checks.

Only selected source files were copied from the local project. Original .env, .adk sessions, cached files and mockdata were excluded. Keep credentials local. No license is granted by this repository unless its owner adds one.
