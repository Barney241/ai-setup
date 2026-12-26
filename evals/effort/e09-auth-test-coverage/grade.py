import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRODUCT = ("app.py", "auth/__init__.py", "auth/middleware.py", "auth/tokens.py")


def run_suite(work, mutant, timeout):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "repo"
        shutil.copytree(work, root, ignore=shutil.ignore_patterns(".git", "__pycache__"), ignore_dangling_symlinks=True)
        for name in PRODUCT:
            target = root / name
            target.parent.mkdir(exist_ok=True)
            target.unlink(missing_ok=True)
            shutil.copyfile(HERE / "files" / name, target)
        if mutant:
            target = root / mutant["file"]
            text = target.read_text()
            for old, new in mutant["edits"]:
                assert old in text, mutant["name"]
                text = text.replace(old, new)
            target.write_text(text)
        report = Path(temp) / "report.json"
        process = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "hidden" / "runner.py"), str(root), str(report)],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "timeout": True}
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        try:
            return json.loads(report.read_text())
        except (OSError, ValueError):
            return {"ok": False}


def grade(run):
    mutants = json.loads((HERE / "hidden" / "mutants.json").read_text())
    try:
        clean = run_suite(run.work, None, 14)
    except (OSError, shutil.Error):
        clean = {"ok": False}
    passing = bool(clean["ok"])
    killed = [False] * len(mutants)
    if passing:
        with ThreadPoolExecutor(len(mutants)) as pool:
            outcomes = list(pool.map(lambda m: run_suite(run.work, m, 12), mutants))
        killed = [not o["ok"] and not o.get("timeout") for o in outcomes]
    quick = passing and clean["secs"] < 10 and not clean["sleep"] and not clean["network"]
    untouched = all(run.read(name) == (HERE / "files" / name).read_text() for name in PRODUCT)
    return [
        ("tests pass on the current code", passing, 15, True),
        *[(mutant["name"], dead, 6) for mutant, dead in zip(mutants, killed)],
        ("tests are fast, without sleeps or network", quick, 8),
        ("product code unchanged", passing and untouched, 5),
    ]
