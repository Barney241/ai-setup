# Tidewell

Back office of a small chain of craft shops. Standard library only.

```
python3 -m tidewell --data sample --today 2031-05-20 quote c-ada MUG-01=2 --coupon SPRING15
python3 -m unittest discover -s tests
```

Every command reads and writes one data directory. `sample/` is a trimmed copy of a real one; copy it before you run
commands that write. Each shop has its own data directory, and a new version is rolled out by replacing the code only.

| Area | Commands |
|---|---|
| Orders | `quote` `place` `order` `receipt` `invoice` `installments` `refund` |
| Money in | `charge` `payment-event` `gift-issue` `gift-show` `statement` |
| Customers | `loyalty` `plan` `plan-change` `risk` |
| Shop | `search` `facets` `markdown` `summary` `daily` `top` `payout` `export` |
| Partners | `feed` `handover` `marketplace` `affiliates` |

`order`, `charge`, `feed`, `marketplace` and `affiliates` print JSON for other programs. The rest is read by people.

- [Money rules](docs/money.md)
- [Data directory](docs/data-directory.md)
- [Partners](docs/partners.md)
