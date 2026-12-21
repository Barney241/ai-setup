# Third-party notice

These skills started from [t3dotgg/tstack](https://github.com/t3dotgg/tstack)
at commit `11e37a74d0a6868c121cd0910ab2b3bd9873b92a` (2026-11-11), MIT
License, Copyright (c) 2026 Theo Browne. Its license text is in
[`LICENSES-tstack`](LICENSES-tstack).

Vendored from tstack and adapted: `full-send`, `full-stop`, `sol-loop`,
`council`, `file-pr`, `babysit-pr` (including `scripts/pr-wait`),
`modernize`, `leaving-pr-comments`, `catch-up`.

Selectively synced to `b4260d8` (2026-12-14): WIP on pushback, proof versus
kept tests, harness model names, `catch-up`.

To see what upstream changed since the last sync:

```bash
git clone https://github.com/t3dotgg/tstack /tmp/tstack
git -C /tmp/tstack diff b4260d887cf22bd26617cdf86847138577d46414 HEAD -- skills
```
