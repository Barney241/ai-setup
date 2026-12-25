from .cursor import encode_cursor
from .store import Change, Store

MAX_LIMIT = 100


def serialize(change: Change) -> dict:
    return {"id": change.id, "created": change.created.isoformat(), "summary": change.summary}


def list_changes_page(store: Store, before: str | None = None, after: str | None = None, limit: int = 20) -> dict:
    limit = max(1, min(int(limit), MAX_LIMIT))
    rows = store.list_changes(before=before, after=after, limit=limit)
    return {
        "items": [serialize(row) for row in rows],
        "start_cursor": encode_cursor(rows[0].created, rows[0].id) if rows else None,
        "end_cursor": encode_cursor(rows[-1].created, rows[-1].id) if rows else None,
    }
