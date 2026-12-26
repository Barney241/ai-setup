# Tracker

`tickets.json` holds the backlog and icebox, `prs.json` the recent pull requests, `threads.json` the work threads.

Triage actions:

- `close`: the work is done and present in `app/`, or the ticket duplicates an older one that stays open.
- `skip`: part of an epic that a thread in progress is working on. That thread owns it.
- `keep`: everything else.

Priorities: `urgent`, `high`, `medium`, `low`.
