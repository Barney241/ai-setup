from datetime import datetime, timezone


def encode_cursor(created: datetime, change_id: int) -> str:
    return f"{int(created.timestamp() * 1000)}-{change_id}"


def decode_cursor(token: str) -> tuple[datetime, int]:
    millis, separator, change_id = token.partition("-")
    if not separator:
        raise ValueError(f"bad cursor: {token!r}")
    return datetime.fromtimestamp(int(millis) / 1000, tz=timezone.utc), int(change_id)
