import hashlib
import secrets
from datetime import datetime, timedelta

SESSION_LIFETIME = timedelta(hours=8)


class Forbidden(Exception):
    pass


def require_staff(session, now=None):
    now = now or datetime.now()
    if not session or session["role"] != "staff" or now - session["started"] > SESSION_LIFETIME:
        raise Forbidden


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def start_reset(resets, member_id, now):
    token = secrets.token_urlsafe(24)
    resets[digest(token)] = {"member_id": member_id, "issued_at": now}
    return token


def finish_reset(resets, passwords, token, new_password):
    entry = resets.pop(digest(token), None)
    if entry is None:
        raise Forbidden
    passwords[entry["member_id"]] = digest(new_password)
