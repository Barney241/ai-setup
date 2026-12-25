# changelog

A small in-memory change feed with cursor pagination, newest change first.

- `after=<cursor>` returns the changes that follow the cursor in the feed (older ones).
- `before=<cursor>` returns the changes that precede it (newer ones).

Sync clients keep the last cursor they saw and send it back on their next poll, which can be days later.

Run the tests with `python -m unittest discover -s tests -t .`
