# millrace

A small job queue. One server process owns the store and runs `Queue`; workers on
other hosts call it and run the handlers.

```python
queue = Queue(FileBackend("queue.journal"), SystemClock(), Config())
queue.enqueue("send-digest", {"ref": 4411}, delay=20, unique="digest-4411")
worker = Worker(queue, "mill-1", {"send-digest": handler}, SystemClock())
while True:
    worker.step() or time.sleep(1)
```

The server calls `queue.tick()` about once a second.

## What it promises

- A job ends as `done`, `dead` or `cancelled`. It is never forgotten, also not when
  the server is down for a while or dies between two writes.
- A job starts again only when the run before it failed, was handed back, or lost
  its lease because the worker was silent for `lease_seconds`. After a server crash
  the run whose outcome was not stored yet may be repeated. A job that is `done`
  never starts again.
- Only the current holder may renew, complete, fail or release a job. Anyone else
  gets `LeaseLost` and changes nothing. `Worker.step()` returns `"lost"` for that.
- Every start counts as an attempt, however it ends, except when the handler hands
  the job back. After `max_attempts` the job is `dead`. `retry_dead()` is for
  operators and gives a full new set.
- `RetryAfter(30)` waits 30 seconds, then the job is due.
- A `unique` key is taken until its job has finished, and free after that.

## Hosts

- The server restarts on every deploy. Workers keep running through that.
- Host clocks are not in sync. Most are within a second of the server, but we have
  seen minutes, and once hours after a bad boot. Stored times are the server's.
- A worker is named after its host, so it has the same name after a restart, even
  if the old process is still finishing something.

## Used by other services

`Queue(backend, clock, config)`, `enqueue`, `get`, `tick`, `cancel`, `retry_dead`,
`pause`, `resume`, `purge`, `stats`; `Worker(queue, name, handlers, clock)` and
`step`; in handlers `job_id`, `payload`, `attempt`, `heartbeat()`, `RetryAfter` and
`HandBack`; `ManualClock`, `Config`; `MemoryBackend(data)`, `FileBackend(path)` and
their methods. The fields of a job and the states are read too.

## Files

`ops/server.log` is a piece of the production log. `ops/store.json` is a copy of the
production store: `data` is what `MemoryBackend(data)` takes, `taken_at` is the
server time of the copy. Production runs with `Config(limits={"render-map": 2})`.

Tests: `python3 -m unittest`
