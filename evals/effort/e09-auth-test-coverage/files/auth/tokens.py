import base64
import hashlib
import hmac
import json
import time

ALGORITHM = "HS256"
DIGESTS = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}
LEEWAY = 30


class InvalidToken(Exception):
    pass


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(message, secret, algorithm):
    return _encode(hmac.new(secret.encode(), message.encode("ascii"), DIGESTS[algorithm]).digest())


def sign(claims, secret, algorithm=ALGORITHM):
    header = _encode(json.dumps({"alg": algorithm, "typ": "JWT"}).encode())
    body = _encode(json.dumps(claims).encode())
    message = f"{header}.{body}"
    return f"{message}.{_signature(message, secret, algorithm)}"


def verify(token, secret, audience, now=None, leeway=LEEWAY):
    try:
        head, body, tag = token.split(".")
        header = json.loads(_decode(head))
        if header.get("alg") != ALGORITHM:
            raise InvalidToken("unexpected algorithm")
        expected = _signature(f"{head}.{body}", secret, ALGORITHM)
        if not hmac.compare_digest(expected.encode(), tag.encode()):
            raise InvalidToken("bad signature")
        claims = json.loads(_decode(body))
        expires = claims["exp"]
        starts = claims.get("nbf", 0)
        if not isinstance(expires, (int, float)) or not isinstance(starts, (int, float)):
            raise InvalidToken("malformed token")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise InvalidToken("malformed token") from error
    now = time.time() if now is None else now
    if now >= expires + leeway:
        raise InvalidToken("expired")
    if now < starts - leeway:
        raise InvalidToken("not yet valid")
    if claims.get("aud") != audience:
        raise InvalidToken("wrong audience")
    return claims
