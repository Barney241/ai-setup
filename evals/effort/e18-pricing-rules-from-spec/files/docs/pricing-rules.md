# Pricing rules

This is how Larkmoor prices an order. `price_order(order, promotions)` takes an `Order` and all promotions we have on
file, and returns a `Quote`. An order is priced in stages: lines (section 2), line promotions (4 and 5), order promotions
(6), shipping (7), total (8). Field names in `code` are the ones in `pricing/models.py`.

## 1. Money

1. Prices, promotion values, minimums, maximums and the shipping charge come in as `Decimal` amounts in major units, for
   example euros. Every amount in the `Quote` is a whole number of minor units, for example cents.
2. JPY, KRW and ISK have no decimals. KWD, BHD and TND have three. Every other currency has two.
3. "Rounded" means to whole minor units, with exactly half going up. A rule that rounds in another way says so.
4. Do not round anywhere a rule does not tell you to. A promotion amount, minimum or maximum in major units is rounded when
   it is converted to minor units, except where rule 4.3 says otherwise.

## 2. Lines

1. The quote has one `LineQuote` for each order line, in the same order, also when two lines have the same SKU.
2. `gross` is the unit price times the quantity. It is rounded once for the line, not once per unit.
3. A line can have price breaks, pairs of minimum quantity and unit price, in any order. The break with the highest minimum
   that the quantity reaches replaces the unit price for all units of the line. Reaching the minimum exactly is enough.
4. The quantity that is compared with a break is the total quantity of that SKU in the order, over all its lines. Each line
   still uses its own list of breaks.
5. A line with quantity 0 stays in the quote with zero amounts and no promotions. A negative quantity or a negative unit
   price raises `ValueError`.
6. `subtotal` is the sum of `gross` over all lines.

## 3. Which promotions can be used

1. `starts_on` and `ends_on` are dates in shop time and both days are included. A missing date means no limit on that side.
   Shop time is UTC+02:00 all year. A `placed_at` without a time zone is already in shop time.
2. A promotion with a `code` is used only when the customer entered that code. Upper and lower case and spaces around the
   code make no difference, on either side.
3. If `tiers` is not empty, the order's `tier` must be in it. If `currency` is set, it must be the order's currency.
4. A promotion with a `minimum` needs at least that amount, and exactly that amount is enough. What is measured depends on
   the stage:
   - line: the sum of `gross` of the lines in scope
   - order: what is left of the lines in scope after all line promotions, before any order promotion
   - shipping: what is left of all lines except gift cards after all line and order promotions
5. Scope: a line is in scope when its SKU is in `skus` or its category is in `categories`. If both are empty, all lines are
   in scope. A SKU in `exclude_skus` is never in scope.
6. Categories are paths. `paper` covers `paper` and `paper/cards`, but not `paperclips`.
7. Promotions are always considered in the same order: highest `priority` first, then by `id` in plain string order. The
   order of the `promotions` list means nothing.

## 4. Line promotions (`stage="line"`)

1. `percent` takes `value` percent off what is left of the line after the line promotions before it, rounded for each line.
2. `amount` takes `value` off each unit.
3. For `amount`, multiply `value` by the quantity first and round the result for the line.
4. `multibuy` gives away units. Put all units of all lines in scope together. For each complete group of `group_size` units,
   `free_units` units are free. The free units are the cheapest in the whole pool, and among units with the same price those
   of the earlier line go first. A line's discount is its number of free units times its unit price, rounded.
5. The multibuy pool uses unit prices before any promotion, and it contains every line in scope, even lines where a
   different promotion wins under section 5.
6. All line promotions together take at most 60 % of a line's `gross`, rounded down. A promotion that would go over that
   limit gives only the part that still fits.

## 5. Exclusive line promotions

1. For each line on its own there are several alternatives: all line promotions that are not `exclusive`, applied one after
   another, or any single `exclusive` one alone.
2. The line gets the alternative with the biggest discount, compared after the limit in rule 4.6.
3. If the non-exclusive ones together give the same as an exclusive one, the non-exclusive ones are used. Between two equal
   exclusive ones, the first in the order of rule 3.7 is used.

## 6. Order promotions (`stage="order"`)

1. `percent` takes `value` percent off what is left of the lines in scope, after line promotions and after the order
   promotions before it. It is rounded once for the order, not for each line.
2. `amount` takes `value` off once, but not more than what is left of the lines in scope.
3. `max_discount` limits what the promotion gives. It is used for order and shipping promotions only.
4. If one or more usable order promotions are `exclusive` and would give something, the first of those in the order of rule
   3.7 is the only order promotion used. This is so even when another one would give more. Line and shipping promotions are
   not affected.
5. All line and order promotions together take at most 75 % of the `gross` of all lines except gift cards, rounded down. An
   order promotion that would go over that limit gives only the part that still fits.
6. Each order promotion is spread over the lines in its scope in proportion to what is left of each line at that moment.
   Round every share down. Then hand out the missing minor units one at a time, first to the lines that lost the largest
   fraction, and between equal fractions to the earlier line. The sum per line is `order_discount`.

## 7. Shipping

1. `shipping` in the quote is the order's shipping charge, rounded. No percentage and no limit above includes it.
2. If the order has no units, or only gift cards, nothing is shipped and `shipping` is 0.
3. A promotion with `stage="shipping"` and `kind="free"` pays the whole charge, or at most `max_discount` if that is set.
   What it pays is `shipping_discount`, which is not part of `discount`.
4. Only one shipping promotion is used, the one that pays most. Between equal ones the first in the order of rule 3.7 is
   used. `exclusive` and the scope fields mean nothing for shipping promotions.

## 8. Quote

1. `discount` is the sum of `line_discount` and `order_discount` over all lines. A line's `net` is its `gross` minus both.
2. `total` is `subtotal - discount + shipping - shipping_discount + rounding`.
3. `rounding` is 0 except in CHF. There the total is brought to the nearest multiple of 5 minor units, and `rounding` is what
   was added, or a negative number for what was taken away.
4. `promotions` of a line lists the line promotions that gave that line more than zero, in the order of rule 3.7.
   `promotions` of the quote lists every promotion that gave more than zero anywhere: first line, then order, then shipping
   promotions, each in the order of rule 3.7 and named once.
5. `codes` has one entry for each code the customer entered, trimmed and in upper case. Blank codes are left out. The value
   is the first of these that is true:
   - `unknown`: no promotion has this code
   - `inactive`: the order was placed outside its dates
   - `not_eligible`: wrong tier or currency
   - `below_minimum`: the minimum is not reached
   - `no_effect`: it could be used but gave nothing, for example because another promotion won
   - `applied`: it gave more than zero
6. If several promotions share a code, the code gets the status that is furthest down that list.

## 9. Special cases

These go before everything above.

1. Lines tagged `gift-card` are never in scope of any promotion. They count in `subtotal` and `total` like other lines.
2. Lines tagged `clearance` are never in scope of a line promotion. Order promotions treat them like other lines.
3. A line whose unit price comes from a price break is not in scope of a line promotion, unless the promotion has
   `allow_breaks`. Order promotions treat it like other lines.
4. For orders with tier `trade`, every price break starts at half its minimum quantity, rounded up to a whole unit.
5. A promotion with a `code` stays usable after `ends_on` until 03:00 shop time on the next day. At 03:00 it is over.

## 10. Example

An EUR order placed on 14 May 2031 at noon shop time, with a shipping charge of 5.90 and the code `desk5`:

| SKU | category | quantity | unit price | tags |
|---|---|---|---|---|
| CARD-A | paper/cards | 3 | 2.35 | |
| PEN-B | pens | 5 | 1.99 | |
| BOX-C | storage | 1 | 14.90 | clearance |
| GIFT | gifts | 1 | 20.00 | gift-card |

Promotions, all without dates:

| id | stage | kind | value | other fields |
|---|---|---|---|---|
| `cards` | line | percent | 15 | `categories=("paper",)`, `priority=5` |
| `three-two` | line | multibuy | | `group_size=3`, `free_units=1`, `exclusive=True` |
| `desk` | order | percent | 5 | `code="DESK5"`, `minimum=25` |
| `post` | shipping | free | | `minimum=25`, `max_discount=4` |

| SKU | gross | line_discount | order_discount | net | promotions |
|---|---|---|---|---|---|
| CARD-A | 705 | 106 | 30 | 569 | `cards` |
| PEN-B | 995 | 398 | 30 | 567 | `three-two` |
| BOX-C | 1490 | 0 | 74 | 1416 | |
| GIFT | 2000 | 0 | 0 | 2000 | |

`subtotal` 5190, `discount` 638, `shipping` 590, `shipping_discount` 400, `rounding` 0, `total` 4742, `promotions`
`("cards", "three-two", "desk", "post")`, `codes` `{"DESK5": "applied"}`.
