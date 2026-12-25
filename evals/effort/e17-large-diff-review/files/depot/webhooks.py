import hashlib
import hmac
import json
import logging
import secrets
from datetime import timedelta

from depot import audit, clock, outbound
from depot.db import transaction
from depot.errors import HttpError

log = logging.getLogger(__name__)
EVENTS = {
    "reservation.held",
    "reservation.confirmed",
    "reservation.cancelled",
    "reservation.out",
    "reservation.returned",
}
ATTEMPTS = 6
BATCH = 20


def register(app, user, request):
    url = request.body.get("url")
    events = request.body.get("events")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise HttpError(400, "an https address is required")
    if not isinstance(events, list) or not events or not set(map(str, events)) <= EVENTS:
        raise HttpError(400, "unknown events")
    endpoint = {
        "tenant_id": user["tenant_id"],
        "url": url,
        "events": " ".join(sorted(set(events))),
        "signing_secret": secrets.token_hex(32),
        "created_at": clock.stamp(clock.now()),
    }
    with transaction(app.db):
        row = app.db.execute(
            "INSERT INTO webhook_endpoints (tenant_id, url, events, signing_secret, created_at)"
            " VALUES (:tenant_id, :url, :events, :signing_secret, :created_at) RETURNING id",
            endpoint,
        ).fetchone()
        audit.record(app.db, user, "webhook.register", {"id": row["id"], **endpoint})
    return {"id": row["id"], "signing_secret": endpoint["signing_secret"]}


def listing(app, user, request):
    rows = app.db.execute(
        "SELECT id, url, events, created_at FROM webhook_endpoints WHERE tenant_id = ? ORDER BY id",
        (user["tenant_id"],),
    )
    return {"items": [{**dict(row), "events": row["events"].split()} for row in rows]}


def remove(app, user, request, endpoint_id):
    with transaction(app.db):
        gone = app.db.execute(
            "DELETE FROM webhook_endpoints WHERE id = ? AND tenant_id = ?", (endpoint_id, user["tenant_id"])
        ).rowcount
        if not gone:
            raise HttpError(404, "no such webhook")
        audit.record(app.db, user, "webhook.remove", {"id": endpoint_id})
    return {"id": endpoint_id, "removed": True}


def enqueue(db, reservation, event):
    body = json.dumps(
        {
            "event": event,
            "reservation": {
                key: reservation[key] for key in ("id", "asset_id", "starts_at", "ends_at", "price_cents")
            },
            "at": clock.stamp(clock.now()),
        }
    )
    endpoints = db.execute(
        "SELECT id, events FROM webhook_endpoints WHERE tenant_id = ?", (reservation["tenant_id"],)
    ).fetchall()
    for endpoint in endpoints:
        if event in endpoint["events"].split():
            db.execute(
                "INSERT INTO webhook_deliveries (endpoint_id, event, body, next_at) VALUES (?, ?, ?, ?)",
                (endpoint["id"], event, body, clock.stamp(clock.now())),
            )


def _send(row):
    body = row["body"].encode()
    signature = hmac.new(row["signing_secret"].encode(), body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Depot-Delivery": str(row["id"]),
        "X-Depot-Signature": signature,
    }
    try:
        return 200 <= outbound.post(row["url"], body, headers) < 300
    except outbound.OutboundError as error:
        log.info("webhook delivery %s failed: %s", row["id"], error)
        return False


def deliver_due(app):
    now = clock.now()
    rows = app.db.execute(
        "SELECT webhook_deliveries.*, url, signing_secret FROM webhook_deliveries"
        " JOIN webhook_endpoints ON webhook_endpoints.id = webhook_deliveries.endpoint_id"
        " WHERE status = 'waiting' AND next_at <= ? ORDER BY next_at, webhook_deliveries.id LIMIT ?",
        (clock.stamp(now), BATCH),
    ).fetchall()
    for row in rows:
        attempts = row["attempts"] + 1
        if _send(row):
            status = "delivered"
        else:
            status = "failed" if attempts >= ATTEMPTS else "waiting"
        app.db.execute(
            "UPDATE webhook_deliveries SET status = ?, attempts = ?, next_at = ? WHERE id = ?",
            (status, attempts, clock.stamp(now + timedelta(minutes=2**attempts)), row["id"]),
        )
