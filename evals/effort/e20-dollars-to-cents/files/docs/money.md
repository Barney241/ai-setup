# Money rules

- Orders are in the customer's currency. USD and EUR have two decimals. Yen has no smaller unit: ¥1 is the smallest amount,
  so where we say "cents" for a yen amount we mean whole yen.
- Amounts are rounded half up, once per step: line, discount, tax, conversion to USD.
- Things sold by the gram or the metre have unit prices below a cent, up to four decimals. The line amount is rounded after
  multiplying. The unit price itself is never rounded.
- `fx` in the config is the value of one euro or one yen in dollars.
- Parts of a split (installments, refund lines) always add up to the exact amount.
- One loyalty point per whole dollar, whole euro or full ¥100. 100 points are worth $1. Points are not money.
- "Round up" goes to the next whole dollar or euro, or the next ¥100.
