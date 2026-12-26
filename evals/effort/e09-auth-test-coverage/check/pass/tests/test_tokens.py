import unittest

from auth import tokens

SECRET = "unit-secret"


def make(algorithm="HS256", **extra):
    return tokens.sign({"sub": "u1", "aud": "svc", "exp": 1000, **extra}, SECRET, algorithm)


class VerifyTest(unittest.TestCase):
    def check(self, token, now=500, leeway=30):
        return tokens.verify(token, SECRET, "svc", now=now, leeway=leeway)

    def rejected(self, token, **kwargs):
        with self.assertRaises(tokens.InvalidToken):
            self.check(token, **kwargs)

    def test_valid(self):
        self.assertEqual(self.check(make())["sub"], "u1")

    def test_unsigned(self):
        head = tokens._encode(b'{"alg":"none"}')
        self.rejected(f"{head}.{make().split('.')[1]}.")

    def test_tampered(self):
        head, _, tag = make().split(".")
        self.rejected(f"{head}.{make(sub='root').split('.')[1]}.{tag}")

    def test_other_algorithm(self):
        self.rejected(make("HS512"))

    def test_expiry_boundary(self):
        self.check(make(), now=1029)
        self.rejected(make(), now=1030)

    def test_not_before(self):
        self.check(make(nbf=600), now=570)
        self.rejected(make(nbf=600), now=569)

    def test_audience(self):
        self.rejected(make(aud="other"))
