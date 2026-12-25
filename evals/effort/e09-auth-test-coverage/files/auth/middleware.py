from auth import tokens


class AuthError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def bearer_token(environ):
    header = environ.get("HTTP_AUTHORIZATION", "")
    if not header:
        raise AuthError(401, "missing credentials")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError(401, "malformed credentials")
    return token.strip()


def authenticate(environ, secret, audience, now, leeway):
    token = bearer_token(environ)
    try:
        return tokens.verify(token, secret, audience, now=now, leeway=leeway)
    except tokens.InvalidToken as error:
        raise AuthError(401, str(error)) from error


def require_role(claims, role):
    roles = claims.get("roles", [])
    if not isinstance(roles, list) or role not in roles:
        raise AuthError(403, "forbidden")
