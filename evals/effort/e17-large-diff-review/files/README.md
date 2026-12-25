# depot

Back office for equipment rental companies. One process serves many tenants (rental companies) from one SQLite
database. Every worker thread has its own `App` and connection. Python 3.12, standard library only. Tests run with `python -m unittest`.

Requests enter through `depot/router.py`. It finds the signed-in user, checks the role for the path and calls the
handler. Background work is listed in `depot/jobs.py` and started by `depot/scheduler.py`.

## Conventions

- Money is in whole cents.
- Times are stored in UTC. A day or a month always means one in the time zone of the tenant.
- Schema changes are numbered files in `depot/migrations`. A released file is never edited.

## Main routes

| Route | What it does |
|---|---|
| `GET /assets` | list equipment |
| `POST /assets/<id>/service` | send equipment to the workshop |
| `GET /assets/availability?category=&day=` | what is free on a day |
| `GET /assets/<id>/calendar` | bookings of one asset in the next 30 days |
| `GET /customers`, `POST /customers` | list, search (`q`), sort and add customers |
| `GET /customers/<id>/statement?month=2031-05` | invoices, payments and damages of one month |
| `POST /admin/customers/<id>/discount`, `/merge` | set a discount, fold in a duplicate |
| `GET /reservations` | list bookings by start day and status |
| `POST /reservations/quote` | price and deposit without booking |
| `POST /reservations` | hold equipment for 30 minutes and take the deposit |
| `POST /reservations/<id>/confirm`, `/extend`, `/swap` | keep a hold, make it longer, move it to another asset |
| `POST /reservations/<id>/pickup`, `/return`, `/cancel` | move a booking along |
| `POST /reservations/deposits/<id>/release` | give a deposit back by hand |
| `GET /exports/customers`, `GET /exports/reservations` | CSV files |
| `GET /transfers`, `POST /transfers/assets/<id>` | move equipment between depots |
| `GET /webhooks`, `POST /webhooks`, `POST /webhooks/<id>/remove` | tell other systems about bookings |
| `GET /audit` | who did what |

## Prices

Rent is billed per started quarter hour, at a quarter of the hour rate, and never costs more than the day rate per day.
A customer discount lowers the hour and day rates. Late returns cost the late rate for every started hour.

## Deposits

The tariff sets the deposit. It is held on the card when equipment is booked. A return with `damage_cents` takes that
amount from the hold, and the rest is given back. The gateway confirms what it really took on `/gateway/callback`, and
that amount shows on the statement.
