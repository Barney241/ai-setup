# What CI must guarantee

1. Every package in `packages.json` has its tests run on every pipeline run.
2. Every package has static analysis run on it on every pipeline run.
3. `lint` and `typecheck` run over the whole repository on every run.
4. Both browser suites, `chromium` and `firefox`, run in full on every run.
5. Package tests and browser suites run against the `dist` build of the commit under test: the job either has a
   `build` step before them or downloads `dist` from a job it needs, directly or indirectly, that built and uploaded it.
6. A job that runs a package marked `db` declares the `postgres` service. Two `db` packages never run in the same job,
   because each one resets the whole schema.
7. Every job with steps starts with `checkout`, runs `setup` before anything that needs the toolchain, and runs
   `install` before anything that runs repository code.
8. Only `setup` and `install` may be cached, and the key names what decides the content: `{toolchain}` for `setup`,
   `{lockfile}` for `install`. Build and test results are never reused from a cache.
9. Every job runs on every pipeline run and every failure fails the pipeline: no `if`, `when`, `allow_failure` or
   `continue_on_error`.
10. `gate` is the only required status check, so every other job is in its `needs`, directly or indirectly.
