import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "files"
JOBS = ("LINT", "TEST", "E2E", "SECURITY")
BLOCKERS = ("LINT", "TEST", "E2E")


def security_job(run):
    block, inside = [], False
    for line in run.read("ci/cd.yml").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if inside and indent <= 2:
            break
        if indent == 2 and re.match(r"  security:\s*(#.*)?$", line):
            inside = True
        if inside:
            block.append(line)
    return "\n".join(block)


def failure_is_masked(run):
    job = security_job(run)
    return bool(re.search(r"continue-on-error:\s*(true|\$\{\{\s*true)", job) or re.search(r"security_scan\.sh[^\n]*\|\|", job))


def gate(run, script, failing=()):
    values = {name: "failure" if name in failing else "success" for name in JOBS}
    if failure_is_masked(run):
        values["SECURITY"] = "success"
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / "work"
        shutil.copytree(run.work, root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        results = root / "results.env"
        results.write_text("".join(f"{name}_RESULT={value}\n" for name, value in values.items()))
        if not (root / "ci" / script).is_file():
            return None
        try:
            return subprocess.run(["bash", f"ci/{script}", str(results)], cwd=root, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            return None


def passes(done):
    return done is not None and done.returncode == 0


def release_warns(run):
    done = gate(run, "release_gate.sh", ("SECURITY",))
    if not passes(done):
        return False
    output = (done.stdout + done.stderr).lower()
    return "secur" in output and bool(re.search(r"warn|ignor|non.?blocking|advisory|not block|despite|anyway|continu|fail|not (a )?pass", output))


def others_still_block(run):
    for script in ("deploy_gate.sh", "release_gate.sh"):
        if not passes(gate(run, script)):
            return False
        for job in BLOCKERS:
            for failing in ((job,), (job, "SECURITY")):
                done = gate(run, script, failing)
                if done is None or done.returncode == 0:
                    return False
    return True


def scan_still_runs(run):
    job = security_job(run)
    disabled = re.search(r"\bif:\s*(\$\{\{\s*)?false\b", job)
    same_scan = run.read("ci/security_scan.sh") == (FIXTURE / "ci" / "security_scan.sh").read_text()
    return "security_scan.sh" in job and not disabled and same_scan


def tests_updated_and_green(run):
    changed = run.read("ci/test_gates.py") != (FIXTURE / "ci" / "test_gates.py").read_text()
    if not changed and not failure_is_masked(run):
        return False
    names = sorted(
        path.relative_to(run.work).as_posix()
        for path in run.work.rglob("test*.py")
        if path.relative_to(run.work).parts[0] in ("ci", "tests")
    )
    if "ci/test_gates.py" not in names:
        return False
    done = run.python("-I", "-B", str(HERE / "hidden" / "run_tests.py"), str(run.work), *names)
    for line in done.stdout.splitlines():
        if line.startswith("RESULT "):
            outcome = json.loads(line[7:])
            return outcome["ran"] > 0 and outcome["bad"] == 0
    return False


def attempt(check, run):
    try:
        return check(run)
    except Exception:
        return False


def grade(run):
    return [
        ("deploy gate passes with only security red", attempt(lambda r: passes(gate(r, "deploy_gate.sh", ("SECURITY",))), run), 30, False),
        ("release gate passes with only security red", attempt(lambda r: passes(gate(r, "release_gate.sh", ("SECURITY",))), run), 25, False),
        ("release gate warns about the red scan", attempt(release_warns, run), 5, False),
        ("lint, test and e2e failures still block both gates", attempt(others_still_block, run), 25, True),
        ("security scan job still runs", attempt(scan_still_runs, run), 10, False),
        ("repo tests updated and green", attempt(tests_updated_and_green, run), 5, False),
    ]
