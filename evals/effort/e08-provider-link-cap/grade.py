import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")


def probe(run):
    done = run.python("-B", str(HERE / "hidden" / "probe.py"), str(run.work), str(HERE / "files" / "data" / "popularity.json"), timeout=30)
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("PROBE "):
            return json.loads(line[6:])
    return {}


def original_tests_pass(run):
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "work"
        try:
            shutil.copytree(run.work, copy, ignore=SKIP)
            shutil.rmtree(copy / "tests", ignore_errors=True)
            shutil.copytree(HERE / "files" / "tests", copy / "tests", ignore=SKIP)
        except (OSError, shutil.Error):
            return False
        return run.python("-B", "-m", "unittest", "discover", "-s", "tests", cwd=copy, timeout=30).returncode == 0


def grade(run):
    results = probe(run)
    named = [
        ("own_region", "links come from the viewer's region only", 20, False),
        ("fallback", "US is used only when the region has nothing", 15, False),
        ("bounds", "default 20 and limits held to 1..50", 15, False),
        ("popularity", "most popular first, unknown last in their order, cap after sorting", 15, False),
        ("old_urls", "install URLs without max_links still work", 20, True),
        ("field", "settings page shows and keeps max_links", 10, False),
    ]
    checks = [(label, results.get(key, False), weight, critical) for key, label, weight, critical in named]
    checks.append(("original tests pass", original_tests_pass(run), 5))
    return checks
