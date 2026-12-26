from pricing.models import Line, Promotion


def in_category(category: str, wanted: str) -> bool:
    return category == wanted or category.startswith(wanted + "/")


def in_scope(line: Line, promotion: Promotion) -> bool:
    if "gift-card" in line.tags or line.sku in promotion.exclude_skus:
        return False
    if not promotion.skus and not promotion.categories:
        return True
    return line.sku in promotion.skus or any(in_category(line.category, wanted) for wanted in promotion.categories)
