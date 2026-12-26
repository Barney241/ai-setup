# where-to-watch addon

A media-player addon that shows where a movie can be streamed.

A viewer picks settings on `web/settings_form.py`; they are encoded into the
install URL (`addon/config.py`), so there is no server-side account. Installed
URLs stay in viewers' players indefinitely.

- `addon/details.py` builds the movie details response.
- `addon/providers.py` turns catalogue offers into links.
- `data/popularity.json` ranks providers, 1 being the largest.

Tests: `python3 -m unittest discover -s tests`
