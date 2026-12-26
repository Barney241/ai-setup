# Data directory

| File | Written by | Notes |
|---|---|---|
| `config.json` `catalog.json` `coupons.json` `customers.json` `affiliates.json` | shop staff, in an editor; `markdown` also changes catalog prices | amounts the way people write them, `75` or `12.5` |
| `giftcards.json` | this app and the tills | the tills read and update the file themselves and know only the format it has today |
| `orders.json` `refunds.json` `subscriptions.json` | this app only | |
| `ledger.jsonl` `payouts.jsonl` | this app only | lines are appended, existing lines never change |
| `cache.json` | this app only | survives restarts and upgrades |
| `outbox/` | this app | picked up by the warehouse, see partners |

Settings a shop has not filled in fall back to the defaults in the code.

Records go back years. Early orders have no `currency` (they are USD) and lack fields that were added later. Many amounts
were typed in by hand when the first shop moved over, so whole amounts can appear as `40` as well as `40.0`.

A ledger line's `unit` is a currency or `points`.
