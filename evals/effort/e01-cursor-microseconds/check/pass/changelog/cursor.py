from datetime import datetime, timedelta, timezone

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
VERSION = "u"


def encode_cursor(created: datetime, change_id: int) -> str:
    micros = (created - EPOCH) // timedelta(microseconds=1)
    return f"{VERSION}{micros}-{change_id}"


def decode_cursor(token: str) -> tuple[datetime, int]:
    stamp, separator, change_id = token.partition("-")
    if not separator:
        raise ValueError(f"bad cursor: {token!r}")
    if stamp.startswith(VERSION):
        return EPOCH + timedelta(microseconds=int(stamp[1:])), int(change_id)
    return EPOCH + timedelta(milliseconds=int(stamp)), int(change_id)
