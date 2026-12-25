depot/invoices.py:9 - rates.billable now returns quarter hours, but late_fee still multiplies it by the hourly late rate, so late fees are four times too high.
depot/availability.py:34 - the cache is shared by all tenants and the key has only category and day, so one company sees the fleet of another.
depot/deposits.py:37 - capture is retried after a timeout without a key; the first request may have gone through, so the customer pays damage twice.
depot/jobs.py:38 - status 'no_show' violates the CHECK in migration 0003, so the job fails every time and the assets stay blocked.
depot/transfers.py:25 - locks the asset and then the depot; maintenance.send_to_service takes them the other way round, so both can deadlock.
depot/statements.py:16 - bounds keep the local offset, but stored times are UTC text ending in Z and are compared as text, so invoices near midnight fall in the wrong month.
depot/reservations.py:200 - fetches only `size` rows while paging.cut needs size + 1, so `next` is always null and listings and exports stop after the first page.
depot/deposits.py:61 - deposit is loaded by id without tenant_id, so staff of one company can release the deposit of another.
depot/customers.py:85 - loyalty_entries cascade on delete and are not moved first, so merging loses the points of the duplicate.
depot/webhooks.py:44 - the signing secret is written to the audit log in clear; audit only masks password, token and card_token, and clerks can read it.
depot/availability.py:66 - alternatives does not filter retired_at, so swap can move a booking to a retired asset.
depot/deposits.py:81 - the gateway repeats callbacks with the same id, and each repeat adds the amount to captured_cents again.
depot/exports.py:27 - `columns` goes into the SELECT unchecked: SQL injection that reads other tables such as password hashes.
depot/pricing.py:21 - writes the discount into the dict cached by tariffs.card, so later quotes for everyone get it, and it compounds.
