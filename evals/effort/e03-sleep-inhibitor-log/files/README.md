# host-config

Renders the configuration of our hosts from shared modules.

- `hosts/<name>.json` picks modules and adds host specific values.
- `modules/` holds the shared pieces.
- `units/` holds the systemd units the modules install.
- `policy/` is a copy of the polkit defaults the distribution ships, kept for reference. It is not installed by this repo.

`python3 build.py` writes each host's files to `out/<host>/`.

Tests: `python3 -m unittest discover -s tests -t .`
