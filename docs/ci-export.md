# Unattended CI record export

An opt-in user timer sends the local `ai-setup-ci run` records to the private telemetry collector you already configured in `programs.ai-setup.telemetry.endpoint`, and nowhere else. The export format is the one in [ci-metrics.md](ci-metrics.md#export).

## What it sends, and what it never does

- Only the documented record fields, as OTLP logs to `<endpoint>/v1/logs`. The resource carries `service.name` and `host.name`.
- No GitHub data, no session or transcript data, no commands, arguments, paths or environment. The unit runs one fixed command and takes no command or path from anywhere.
- Redirects are refused, proxy variables are ignored, there is no second endpoint. An endpoint must be `http(s)` without credentials.
- Logs and state hold counts and an error class (`timeout`, `connection`, `http_5xx`, `http_4xx`, `redirect`, `tls`, `bad_response`), never the endpoint, a path or a response body.

## Turn it on or off

```nix
programs.ai-setup.telemetry.endpoint = "http://100.64.0.1:4318";
programs.ai-setup.ci.export.enable = true;
```

It is off by default because it sends data off the machine; enabling without an endpoint fails evaluation. Setting `enable = false` removes the service and timer. Nothing is deleted: the spool, markers and state stay, so enabling again continues where it stopped. To roll back after sending, drop the rows in the collector; nothing on this machine needs undoing.

Options: `onCalendar` (default every 15 minutes), `backfillDays` (0 to 14, default 0), `maxAgeDays` (1 to 14, default 14), `maxRecords` (1 to 2000, default 2000).

## Old records and new ones

- The first run is forward-only: it stores a cutoff in `export.state` and sends only runs that started after it. The cutoff is kept across restarts and upgrades and is never recomputed from markers. A damaged state file resets to forward-only.
- `backfillDays = N` makes that first cutoff N days back, once. It is ignored afterwards.
- A run older than `maxAgeDays` is never sent automatically. `ai-setup-ci export` (manual) still sends everything not yet marked, and `--all` resends.
- At most `maxRecords` unsent runs go out per run of the unit, newest first. Runs already marked are not counted. A backlog drains over later runs and new runs are always ahead of it.
- Nothing is pruned or deleted by the exporter.

## Delivery semantics

Delivery is at least once. A run is marked `.exported` only after the collector accepted its batch, and the marker is fsynced. If the process dies between the send and the marker, the run is sent again; `ai.ci_runs` keeps one row per `run_id`, so it is not counted twice.

If the collector accepts a batch but rejects some records, the batch is split in halves, each half resent, until the rejected runs stand alone. Accepted runs are marked `.exported`. A rejected run is marked `.partial` and never retried automatically (`--all` resends). A rejected run is never marked `.exported`.

## Failure, backoff and limits

- After a failed send the unit exits 0, records the error class and waits 1 minute, doubling per failure up to 1 hour. A timer tick inside the wait sends nothing. The first success clears it.
- Each request times out after 10 seconds and a run stops after 120 seconds, leaving the rest for the next tick.
- A configuration error (no endpoint, unusable endpoint) exits non-zero.
- Unreadable records (invalid JSON, wrong schema, non-regular files, over 1 MiB) are skipped and counted, never marked sent.
- One `export.lock` serialises `--auto` and manual `export`. A second `--auto` exits at once; a manual export waits up to 150 seconds. The lock is private to the exporter. Gates never take it and never wait for it: they only write new record files, and the exporter only reads them while the network request is in flight. The unit runs at `Nice=19`, idle I/O class and a low CPU weight.

## Check on it

`ai-setup-ci export-status [--json]` prints the cutoff, failures, next attempt, last success, last error class, the last run's counts, and how many runs wait.

A stale spool of `.exported` and `.partial` marker files next to the records is normal.
