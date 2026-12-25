from decimal import Decimal

from pricing.dates import is_running
from pricing.models import LineQuote, Order, Promotion, Quote
from pricing.money import round_minor, to_minor
from pricing.scope import in_scope

STATUSES = ("unknown", "inactive", "not_eligible", "below_minimum", "no_effect", "applied")


def normalise(code: str) -> str:
    return code.strip().upper()


def percent_of(value: Decimal, amount: int) -> int:
    return round_minor(value * amount / 100)


class Pricing:
    def __init__(self, order: Order, promotions: list[Promotion]):
        if any(line.quantity < 0 or line.unit_price < 0 for line in order.lines):
            raise ValueError("quantity and unit price must not be negative")
        self.order = order
        self.lines = order.lines
        self.entered = [code for code in dict.fromkeys(map(normalise, order.codes)) if code]
        self.ranked = sorted(promotions, key=lambda promotion: (-promotion.priority, promotion.id))
        self.status = {}
        self.usable = [promotion for promotion in self.ranked if self.can_use(promotion)]
        self.used = []
        self.unit_prices, self.from_break = [], []
        for line in self.lines:
            price, reached = self.unit_price(line)
            self.unit_prices.append(price)
            self.from_break.append(reached)
        self.gross = [self.minor(price * line.quantity) for price, line in zip(self.unit_prices, self.lines)]
        self.left = list(self.gross)
        self.line_promotions = [()] * len(self.lines)

    def minor(self, amount: Decimal) -> int:
        return to_minor(amount, self.order.currency)

    def can_use(self, promotion: Promotion) -> bool:
        if promotion.code is not None and normalise(promotion.code) not in self.entered:
            return False
        if not is_running(promotion, self.order.placed_at):
            self.status[id(promotion)] = "inactive"
        elif (promotion.tiers and self.order.tier not in promotion.tiers) or promotion.currency not in (None, self.order.currency):
            self.status[id(promotion)] = "not_eligible"
        else:
            self.status[id(promotion)] = "no_effect"
            return True
        return False

    def unit_price(self, line):
        total = sum(other.quantity for other in self.lines if other.sku == line.sku)
        reached = []
        for minimum, price in line.breaks:
            start = (minimum + 1) // 2 if self.order.tier == "trade" else minimum
            if total >= start:
                reached.append((minimum, price))
        return (max(reached)[1], True) if reached else (line.unit_price, False)

    def stage(self, name):
        return [promotion for promotion in self.usable if promotion.stage == name]

    def reaches_minimum(self, promotion, measured):
        if promotion.minimum is None or measured >= self.minor(promotion.minimum):
            return True
        self.status[id(promotion)] = "below_minimum"
        return False

    def record(self, promotion):
        self.status[id(promotion)] = "applied"
        self.used.append(promotion.id)

    def line_scope(self, promotion):
        return [
            index
            for index, line in enumerate(self.lines)
            if in_scope(line, promotion) and "clearance" not in line.tags and (promotion.allow_breaks or not self.from_break[index])
        ]

    def free_units(self, promotion, scope):
        free = sum(self.lines[index].quantity for index in scope) // promotion.group_size * promotion.free_units
        given = {}
        for index in sorted(scope, key=lambda index: self.unit_prices[index]):
            given[index] = min(free, self.lines[index].quantity)
            free -= given[index]
        return given

    def apply_line_stage(self):
        offers = []
        for promotion in self.stage("line"):
            scope = self.line_scope(promotion)
            if self.reaches_minimum(promotion, sum(self.gross[index] for index in scope)):
                free = self.free_units(promotion, scope) if promotion.kind == "multibuy" else {}
                offers.append((promotion, set(scope), free))
        gave = set()
        for index in range(len(self.lines)):
            mine = [(promotion, free) for promotion, scope, free in offers if index in scope]
            alternatives = [[offer for offer in mine if not offer[0].exclusive]]
            alternatives += [[offer] for offer in mine if offer[0].exclusive]
            results = [self.discount_line(index, alternative) for alternative in alternatives]
            best = max(results, key=lambda given: sum(amount for _, amount in given))
            self.left[index] -= sum(amount for _, amount in best)
            self.line_promotions[index] = tuple(promotion.id for promotion, _ in best)
            gave.update(id(promotion) for promotion, _ in best)
        for promotion in self.stage("line"):
            if id(promotion) in gave:
                self.record(promotion)

    def discount_line(self, index, offers):
        gross, quantity = self.gross[index], self.lines[index].quantity
        room, left, given = gross * 60 // 100, gross, []
        for promotion, free in offers:
            if promotion.kind == "percent":
                amount = percent_of(promotion.value, left)
            elif promotion.kind == "amount":
                amount = self.minor(promotion.value * quantity)
            else:
                amount = self.minor(self.unit_prices[index] * free[index])
            amount = min(amount, room)
            if amount > 0:
                room, left = room - amount, left - amount
                given.append((promotion, amount))
        return given

    def apply_order_stage(self):
        after_lines = list(self.left)
        self.after_lines = after_lines
        regular = [index for index, line in enumerate(self.lines) if "gift-card" not in line.tags]
        room = sum(self.gross[index] for index in regular) * 75 // 100
        room -= sum(self.gross[index] - after_lines[index] for index in regular)
        candidates = []
        for promotion in self.stage("order"):
            scope = [index for index, line in enumerate(self.lines) if in_scope(line, promotion)]
            if self.reaches_minimum(promotion, sum(after_lines[index] for index in scope)):
                candidates.append((promotion, scope))
        alone = [offer for offer in candidates if offer[0].exclusive and self.order_amount(*offer, room) > 0]
        for promotion, scope in alone[:1] or candidates:
            amount = self.order_amount(promotion, scope, room)
            if amount > 0:
                self.spread(amount, scope)
                room -= amount
                self.record(promotion)

    def order_amount(self, promotion, scope, room):
        base = sum(self.left[index] for index in scope)
        amount = percent_of(promotion.value, base) if promotion.kind == "percent" else self.minor(promotion.value)
        if promotion.max_discount is not None:
            amount = min(amount, self.minor(promotion.max_discount))
        return min(amount, base, room)

    def spread(self, amount, scope):
        base = sum(self.left[index] for index in scope)
        shares = {index: divmod(amount * self.left[index], base) for index in scope}
        missing = amount - sum(share for share, _ in shares.values())
        lucky = sorted(scope, key=lambda index: -shares[index][1])[:missing]
        for index in scope:
            self.left[index] -= shares[index][0] + (index in lucky)

    def apply_shipping_stage(self):
        shipped = any(line.quantity and "gift-card" not in line.tags for line in self.lines)
        charge = self.minor(self.order.shipping) if shipped else 0
        measured = sum(left for left, line in zip(self.left, self.lines) if "gift-card" not in line.tags)
        best, paid = None, 0
        for promotion in self.stage("shipping"):
            if self.reaches_minimum(promotion, measured):
                pays = charge if promotion.max_discount is None else min(charge, self.minor(promotion.max_discount))
                if pays > paid:
                    best, paid = promotion, pays
        if best:
            self.record(best)
        return charge, paid

    def code_statuses(self, promotions):
        result = {}
        for code in self.entered:
            found = [self.status[id(promotion)] for promotion in promotions if promotion.code is not None and normalise(promotion.code) == code]
            result[code] = max(found, key=STATUSES.index, default="unknown")
        return result

    def quote(self):
        self.apply_line_stage()
        self.apply_order_stage()
        shipping, shipping_discount = self.apply_shipping_stage()
        subtotal = sum(self.gross)
        total = sum(self.left) + shipping - shipping_discount
        rounding = (total + 2) // 5 * 5 - total if self.order.currency == "CHF" else 0
        return Quote(
            currency=self.order.currency,
            lines=tuple(
                LineQuote(line.sku, gross, gross - after, after - left, left, ids)
                for line, gross, after, left, ids in zip(self.lines, self.gross, self.after_lines, self.left, self.line_promotions)
            ),
            subtotal=subtotal,
            discount=subtotal - sum(self.left),
            shipping=shipping,
            shipping_discount=shipping_discount,
            rounding=rounding,
            total=total + rounding,
            promotions=tuple(self.used),
            codes=self.code_statuses(self.ranked),
        )


def price_order(order: Order, promotions: list[Promotion]) -> Quote:
    return Pricing(order, promotions).quote()
