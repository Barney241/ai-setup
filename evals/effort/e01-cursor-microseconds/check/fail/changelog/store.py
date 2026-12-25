from dataclasses import dataclass
from datetime import datetime

from .cursor import decode_cursor


@dataclass(frozen=True)
class Change:
    id: int
    created: datetime
    summary: str


def sort_key(change: Change) -> tuple[datetime, int]:
    return change.created, change.id


class Store:
    def __init__(self) -> None:
        self._rows: dict[int, Change] = {}

    def add(self, change_id: int, created: datetime, summary: str) -> Change:
        if created.tzinfo is None:
            raise ValueError("created must be timezone aware")
        change = Change(change_id, created, summary)
        self._rows[change_id] = change
        return change

    def list_changes(self, before: str | None = None, after: str | None = None, limit: int = 2) -> list[Change]:
        rows = sorted(self._rows.values(), key=sort_key, reverse=True)
        if after is not None:
            mark = decode_cursor(after)
            rows = [row for row in rows if sort_key(row) < mark]
        if before is not None:
            mark = decode_cursor(before)
            rows = [row for row in rows if sort_key(row) > mark and row.id != mark[1]]
            if after is None:
                return rows[-limit:]
        return rows[:limit]
