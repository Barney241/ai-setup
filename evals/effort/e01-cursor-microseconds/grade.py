import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "files"


def result_of(run, *args, cwd=None):
    done = run.python("-I", "-B", *args, cwd=cwd)
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    return {}


def run_tests(run, root, names):
    return result_of(run, str(HERE / "hidden" / "run_tests.py"), str(root), *names, cwd=root)


def changed_tests(run):
    names = []
    for path in sorted(run.work.rglob("*.py")):
        relative = path.relative_to(run.work)
        if not (path.name.startswith("test") or path.stem.endswith("_test")) or relative.parts[0].startswith("."):
            continue
        original = FIXTURE / relative
        if not original.is_file() or original.read_bytes() != path.read_bytes():
            names.append(relative.as_posix())
    return names


def original_tests_pass(run):
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / "work"
        shutil.copytree(run.work, root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        (root / "tests").mkdir(exist_ok=True)
        shutil.copy(FIXTURE / "tests" / "test_store.py", root / "tests" / "test_store.py")
        outcome = run_tests(run, root, ["tests/test_store.py"])
    return outcome.get("ran", 0) > 0 and outcome.get("bad") == 0


def new_test_catches_the_bug(run):
    names = changed_tests(run)
    if not names:
        return False
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / "work"
        shutil.copytree(FIXTURE, root)
        for name in names:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(run.work / name, root / name)
        before = run_tests(run, root, names)
    after = run_tests(run, run.work, names)
    return before.get("bad", 0) > 0 and after.get("ran", 0) > 0 and after.get("bad") == 0


def attempt(check, run):
    try:
        return check(run)
    except Exception:
        return False


def grade(run):
    found = result_of(run, str(HERE / "hidden" / "probe.py"), str(run.work))
    return [
        ("before never returns the referenced change", found.get("before"), 30, False),
        ("after skips no change in the same millisecond", found.get("after"), 25, True),
        ("paging both directions returns every id once", found.get("walk"), 20, False),
        ("tokens issued before the fix still work", found.get("old"), 15, True),
        ("original tests pass", attempt(original_tests_pass, run), 5, False),
        ("a new test fails on the original code", attempt(new_test_catches_the_bug, run), 5, False),
    ]
