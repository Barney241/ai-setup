import json
import re
import time

from auth import middleware, tokens

PUBLIC = "public"
SIGNED_IN = "signed-in"
REASONS = {200: "OK", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found"}


def health(claims):
    return {"status": "ok"}


def me(claims):
    return {"user": claims.get("sub"), "roles": claims.get("roles", [])}


def reports(claims):
    return {"reports": ["daily-orders", "monthly-revenue"]}


def delete_user(claims, name):
    return {"deleted": name}


ROUTES = [
    ("GET", re.compile(r"/health"), PUBLIC, health),
    ("GET", re.compile(r"/me"), SIGNED_IN, me),
    ("GET", re.compile(r"/reports"), "analyst", reports),
    ("DELETE", re.compile(r"/users/([a-z0-9-]+)"), "admin", delete_user),
]


def create_app(secret, audience="orders-api", clock=time.time, leeway=tokens.LEEWAY):
    def handle(environ):
        for method, pattern, access, view in ROUTES:
            match = pattern.fullmatch(environ.get("PATH_INFO", ""))
            if match and environ.get("REQUEST_METHOD") == method:
                break
        else:
            return 404, {"error": "not found"}
        claims = None
        if access != PUBLIC:
            claims = middleware.authenticate(environ, secret, audience, clock(), leeway)
            if access != SIGNED_IN:
                middleware.require_role(claims, access)
        return 200, view(claims, *match.groups())

    def app(environ, start_response):
        try:
            status, payload = handle(environ)
        except middleware.AuthError as error:
            status, payload = error.status, {"error": str(error)}
        body = json.dumps(payload).encode()
        headers = [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
        start_response(f"{status} {REASONS[status]}", headers)
        return [body]

    return app
