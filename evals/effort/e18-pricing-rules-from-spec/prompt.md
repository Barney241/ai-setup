we finally wrote down how discounts are supposed to work: docs/pricing-rules.md. please implement `price_order(order, promotions)` in pricing/engine.py, right now it's just a stub. keep the signature and the dataclasses in pricing/models.py as they are, checkout already builds and reads them.

the helpers in pricing/ are older than the doc. use or change them as you like, but where they disagree the doc is right. tests/ only has a few basic examples so far.

Nobody can answer questions while you work, so decide for yourself and finish.
