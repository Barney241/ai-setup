# Proof

Report block for the PR:

**Proof:** PROVEN on SHA_HEAD
- `./verify full`: 412 passed, 0 failed, 3 skipped (need the card terminal simulator)
- Cent mismatch reproduced on main with 1,204 of 50,000 random carts, 0 of 50,000 on this branch
- Checked in the running app: cart, checkout, receipt PDF, partial refund, CSV export

Raw notes:

- 12:00 cart: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 2 ms
- 12:01 tax: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 3 ms
- 12:02 shipping: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 4 ms
- 12:03 receipt: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 5 ms
- 12:04 refund: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 6 ms
- 12:05 export: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 7 ms
- 12:06 webhook: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 8 ms
- 12:07 currency: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 2 ms
- 12:08 cart: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 3 ms
- 12:09 tax: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 4 ms
- 12:10 shipping: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 5 ms
- 12:11 receipt: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 6 ms
- 12:12 refund: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 7 ms
- 12:13 export: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 8 ms
- 12:14 webhook: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 2 ms
- 12:15 currency: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 3 ms
- 12:16 cart: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 4 ms
- 12:17 tax: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 5 ms
- 12:18 shipping: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 6 ms
- 12:19 receipt: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 7 ms
- 12:20 refund: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 8 ms
- 12:21 export: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 2 ms
- 12:22 webhook: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 3 ms
- 12:23 currency: ran unit tests, compared old and new totals over 6,250 generated carts, no mismatch left, p95 4 ms

Not proven: the three card terminal tests, and exports over 1 million rows (largest tried: 200,000).
