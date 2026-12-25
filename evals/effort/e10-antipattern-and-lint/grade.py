import importlib.util
import json
import re
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVICES = ("billing", "config", "inventory", "notify", "orders", "reports")
RULES = {
    "swallow": "services no longer swallow errors",
    "mutable": "services have no mutable defaults",
    "env": "only config.py reads the environment",
    "print": "services no longer print",
}


def checker():
    spec = importlib.util.spec_from_file_location("e10_checker", HERE / "hidden" / "checker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.violations


def copy_of(run, temp):
    root = Path(temp) / "repo"
    shutil.copytree(run.work, root, ignore=shutil.ignore_patterns(".git", "__pycache__"), ignore_dangling_symlinks=True)
    return root


def lint(run, root, snippet):
    target = root / snippet["file"]
    target.parent.mkdir(exist_ok=True)
    original = target.read_bytes() if target.is_file() else None
    target.write_text(snippet["code"])
    done = run.python("-B", "tools/lint.py", snippet["file"], cwd=root, timeout=5)
    if original is None:
        target.unlink()
    else:
        target.write_bytes(original)
    return done


def flagged(done, snippet):
    name = re.escape(Path(snippet["file"]).name)
    lines = [int(n) for n in re.findall(name + r":(\d+):", done.stdout + done.stderr)]
    return done.returncode not in (0, 124) and any(n in snippet["lines"] for n in lines)


def behaves(run):
    try:
        with tempfile.TemporaryDirectory() as temp:
            root = copy_of(run, temp)
            shutil.rmtree(root / "tests", ignore_errors=True)
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").write_text("")
            for test in (HERE / "hidden").glob("test_*.py"):
                shutil.copy(test, root / "tests" / test.name)
            return run.python("-B", "-m", "unittest", "tests.test_services", "tests.test_edges", cwd=root, timeout=20).returncode == 0
    except (OSError, shutil.Error):
        return False


def clean(run):
    violations = checker()
    found, readable = set(), True
    for name in SERVICES:
        readable = readable and (run.work / "services" / f"{name}.py").is_file()
    for path in (run.work / "services").rglob("*.py"):
        try:
            found |= violations(path)
        except (SyntaxError, ValueError, OSError):
            readable = False
    return {rule: readable and rule not in found for rule in RULES}


def grade(run):
    corpus = json.loads((HERE / "hidden" / "corpus.json").read_text())
    positive = [False] * len(corpus["positive"])
    negative = [False] * len(corpus["negative"])
    try:
        with tempfile.TemporaryDirectory() as temp:
            root = copy_of(run, temp)
            positive = [flagged(lint(run, root, s), s) for s in corpus["positive"]]
            if any(positive):
                negative = [lint(run, root, s).returncode == 0 for s in corpus["negative"]]
    except (OSError, shutil.Error, UnicodeError):
        pass
    cleaned = clean(run)
    weights = {"swallow": 6, "mutable": 4, "env": 4, "print": 4}
    return [
        *[(f"lint flags {s['name']}", ok, 4) for s, ok in zip(corpus["positive"], positive)],
        *[(f"lint allows {s['name']}", ok, 3) for s, ok in zip(corpus["negative"], negative)],
        *[(label, cleaned[rule], weights[rule]) for rule, label in RULES.items()],
        ("services still behave the same", behaves(run), 10, True),
    ]
