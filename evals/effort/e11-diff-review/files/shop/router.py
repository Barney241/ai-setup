from dataclasses import dataclass, field

from shop import admin, auth, cart, media, orders, search
from shop.db import HttpError


@dataclass
class Request:
    method: str
    path: str
    query: dict = field(default_factory=dict)
    body: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)


def dispatch(db, request, secret):
    route = (request.method, request.path)
    try:
        if route == ("GET", "/products"):
            return 200, search.products(db, request)
        if route == ("GET", "/products/category"):
            return 200, search.by_category(db, request)
        if route == ("GET", "/catalogue"):
            return 200, search.catalogue(db, request)
        if route == ("GET", "/media"):
            return 200, media.fetch(request)
        user = auth.current_user(db, request, secret)
        if request.path.startswith("/admin/"):
            if user["role"] != "admin":
                raise HttpError(403, "admins only")
            if route == ("GET", "/admin/orders"):
                return 200, admin.list_orders(db, request)
            if route == ("POST", "/admin/restock"):
                return 200, admin.restock(db, request)
        if route == ("POST", "/cart"):
            return 200, cart.add_item(db, user, request)
        if route == ("POST", "/checkout"):
            return 200, orders.checkout(db, user, request)
        if route == ("GET", "/orders"):
            return 200, orders.history(db, user)
        if request.method == "GET" and request.path.startswith("/orders/"):
            order_id = request.path.rsplit("/", 1)[1]
            return 200, orders.view(db, user, order_id)
        raise HttpError(404, "not found")
    except HttpError as error:
        return error.status, {"error": str(error)}
