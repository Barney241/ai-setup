# shop-chat

Chat widget backend for online stores.

- `admin/` is the API the store dashboard talks to (GraphQL schema and resolvers).
- `public/` serves the settings the embedded widget fetches on page load.
- `limits.py`, `partners.py` and `store.py` are shared.

Tests: `python -m unittest discover -s tests`
