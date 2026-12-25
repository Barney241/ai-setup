from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class Line:
    sku: str
    category: str
    quantity: int
    unit_price: Decimal
    breaks: tuple[tuple[int, Decimal], ...] = ()
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Order:
    currency: str
    placed_at: datetime
    lines: tuple[Line, ...]
    tier: str = "retail"
    codes: tuple[str, ...] = ()
    shipping: Decimal = Decimal(0)


@dataclass(frozen=True)
class Promotion:
    id: str
    stage: str
    kind: str
    value: Decimal = Decimal(0)
    priority: int = 0
    exclusive: bool = False
    code: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    tiers: tuple[str, ...] = ()
    currency: str | None = None
    minimum: Decimal | None = None
    max_discount: Decimal | None = None
    categories: tuple[str, ...] = ()
    skus: tuple[str, ...] = ()
    exclude_skus: tuple[str, ...] = ()
    group_size: int = 0
    free_units: int = 0
    allow_breaks: bool = False


@dataclass(frozen=True)
class LineQuote:
    sku: str
    gross: int
    line_discount: int
    order_discount: int
    net: int
    promotions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Quote:
    currency: str
    lines: tuple[LineQuote, ...]
    subtotal: int
    discount: int
    shipping: int
    shipping_discount: int
    rounding: int
    total: int
    promotions: tuple[str, ...] = ()
    codes: dict[str, str] = field(default_factory=dict)
