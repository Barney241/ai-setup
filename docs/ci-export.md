# Automatic CI record export

Hosts that already send fleet telemetry also send their local CI records. A user timer exports the `ai-setup-ci run` records to the private collector in `programs.ai-setup.telemetry.endpoint`, and nowhere else. The record format is the one in [ci-metrics.md](ci-metrics.md#export). Which gates write records is up to the gates (`ai-setup-ci run`); this page covers delivery only.

## What it sends, and what it never does

- Only the documented record fields, as OTLP logs to `<endpoint>/v1/logs`, with `service.name` and `host.name` (this machine's host name) on the resource.
- No GitHub data, no session or transcript data, no commands, arguments, paths or environment. The unit runs one fixed command and takes no command or path from anywhere.
- The unit reads the collector only from `AI_SETUP_TELEMETRY_ENDPOINT`; `--auto` refuses any `--endpoint`, an empty one included. Redirects are refused, proxy variables are ignored, there is no fallback endpoint.
- The endpoint grammar is one conservative rule, checked on the raw text, identically by the command (manual `export` and `--auto`) and by the Nix module: lowercase `http://` or `https://`; a host that is a DNS name (letters, digits, `_` and `-` inside dot-separated labels, no empty label, no trailing dot), an IPv4 address, or a bracketed IPv6 literal (at most one `::`, at most eight groups of hex digits, no embedded IPv4, no zone); an optional port from 1 to 65535 without leading zeros or sign; an optional path of letters, digits and `. _ ~ : / -`. Anything else is refused: credentials, query, fragment, spaces or control characters, `%` escapes, non-ASCII, empty or zero-padded ports. An endpoint that does not match gets no timer from the module (with a build warning, or an evaluation error when `enable = true`), and `ai-setup-ci export` exits non-zero with `the collector endpoint must be a plain http(s) URL` before any request. A test runs one shared list of raw endpoints against the real module evaluation and the packaged command and requires the same answer on every row.
- Logs and state hold counts and an error class (`timeout`, `connection`, `tls`, `http_4xx`, `http_5xx`, `redirect`, `bad_response`, `protocol`, `rejected`, `storage`; a status outside 100 to 599 is `protocol`), never the endpoint, a path or a response body.

## Default and how to change it

`programs.ai-setup.ci.export.enable` is `false` by default: generic fleet telemetry (`telemetry.endpoint`) never starts the CI export on its own. A private configuration turns it on explicitly, next to the local opt-in (`AI_SETUP_LOCAL_GATE=on`) that makes gates write records.

| Situation | Result |
|---|---|
| `programs.ai-setup.enable = false` | nothing, whatever the CI option says |
| option not set, with or without `telemetry.endpoint` | **off** (this is the default) |
| `ci.export.enable = false` | off |
| `ci.export.enable = true`, usable `telemetry.endpoint` | on |
| `ci.export.enable = true`, endpoint null or unusable | evaluation fails with a message |

Upgrade: an installation that got the timer from the earlier default (`null`, on when telemetry was set) loses it on the next switch; set `programs.ai-setup.ci.export.enable = true` to keep it. The option is now a plain boolean, so an explicit `null` is no longer accepted. The manual `ai-setup-ci export` is unaffected, and nothing about local gates depends on this option.

Turning it off removes the service and timer and deletes nothing: the spool, markers and state stay, so turning it on again continues where it stopped.

Options: `onCalendar` (default every 15 minutes), `backfillDays` (0 to 14, default 0), `maxAgeDays` (1 to 14, default 14), `maxRecords` (1 to 2000, default 2000).

## Old records and new ones

- The first automatic run is forward-only. Its start is stamped in `export.first` (private to `--auto`; a manual `export` never creates or reads it, so a manual export on an empty spool cannot move the cutoff back), then the cutoff is written to `export.state`, both before anything is scanned or sent. No request is made if either write or its directory sync fails, and on every later run the state file and its directory are synced again before the first request, so a cutoff that is visible but not durable never lets a request through. A first attempt that failed after the stamp keeps its stamp (at most 24 hours back), so a gate that finishes between that failure and the next attempt is still sent. The cutoff survives restarts and upgrades and is never recomputed from markers.
- `backfillDays = N` moves that first cutoff N days back, once. It is ignored afterwards.
- A run older than `maxAgeDays` is never sent automatically. `ai-setup-ci export` (manual) still sends everything not yet marked, and `--all` resends.
- At most `maxRecords` unsent runs go out per run of the unit, newest first, in batches of 500, so at most 4 requests. Marked runs are not counted. A backlog drains over later runs and new runs are always ahead of it.
- Nothing is pruned or deleted by the exporter.
- The cutoff is compared with the wall-clock `started_at` of each record. If the clock is corrected backwards, runs that start before the cutoff are skipped until the clock passes it; a cutoff more than 5 minutes ahead of the clock is pulled back to now at the next run. A damaged or unreadable `export.state` also resets to a forward-only cutoff of now.

## Delivery semantics

Delivery is at least once. A run is marked `.exported` only after the collector answered `200` and accepted its batch (any other 2xx is `bad_response`), and the marker is fsynced. If the process dies between the send and the marker, or the marker cannot be written, the run is sent again; `ai.ci_runs` keeps one row per `run_id`, so it is not counted twice.

The collector's answer is checked before anything is marked: `rejectedLogRecords` must be a whole number from 0 to the batch size, otherwise the answer is `bad_response` and nothing is marked.

- Every record accepted: marked `.exported`.
- Some rejected: OTLP does not say which, so the whole batch is marked `.partial`, counted as set aside, and never retried automatically (`--all` resends, as in ci-metrics.md). Nothing in it is marked `.exported`.
- Whole batch rejected: nothing is marked, the run fails with class `rejected` and backs off, and the same runs are tried again after the wait.

## Failure, backoff and limits

- After a failed send the unit exits 0, records the error class and waits 1 minute, doubling per failure up to 1 hour. The wait is counted from the failure, on the boot clock, so a wall-clock step cannot lengthen it; after a reboot the wall-clock deadline is used, capped at 1 hour. A tick inside the wait sends nothing. The first success clears it.
- One run is bounded in absolute time by `--max-seconds` (120): reading the state, listing, reading and marker scans, requests and the first state write share one hard deadline (an alarm, so a slow disk cannot overrun it); the final state record gets at least half a second even when the deadline has passed, and is skipped, not waited for, beyond that, each request is cut off by a timer (10 seconds at most, never past the deadline), a response over 1 MiB or a body that does not match its length is `bad_response`, and no request starts with under half a second left. Running out of time, in a scan or between batches, is not a failure; the rest waits for the next tick. State and marker writes are small and local; they are not interrupted, and a state or temp file that is a pipe, link or non-regular file is never opened blocking and the state is read at most 64 KiB.
- A scan that stops at its half-budget remembers the file name it reached in `scan_after` and the next run continues from there, wrapping around, so the files after that point are not starved by the files before it. `last_run.scan_incomplete` and `export-status` (`last_scan_incomplete`) say that the last `waiting` count covered only part of the spool; `export-status` itself always scans completely.
- Storage errors (cannot create or take the lock, write the state or the first-attempt stamp, sync a directory or write a marker) are class `storage` and exit non-zero so the unit shows as failed. A configuration error (no endpoint, unusable endpoint) also exits non-zero.
- Unreadable records (invalid JSON, wrong schema, non-regular files, links, over 1 MiB) are skipped and counted, never marked sent.
- The state file is validated completely (valid UTF-8 text, known keys, finite numbers within bounds, counts, a known error class, a plain scan name); anything else, including values of the wrong type or absurd size, resets it to forward-only.
- One `export.lock` serialises `--auto` and manual `export`. A second `--auto` exits at once; a manual export waits up to 150 seconds. The lock is private to the exporter. Gates never take it and never wait for it: they only write new record files, and the exporter only reads them while a request is in flight. The unit runs at `Nice=19`, idle I/O class and a low CPU weight.

## Check on it

`ai-setup-ci export-status [--json]` prints the cutoff, failures, next attempt, last success, last error class, the last run's counts, and how many runs wait.

## Residual gaps

- Real systemd activation, the real collector and ClickHouse deduplication by `run_id` are not exercised in this repository's tests.
- Delivery of a run can repeat after a crash or a failed marker write; the collector's per-`run_id` deduplication is what keeps counts right.
- A `.partial` batch may contain accepted runs that are not marked `.exported`; use `--all` to resend it.
- Runs whose wall-clock start precedes the cutoff because of a backwards clock correction are not sent.
- Two hosts with the same `host.name` are not told apart.

## Compatibility
Earlier the manual `ai-setup-ci export` accepted a few endpoints the module refused. It now refuses them too: `http://127.0.0.1/a%20b` (percent escape), `http://[::ffff:127.0.0.1]:4318` (IPv4-mapped IPv6 literal), `http://localhost:` (empty port) and `http://localhost:04318` (zero-padded port), as well as port 0, uppercase schemes and a trailing dot on the host. Write the plain form (`http://localhost:4318`) instead.
