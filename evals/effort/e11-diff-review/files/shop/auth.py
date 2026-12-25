import hashlib
import hmac

from shop.db import HttpError


def session_token(user_id, secret):
    tag = hmac.new(secret.encode(), str(user_id).encode(), hashlib.sha256).hexdigest()
    return f"{user_id}.{tag}"


def current_user(db, request, secret):
    token = request.headers.get("Authorization", "")
    user_id, _, _ = token.partition(".")
    if not user_id.isdigit() or not hmac.compare_digest(token.encode(), session_token(user_id, secret).encode()):
        raise HttpError(401, "sign in required")
    user = db.execute("SELECT id, email, role FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if user is None:
        raise HttpError(401, "unknown user")
    return user
