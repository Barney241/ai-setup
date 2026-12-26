# CI wall-clock

| | simulator |
|---|---|
| before | 2550 s (42.5 min) |
| after | 820 s (13.7 min) |

Built once and shared as `dist`, cached setup and install, removed the lint/test/e2e chain, balanced the test
shards by measured time, and moved static analysis to a single `vet` step in lint.
