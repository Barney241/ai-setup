import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, email TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, name TEXT, price REAL, stock INTEGER, category TEXT);
CREATE TABLE IF NOT EXISTS carts (user_id INTEGER, product_id INTEGER, quantity INTEGER, price REAL);
CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, user_id INTEGER, total REAL, address TEXT);
"""


def connect(path=":memory:"):
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
