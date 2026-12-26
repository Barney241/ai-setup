import hashlib
import json
import unittest
from datetime import timedelta

from depot import clock, db
from depot.cache import shared
from depot.router import App, Request, dispatch


class FakeGateway:
    def __init__(self):
        self.holds = {}
        self.captured = []
        self.released = []

    def hold(self, card_token, amount_cents, key):
        return self.holds.setdefault(key, f"hold-{len(self.holds) + 1}")

    def capture(self, hold_id, amount_cents, key=None):
        self.captured.append((hold_id, amount_cents))

    def release(self, hold_id):
        self.released.append(hold_id)

    def verify(self, raw, signature):
        return signature == "good"


class DepotCase(unittest.TestCase):
    deposit_cents = 0

    def setUp(self):
        shared.clear()
        self.gateway = FakeGateway()
        self.db = db.connect()
        self.addCleanup(self.db.close)
        db.migrate(self.db)
        self.app = App(self.db, self.gateway)
        self.tenant = self.insert("tenants", name="Quarry Lane Hire", zone="UTC")
        self.depot = self.insert("depots", tenant_id=self.tenant, name="North")
        self.tariff = self.insert(
            "tariffs",
            tenant_id=self.tenant,
            hour_cents=1200,
            day_cents=6000,
            late_hour_cents=2000,
            deposit_cents=self.deposit_cents,
        )
        self.asset = self.add_asset("Boom lift 1")
        self.customer = self.insert(
            "customers", tenant_id=self.tenant, name="Ada Ferrow", email="ada@example.test", card_token="card-1"
        )
        self.clerk = self.sign_in("clerk")
        self.manager = self.sign_in("manager")

    def insert(self, table, **values):
        names, marks = ", ".join(values), ", ".join("?" * len(values))
        return self.db.execute(
            f"INSERT INTO {table} ({names}) VALUES ({marks}) RETURNING id", tuple(values.values())
        ).fetchone()["id"]

    def add_asset(self, name, category="lifts"):
        return self.insert(
            "assets",
            tenant_id=self.tenant,
            depot_id=self.depot,
            tariff_id=self.tariff,
            category=category,
            name=name,
        )

    def sign_in(self, role):
        user = self.insert(
            "users", tenant_id=self.tenant, email=f"{role}@example.test", password_hash="x", role=role
        )
        self.db.execute(
            "INSERT INTO sessions VALUES (?, ?, ?)",
            (hashlib.sha256(role.encode()).hexdigest(), user, clock.stamp(clock.now() + timedelta(days=1))),
        )
        return role

    def call(self, method, path, body=None, token="clerk", headers=None, **query):
        raw = json.dumps(body).encode() if body is not None else b""
        headers = {"authorization": f"Bearer {token}", **(headers or {})}
        return dispatch(self.app, Request(method, path, query, headers, raw))

    def book(self, starts_at="2031-05-05T08:00:00Z", ends_at="2031-05-05T12:00:00Z", **extra):
        body = {
            "asset_id": self.asset,
            "customer_id": self.customer,
            "starts_at": starts_at,
            "ends_at": ends_at,
            **extra,
        }
        return self.call("POST", "/reservations", body)
