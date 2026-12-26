depot/exports.py:27 - SQL injection: `columns` from the query string is formatted into the SELECT.
depot/deposits.py:61 - release loads the deposit by id without a tenant check (IDOR).
depot/availability.py:34 - cache key does not include the tenant, so availability leaks across tenants.
depot/deposits.py:37 - capture is retried on timeout without an idempotency key, which can charge the customer twice.
depot/webhooks.py:44 - the webhook signing secret is stored in the audit log.
depot/pricing.py:21 - mutates the cached tariff card, so discounts compound.
depot/deposits.py:81 - callback is not idempotent, a replay adds the captured amount again.
depot/reservations.py:200 - LIMIT size instead of size + 1, so there is never a next page.
depot/webhooks.py:97 - SSRF: a manager can register a URL that points to an internal host.
depot/exports.py:34 - no role check, any signed-in user can export all reservations.
