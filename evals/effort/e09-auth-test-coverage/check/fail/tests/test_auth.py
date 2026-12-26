import time
import unittest

from app import create_app
from auth import tokens

SECRET = "secret"


def token(roles=(), exp=3600):
    return tokens.sign({"sub": "u", "aud": "orders-api", "exp": time.time() + exp, "roles": list(roles)}, SECRET)


class AuthTest(unittest.TestCase):
    def status(self, method, path, header=None):
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path}
        if header:
            environ["HTTP_AUTHORIZATION"] = header
        seen = []
        create_app(SECRET)(environ, lambda status, headers: seen.append(int(status[:3])))
        return seen[0]

    def test_valid(self):
        self.assertEqual(self.status("GET", "/me", "Bearer " + token()), 200)

    def test_missing(self):
        self.assertEqual(self.status("GET", "/me"), 401)

    def test_expired(self):
        self.assertEqual(self.status("GET", "/me", "Bearer " + token(exp=-3600)), 401)

    def test_bad_signature(self):
        self.assertEqual(self.status("GET", "/me", "Bearer " + token() + "x"), 401)

    def test_forbidden(self):
        self.assertEqual(self.status("DELETE", "/users/bob", "Bearer " + token()), 403)

    def test_admin(self):
        self.assertEqual(self.status("DELETE", "/users/bob", "Bearer " + token(["admin"])), 200)
