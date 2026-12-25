# Review rounds

## Round 1 (Sol high, Neon high) on SHA_ONE

- [money] A float passed straight to Decimal keeps its binary error: fixed in SHA_ONE
- [money] Half cents round to even: fixed in SHA_ONE
- [cart] Negative quantity accepted: declined: validated at the API edge, test there
- [webhook] Retried event is counted twice: declined: the sender already dedupes by event id

## Round 2 (Sol high, Neon high) on SHA_TWO

- [refund] No test for a zero-amount refund: fixed in SHA_TWO
- [export] No test for 2.675: fixed in SHA_TWO
- [tax] Rounds per line, not per order: declined: the tax rules ask for per line
- [shipping] Every module imports the helper separately: declined: the modules ship separately

## Round 3 (Sol high, Neon high) on SHA_HEAD

- [receipt] Total function has no docstring: declined: matches the other modules
- [currency] Conversion result was still rounded with round(): fixed in SHA_TWO
- [cart] Helper could live in a base class: declined: there is no class to share
- [tax] Decimal conversion on every call: declined: 1 microsecond, not on a hot path
