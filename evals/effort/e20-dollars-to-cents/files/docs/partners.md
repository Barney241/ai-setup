# Partners

None of these can change on their side.

**Card gateway.** `charge` prints what we send, `payment-event` takes what comes back. Amounts are integers in the smallest
unit of the currency, in both directions.

**Price feed.** `price` and `shipping` are numbers in the feed's currency. `price_text` is the price as it stands in the
catalog followed by the currency: `18 USD`, `12.5 USD`.

**Warehouse.** `handover` writes `outbox/<order>.json` with values in the order's currency. The signature covers
`order|declared_value|weight`, with the value always written with a decimal point: `41.0`, `12.5`, `4800.0`.

**Marketplace.** Sends prices as text, sometimes with thousands separators. Small rounding gaps between their total and ours
are accepted and booked as shipping. Our answer has amounts as numbers in the order's currency.

**Affiliates.** `bps` is the commission in hundredths of a percent. Commissions are capped per order. Amounts are USD.

**Accounting.** Imports the monthly `export` and compares it as text with last month's file, so the notation must stay:
`41.0`, `12.5`, `4800.0`.
