# orders-api

A small WSGI service with bearer token auth.

- `app.py` builds the application: `create_app(secret, audience, clock, leeway)`.
- `auth/tokens.py` signs and verifies tokens.
- `auth/middleware.py` reads credentials and checks roles.

Python 3.12, standard library only. Tests run with `python -m unittest`.
