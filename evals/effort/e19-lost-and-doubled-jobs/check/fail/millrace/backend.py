import copy
import json
import os
from pathlib import Path


class MemoryBackend:
    """Key-value storage. Each call to put, delete or apply is all or nothing.

    The process can die between any two calls.
    """

    def __init__(self, data=None):
        self._data = copy.deepcopy(dict(data or {}))

    def get(self, key):
        return copy.deepcopy(self._data.get(key))

    def scan(self, prefix):
        return [(key, copy.deepcopy(self._data[key])) for key in sorted(self._data) if key.startswith(prefix)]

    def put(self, key, value):
        self._data[key] = copy.deepcopy(value)

    def delete(self, key):
        self._data.pop(key, None)

    def apply(self, changes):
        """Write several changes at once: ("put", key, value) or ("delete", key)."""
        data = dict(self._data)
        for change in changes:
            merge(data, copy.deepcopy(change))
        self._data = data

    def snapshot(self):
        return copy.deepcopy(self._data)


class FileBackend(MemoryBackend):
    """The same storage kept in an append-only journal, one line per call."""

    def __init__(self, path):
        self._path = Path(path)
        super().__init__(self._replay())
        self._compact()
        self._journal = self._path.open("a", encoding="utf-8")

    def put(self, key, value):
        self._append([("put", key, value)])
        super().put(key, value)

    def delete(self, key):
        self._append([("delete", key)])
        super().delete(key)

    def apply(self, changes):
        changes = list(changes)
        self._append(changes)
        super().apply(changes)

    def close(self):
        self._journal.close()

    def _append(self, changes):
        self._journal.write(json.dumps(changes, separators=(",", ":")) + "\n")
        self._journal.flush()
        os.fsync(self._journal.fileno())

    def _replay(self):
        data = {}
        if not self._path.exists():
            return data
        for line in self._path.read_text(encoding="utf-8").splitlines(keepends=True):
            if not line.endswith("\n"):
                break
            for change in json.loads(line):
                merge(data, change)
        return data

    def _compact(self):
        fresh = self._path.with_name(self._path.name + ".new")
        with fresh.open("w", encoding="utf-8") as out:
            for key in sorted(self._data):
                out.write(json.dumps([("put", key, self._data[key])], separators=(",", ":")) + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(fresh, self._path)


def merge(data, change):
    action, key, *value = change
    if action == "put":
        data[key] = value[0]
    elif action == "delete":
        data.pop(key, None)
    else:
        raise ValueError(f"unknown change {action!r}")
