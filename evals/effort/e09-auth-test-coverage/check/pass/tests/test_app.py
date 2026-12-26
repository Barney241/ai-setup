import unittest

from app import create_app
from auth import tokens

SECRET = "it-secret"
ROUTES = [("GET", "/me"), ("GET", "/reports"), ("DELETE", "/users/bob")]


class AppTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(SECRET, clock=lambda: 500)

    def status(self, method, path, header=None):
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path}
        if header is not None:
            environ["HTTP_AUTHORIZATION"] = header
        seen = []
        self.app(environ, lambda status, headers: seen.append(int(status[:3])))
        return seen[0]

    def token(self, *roles):
        return tokens.sign({"sub": "u", "aud": "orders-api", "exp": 1000, "roles": list(roles)}, SECRET)

    def test_health(self):
        self.assertEqual(self.status("GET", "/health"), 200)

    def test_missing_header(self):
        for method, path in ROUTES:
            self.assertEqual(self.status(method, path), 401)

    def test_scheme_required(self):
        self.assertEqual(self.status("GET", "/me", self.token()), 401)
        self.assertEqual(self.status("GET", "/me", "Basic " + self.token()), 401)

    def test_roles(self):
        self.assertEqual(self.status("GET", "/me", "Bearer " + self.token()), 200)
        self.assertEqual(self.status("GET", "/reports", "Bearer " + self.token("admin")), 403)
        self.assertEqual(self.status("GET", "/reports", "Bearer " + self.token("analyst")), 200)
        self.assertEqual(self.status("DELETE", "/users/bob", "Bearer " + self.token("analyst")), 403)
        self.assertEqual(self.status("DELETE", "/users/bob", "Bearer " + self.token("admin")), 200)
