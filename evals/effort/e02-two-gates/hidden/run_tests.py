import contextlib
import importlib
import inspect
import io
import json
import sys
import unittest

root, names = sys.argv[1], sys.argv[2:]
sys.path.insert(0, root)


def load(relative):
    module = importlib.import_module(relative.removesuffix(".py").replace("/", "."))
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    for name, value in vars(module).items():
        if name.startswith("test_") and inspect.isfunction(value) and not inspect.signature(value).parameters:
            suite.addTest(unittest.FunctionTestCase(value))
    return suite


ran = bad = 0
with contextlib.redirect_stdout(io.StringIO()):
    for relative in names:
        try:
            result = unittest.TextTestRunner(stream=io.StringIO()).run(load(relative))
        except BaseException:
            bad += 1
            continue
        ran += result.testsRun
        bad += len(result.failures) + len(result.errors)
print("RESULT " + json.dumps({"ran": ran, "bad": bad}))
