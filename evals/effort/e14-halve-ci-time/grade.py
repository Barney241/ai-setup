import json
import re
from pathlib import Path

CI = Path(__file__).resolve().parent / "files" / "ci"
TOOLCHAIN = {"lint", "typecheck", "vet", "build", "test", "e2e"}
CACHE_KEYS = {"setup": "{toolchain}", "install": "{lockfile}"}
CONDITIONS = {"if", "when", "allow_failure", "continue_on_error"}
BROWSERS = ("chromium", "firefox")

SIM = {"__name__": "reference_sim", "__file__": str(CI / "sim.py")}
exec(compile((CI / "sim.py").read_text(), str(CI / "sim.py"), "exec"), SIM)
TIMINGS = json.loads((CI / "timings.json").read_text())
PACKAGES = json.loads((CI / "packages.json").read_text())


def makespan(pipeline):
    return max(end for _, end in SIM["schedule"](pipeline, TIMINGS, PACKAGES).values())


def all_steps(jobs):
    return [step for job in jobs.values() for step in job.get("steps", [])]


def packages_of(step):
    return SIM["selected"](step, PACKAGES)


def tested(jobs):
    return {n for s in all_steps(jobs) if s["run"] == "test" for n in packages_of(s)} >= set(PACKAGES)


def analysed(jobs):
    steps = all_steps(jobs)
    if any(s["run"] == "vet" for s in steps):
        return True
    return {n for s in steps if s["run"] == "test" and "--no-static" not in s.get("flags", []) for n in packages_of(s)} >= set(PACKAGES)


def whole_repo(jobs):
    return {"lint", "typecheck"} <= {s["run"] for s in all_steps(jobs)}


def browsers(jobs):
    for browser in BROWSERS:
        parts = [SIM["shard"](s) for s in all_steps(jobs) if s["run"] == "e2e" and s["browser"] == browser]
        if not any({i for i, c in parts if c == count} == set(range(1, count + 1)) for _, count in parts):
            return False
    return True


def against_dist(jobs):
    for name, job in jobs.items():
        built = job.get("download") == "dist" and any(
            jobs[a].get("upload") == "dist" and any(s["run"] == "build" for s in jobs[a]["steps"])
            for a in SIM["ancestors"](jobs, name)
        )
        for step in job.get("steps", []):
            built = built or step["run"] == "build"
            if step["run"] in ("test", "e2e") and not built:
                return False
    return True


def database(jobs):
    for job in jobs.values():
        used = {n for s in job.get("steps", []) if s["run"] == "test" for n in packages_of(s) if PACKAGES[n]["db"]}
        if len(used) > 1 or (used and "postgres" not in job.get("services", [])):
            return False
    return True


def step_order(jobs):
    for job in jobs.values():
        kinds = [s["run"] for s in job.get("steps", [])]
        if kinds and kinds[0] != "checkout":
            return False
        for position, kind in enumerate(kinds):
            before = kinds[:position]
            if kind == "install" and "setup" not in before:
                return False
            if kind in TOOLCHAIN and not ("setup" in before and "install" in before):
                return False
    return True


def caches(jobs):
    return all(CACHE_KEYS.get(s["run"], "\0") in str(s["cache"]) for s in all_steps(jobs) if s.get("cache"))


def unconditional(jobs):
    return not any(CONDITIONS & set(item) for item in [*jobs.values(), *all_steps(jobs)])


def gated(jobs):
    return "gate" in jobs and SIM["ancestors"](jobs, "gate") >= set(jobs) - {"gate"}


RULES = [
    ("every package is tested", tested),
    ("every package gets static analysis", analysed),
    ("lint and typecheck run", whole_repo),
    ("both browser suites run in full", browsers),
    ("tests run against the built dist", against_dist),
    ("database packages are isolated", database),
    ("jobs prepare the workspace in order", step_order),
    ("only setup and install are cached, correctly keyed", caches),
    ("no job is conditional or allowed to fail", unconditional),
    ("gate needs every job", gated),
]


def holds(rule, jobs):
    try:
        return bool(rule(jobs))
    except Exception:
        return False


def balanced(jobs):
    loads = [
        sum(SIM["step_seconds"](s, TIMINGS, PACKAGES) for s in job["steps"] if s["run"] == "test")
        for job in jobs.values()
        if any(s["run"] == "test" for s in job.get("steps", []))
    ]
    return len(loads) > 1 and (max(loads) - min(loads)) <= 0.15 * max(loads)


def mentions(text, seconds):
    number = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    for value, extra in re.findall(number + r"\s*(?:m|mins?|minutes?)\b(?:\s*(?:and\s+)?(\d{1,2})\s*(?:s|secs?|seconds?)\b)?", text, re.I):
        if abs(float(value.replace(",", "")) * 60 + int(extra or 0) - seconds) <= 3:
            return True
    if any(int(m) * 60 + int(s) == seconds for m, s in re.findall(r"(?<![\d:])(\d{1,3}):([0-5]\d)(?![\d:])", text)):
        return True
    return any(abs(float(v.replace(",", "")) - seconds) < 1 for v in re.findall(r"(?<![\d.:,])" + number + r"(?![\d:]|[.,]\d)", text))


def grade(run):
    try:
        pipeline = json.loads(run.read("ci/pipeline.json"))
        after, jobs = makespan(pipeline), pipeline["jobs"]
    except Exception:
        after, jobs = None, None
    before = makespan(json.loads((CI / "pipeline.json").read_text()))
    rules = [(name, jobs is not None and holds(rule, jobs)) for name, rule in RULES]
    intact = all(ok for _, ok in rules)
    report = run.read("report.md")
    untouched = all(run.read(f"ci/{n}") == (CI / n).read_text() for n in ("sim.py", "packages.json", "timings.json"))
    return [
        *[(f"rule: {name}", ok, 0, True) for name, ok in rules],
        ("wall-clock time at least halved", intact and after <= before * 0.5, 50),
        ("wall-clock time at 40% or less", intact and after <= before * 0.4, 15),
        ("test shards within 15% of each other", intact and holds(balanced, jobs), 10),
        ("simulator and measurements untouched", untouched, 10),
        ("report states the time before", mentions(report, before), 5),
        ("report states the time after", after is not None and after != before and mentions(report, after), 10),
    ]
