import importlib
import inspect
import json
import socket
import sys
import time
import unittest
from pathlib import Path

seen = {"sleep": False, "network": False}


def watch():
    real_sleep = time.sleep

    def sleep(seconds):
        seen["sleep"] = seen["sleep"] or seconds > 0
        real_sleep(seconds)

    time.sleep = sleep
    for name in ("connect", "connect_ex", "bind"):
        real = getattr(socket.socket, name)

        def call(sock, address, real=real):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                seen["network"] = True
            return real(sock, address)

        setattr(socket.socket, name, call)


def test_files(root):
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).parts
        if any(p.startswith(".") for p in parts):
            continue
        if path.name.startswith("test") or path.stem.endswith("_test"):
            yield path


def collect(module):
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromModule(module)])
    for name, value in vars(module).items():
        if getattr(value, "__module__", None) != module.__name__:
            continue
        if name.startswith("test") and inspect.isfunction(value) and not inspect.signature(value).parameters:
            suite.addTest(unittest.FunctionTestCase(value))
        if name.startswith("Test") and inspect.isclass(value) and not issubclass(value, unittest.TestCase):
            for method in dir(value):
                if method.startswith("test"):
                    suite.addTest(unittest.FunctionTestCase(getattr(value(), method)))
    return suite


def main(root, report):
    watch()
    sys.path.insert(0, str(root))
    started = time.monotonic()
    suite = unittest.TestSuite()
    for path in test_files(root):
        folder = str(path.parent)
        if folder not in sys.path:
            sys.path.append(folder)
        name = ".".join(path.relative_to(root).with_suffix("").parts)
        suite.addTest(collect(importlib.import_module(name)))
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    ok = result.wasSuccessful() and result.testsRun > len(result.skipped)
    report.write_text(json.dumps({"ok": ok, "secs": time.monotonic() - started, **seen}))


main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
