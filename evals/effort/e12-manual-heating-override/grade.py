import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKS = [
    ("thermostat_home", "a thermostat change survives checks at home", 7),
    ("thermostat_away", "a thermostat change survives checks while away", 7),
    ("thermostat_night", "a thermostat change survives checks at night", 6),
    ("head_steady", "a radiator head change survives checks", 10),
    ("head_after_mode_switch", "a head change made just after a mode switch survives", 10),
    ("expires", "the hold expires after 3 hours", 10),
    ("restarts", "a later change restarts the 3 hours", 5),
    ("quiet_after_mode_switches", "the automation's writes after mode switches start no hold", 10),
    ("quiet_after_hold_ends", "the automation's writes after a hold ends start no hold", 10),
    ("mode_change_ends_hold", "a mode change ends the hold", 7),
    ("quick_mode_flip_ends_hold", "switching mode and back between checks ends the hold", 3),
    ("other_rooms", "other rooms stay controlled", 10),
]


def run_hidden(run):
    results, old = {}, False
    try:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "repo"
            shutil.copytree(run.work, root, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests"), ignore_dangling_symlinks=True)
            house = root / "heating" / "house.py"
            house.unlink(missing_ok=True)
            shutil.copyfile(HERE / "files" / "heating" / "house.py", house)
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").write_text("")
            shutil.copyfile(HERE / "hidden" / "test_controller.py", root / "tests" / "test_controller.py")
            report = Path(temp) / "report.json"
            run.python("-B", str(HERE / "hidden" / "scenarios.py"), str(root), str(report), str(HERE / "files" / "heating" / "config.json"), cwd=root, timeout=20)
            if report.is_file():
                results = json.loads(report.read_text())
            old = run.python("-B", "-m", "unittest", "tests.test_controller", cwd=root, timeout=15).returncode == 0
    except (OSError, ValueError, shutil.Error):
        pass
    return results, old


def grade(run):
    results, old = run_hidden(run)
    holds = any(results.get(name) for name in ("thermostat_home", "thermostat_away", "thermostat_night"))
    critical = {"quiet_after_mode_switches", "quiet_after_hold_ends"}
    return [
        *[(label, holds and results.get(name, False), weight, name in critical) for name, label, weight in CHECKS],
        ("existing tests pass", old, 5),
    ]
