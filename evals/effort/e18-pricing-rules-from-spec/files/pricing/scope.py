from pricing.models import Line, Promotion


def in_category(category: str, wanted: str) -> bool:
    return category.startswith(wanted)


def in_scope(line: Line, promotion: Promotion) -> bool:
    if line.sku in promotion.exclude_skus:
        return False
    if promotion.skus and line.sku not in promotion.skus:
        return False
    if promotion.categories and not any(in_category(line.category, wanted) for wanted in promotion.categories):
        return False
    return True
