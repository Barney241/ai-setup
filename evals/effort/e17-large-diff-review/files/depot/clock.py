from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from depot.errors import HttpError


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(text):
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise HttpError(400, "not a valid time") from None
    if moment.tzinfo is None:
        raise HttpError(400, "the time needs an offset")
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def parse_day(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise HttpError(400, "not a valid day") from None


def day_bounds(day, zone):
    midnight = datetime.combine(day, time(), ZoneInfo(zone))
    following = datetime.combine(day + timedelta(days=1), time(), ZoneInfo(zone))
    return stamp(midnight), stamp(following)
