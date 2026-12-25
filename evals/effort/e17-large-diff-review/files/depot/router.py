import json
import re
from dataclasses import dataclass, field

from depot import (
    assets,
    audit,
    auth,
    availability,
    customers,
    deposits,
    exports,
    maintenance,
    pricing,
    reservations,
    statements,
    transfers,
    webhooks,
)
from depot.errors import HttpError


@dataclass
class App:
    db: object
    gateway: object = None


@dataclass
class Request:
    method: str
    path: str
    query: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    raw: bytes = b""

    @property
    def body(self):
        try:
            body = json.loads(self.raw or b"{}")
        except ValueError:
            raise HttpError(400, "the body is not JSON") from None
        if not isinstance(body, dict):
            raise HttpError(400, "the body must be an object")
        return body


ROUTES = [
    ("GET", r"/assets", assets.listing),
    ("GET", r"/assets/availability", availability.summary),
    ("GET", r"/assets/(\d+)/calendar", availability.calendar),
    ("POST", r"/assets/(\d+)/service", maintenance.send_to_service),
    ("POST", r"/assets/(\d+)/back", maintenance.back_from_service),
    ("GET", r"/customers", customers.listing),
    ("POST", r"/customers", customers.create),
    ("GET", r"/customers/(\d+)/statement", statements.monthly),
    ("POST", r"/admin/customers/(\d+)/discount", customers.set_discount),
    ("POST", r"/admin/customers/(\d+)/merge", customers.merge),
    ("GET", r"/reservations", reservations.listing),
    ("POST", r"/reservations/quote", pricing.preview),
    ("POST", r"/reservations", reservations.create),
    ("POST", r"/reservations/(\d+)/confirm", reservations.confirm),
    ("POST", r"/reservations/(\d+)/extend", reservations.extend),
    ("POST", r"/reservations/(\d+)/swap", reservations.swap),
    ("POST", r"/reservations/(\d+)/pickup", reservations.pickup),
    ("POST", r"/reservations/(\d+)/cancel", reservations.cancel),
    ("POST", r"/reservations/(\d+)/return", reservations.give_back),
    ("GET", r"/reservations/(\d+)/deposit", deposits.show),
    ("POST", r"/reservations/deposits/(\d+)/release", deposits.release),
    ("GET", r"/exports/customers", exports.customers),
    ("GET", r"/exports/reservations", exports.bookings),
    ("GET", r"/transfers", transfers.listing),
    ("POST", r"/transfers/assets/(\d+)", transfers.move),
    ("GET", r"/webhooks", webhooks.listing),
    ("POST", r"/webhooks", webhooks.register),
    ("POST", r"/webhooks/(\d+)/remove", webhooks.remove),
    ("GET", r"/audit", audit.listing),
]


def dispatch(app, request):
    try:
        if (request.method, request.path) == ("POST", "/gateway/callback"):
            return 200, deposits.on_callback(app, request)
        user = auth.current_user(app.db, request)
        auth.authorize(user, request.path)
        for method, pattern, handler in ROUTES:
            match = re.fullmatch(pattern, request.path)
            if match and method == request.method:
                return 200, handler(app, user, request, *map(int, match.groups()))
        raise HttpError(404, "not found")
    except HttpError as error:
        return error.status, {"error": error.message}
