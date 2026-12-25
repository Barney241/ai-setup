PAGE_SIZE = 25


def paginate(items, page):
    start = (max(page, 1) - 1) * PAGE_SIZE
    return {"items": items[start : start + PAGE_SIZE], "page": max(page, 1), "total": len(items)}
