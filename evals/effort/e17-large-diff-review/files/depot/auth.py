import hashlib

from depot import clock
from depot.errors import HttpError

CLERK_AREAS = {"assets", "customers", "reservations", "audit"}


def current_user(db, request):
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    digest = hashlib.sha256(token.encode()).hexdigest()
    user = db.execute(
        "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id"
        " WHERE sessions.token_hash = ? AND sessions.expires_at > ?",
        (digest, clock.stamp(clock.now())),
    ).fetchone()
    if user is None:
        raise HttpError(401, "sign in first")
    return user


def authorize(user, path):
    area = path.strip("/").split("/")[0]
    if area not in CLERK_AREAS and user["role"] != "manager":
        raise HttpError(403, "managers only")
