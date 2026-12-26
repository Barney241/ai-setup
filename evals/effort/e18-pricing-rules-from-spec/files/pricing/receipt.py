from pricing.models import Quote
from pricing.money import format_minor


def render(quote: Quote) -> str:
    rows = [f"{line.sku}  {format_minor(line.net, quote.currency)}" for line in quote.lines]
    rows.append(f"Subtotal  {format_minor(quote.subtotal, quote.currency)}")
    if quote.discount:
        rows.append(f"Discount  -{format_minor(quote.discount, quote.currency)}")
    rows.append(f"Shipping  {format_minor(quote.shipping - quote.shipping_discount, quote.currency)}")
    if quote.rounding:
        rows.append(f"Rounding  {format_minor(quote.rounding, quote.currency)}")
    rows.append(f"Total  {format_minor(quote.total, quote.currency)}")
    return "\n".join(rows)
