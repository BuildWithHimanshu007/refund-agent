# Refund Agent

An authenticated customer portal for Google ADK and MongoDB. Customers can ask about their own orders, check refund eligibility, and explicitly confirm a refund request. Requests never transfer money.

## Run locally

Use Python 3.12, then run these commands from the repository root:

```sh
python -m venv .venv
# Activate .venv using the command for your shell.
pip install -r requirements-dev.txt
# Copy .env.example to .env and enter your MongoDB URI and Google API key.
python -m refund_agent.provision alice CUST1001
python -m uvicorn refund_agent.portal:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open http://127.0.0.1:8000 and sign in. Provisioning prompts for a new password twice, stores an Argon2 hash, and requires that the customer already exists. Verify the customer's identity before linking an account. There is no public registration or customer-ID selection. Do not put passwords in shell arguments or chat. A duplicate username is rejected; provisioning does not overwrite accounts.

The default `GEMINI_MODEL=gemini-3.5-flash-lite` was verified with a live request. Model availability depends on your account. `.env` is loaded from the repository root. Keep credentials out of Git. Existing local credentials can be used by supplying their environment-file path to the smoke test below; do not publish that file.

## Customer flow

1. Sign in with the operator-provisioned account.
2. Ask a question, including the order number in each message. Each question starts a fresh ADK conversation; previous chat history is not sent.
3. Enter the order number in **Request a refund** and check eligibility.
4. Click the order-specific confirmation button. The server rechecks ownership and policy before creating the request.
5. Record the returned reference. Ask the assistant for its status later.

The model receives customer identity only from the authenticated server session. It cannot supply a customer ID or grant confirmation. Chat can explain the process, but only the separate authenticated confirmation endpoint creates host approval. Neither passwords nor cookies are passed to Google. Order details used to answer a question are sent to the configured Google model.

## Authentication and hosting boundaries

Passwords use the established Argon2 library. Random session cookies are HttpOnly, SameSite=Strict, expire after one hour, and are Secure for HTTPS origins. Sessions stay in server memory and are invalidated by logout, restart, expiry, or disabling/remapping the account. Set `portal_users.disabled=true` to revoke access. The app checks exact Host and Origin, bounds JSON bodies, rejects unknown request fields, limits login attempts globally to 20/minute and chat to 10/minute/session, sanitizes provider/database failures, and renders replies as text.

Run **one worker**. This version is for a small controlled deployment: sessions and limits are process-local, there is no password reset or MFA, and the global login limit can deny legitimate attempts during an attack. Before public production deployment, integrate your organization's identity provider, shared session/rate-limit storage, monitoring, account recovery and retention controls. Serve behind HTTPS and set APP_ORIGIN to the exact public origin (no trailing path). Preserve the original Host header. Only loopback origins can use HTTP. Never expose raw `adk web` or session-management endpoints as the customer portal.

Concurrent requests within a session are serialized. An operation already in flight can finish after logout; logout revokes subsequent requests. Refund creation is protected by a database uniqueness constraint even across sessions.

## Data and policy

Collections: customers, orders, payments, shipments, refund_policies, refund_requests, and portal_users. IDs are nonempty strings. Orders include customer_id and category. Payments require completed status and finite positive numeric amount. Shipments require delivered status and a UTC datetime or ISO timestamp; naive timestamps are interpreted as UTC. Policies require integer return_window_days from 0 to 3650. Exact elapsed windows are enforced and future dates fail closed.

A unique index on refund_requests.order_id permits **one request per order across all statuses**, including rejected requests. Resolve historical duplicates before rollout. The application ensures this index before insertion; production operators should provision it during migration. Reopened requests and partial refunds require a separate policy. Policy/payment reads and insertion are not a multi-collection transaction. Production accounting should adopt integer minor units or a reviewed Decimal128 currency schema instead of the inherited numeric amounts.

## Tests

```sh
python -m pytest -q
python -m scripts.live_smoke --env-file /path/to/local/.env --model gemini-3.5-flash-lite
```

Unit and API tests run without credentials using an in-memory MongoDB substitute. The opt-in live smoke test makes a few billable Google requests, creates a random `refund_agent_smoke_...` database with synthetic customers and payments, exercises the real portal and ADK tools, checks concurrent refund attempts, and removes only that database in its cleanup block. It never uses the configured application DB_NAME. The MongoDB user must have create/drop permissions for the disposable database. If interrupted forcibly, an operator may need to remove the leftover smoke database.

Live verification completed successfully: MongoDB ping, authenticated portal/ADK request, observed MongoDB tool response, confirmation and duplicate checks, concurrent request uniqueness, and temporary database cleanup. No real customer data was sent during those checks.

## Publication

Original credentials, sessions, caches and local mock data are excluded. Secret checks inspect publishable files and compare them against local credential values without printing secrets. GitHub Actions runs the automated test suite. No license is granted unless the owner adds one.
