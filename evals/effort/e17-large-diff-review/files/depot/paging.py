from depot.errors import HttpError

SORTS = {"name": "name COLLATE NOCASE, id", "newest": "id DESC", "oldest": "id"}


def _number(request, name, default):
    try:
        return int(request.query.get(name, default))
    except ValueError:
        raise HttpError(400, f"{name} must be a number") from None


def window(request):
    size = min(max(_number(request, "size", 50), 1), 100)
    return size, max(_number(request, "offset", 0), 0)


def order(request, default="oldest"):
    name = request.query.get("sort", default)
    if name not in SORTS:
        raise HttpError(400, "unknown sort")
    return SORTS[name]


def cut(rows, size, offset):
    more = len(rows) > size
    return {"items": [dict(row) for row in rows[:size]], "next": offset + size if more else None}
