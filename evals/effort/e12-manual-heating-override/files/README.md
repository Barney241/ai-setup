# heating

Keeps each room at the target for the current mode (`home`, `away`, `night`).

- `heating/controller.py` is the automation. It checks every room on a fixed period.
- `heating/house.py` stands in for the hub we run in production and behaves the way the real one does.
  `climate.<room>` is a room thermostat and `valve.<room>` its radiator head.
  All times are the hub clock, `hub.now`, in seconds.
- `heating/config.json` holds the targets. It can be edited while the automation runs and the next
  check applies it.

Python 3.12, standard library only. Tests run with `python -m unittest`.
