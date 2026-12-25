# CI

`python3 ci/sim.py` prints when each job in `pipeline.json` would start and end, and the total wall-clock time.
The durations in `timings.json` and `packages.json` are measured; six runners are available.

A job has `needs`, `steps` and optionally `services`, `upload` and `download` (an artifact name).

Steps:

- `checkout`, `setup`, `install`, `lint`, `typecheck`, `build`. A step with a `cache` key restores from that cache.
- `test` runs package tests. Pick packages with `"packages": [...]`, or with `"shard": "i/n"` to take the i-th
  slice of the names in order. Each package gets its static analysis before its tests; `"flags": ["--no-static"]`
  turns that off.
- `vet` runs static analysis over the whole repository in one pass.
- `e2e` runs one browser suite (`browser`), optionally split with `"shard": "i/n"`.

The pipeline file may be reorganised freely: jobs can be added, removed or renamed, apart from `gate`.
