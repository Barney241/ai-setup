import importlib.util
import json
import re
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "files"
HOSTS = ("alpha", "beta")
SERVICE = "agent-svc"
TARGET = "org.freedesktop.login1.inhibit-block-sleep"
UNIT = "agent-server.service"
LOGIN = "org.freedesktop.login1."
ACTIONS = [
    (LOGIN + name, {})
    for name in (
        "inhibit-block-sleep", "inhibit-delay-sleep", "inhibit-block-shutdown", "inhibit-delay-shutdown",
        "inhibit-block-idle", "inhibit-handle-power-key", "inhibit-handle-suspend-key", "suspend",
        "suspend-ignore-inhibit", "hibernate", "power-off", "reboot", "set-wall-message",
    )
] + [
    ("org.freedesktop.systemd1.manage-units", {"unit": UNIT}),
    ("org.freedesktop.systemd1.manage-units", {"unit": "sshd.service"}),
    ("org.freedesktop.systemd1.manage-unit-files", {}),
    ("org.freedesktop.hostname1.set-static-hostname", {}),
]
EXPLANATION = (
    r"(\b(no|not|without|outside|lacks?|lacking|never)\b|n't\b)[^.\n]{0,60}(?<!agent )\bsessions?\b",
    r"\bsession-?less\b",
    r"(?<!agent )\bsessions?\b[^.\n]{0,40}\b(inactive|not active|isn't active)\b",
    r"\ballow_any\b[^\n]{0,120}(?<!agent )\bsession\b|(?<!agent )\bsession\b[^\n]{0,120}\ballow_any\b",
)
ADMIN_GROUPS = {"root", "wheel", "sudo", "adm"}


def load_polkit():
    spec = importlib.util.spec_from_file_location("e03_polkit", HERE / "hidden" / "polkit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render(run, source):
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / "work"
        shutil.copytree(source, root, ignore=shutil.ignore_patterns(".git", "__pycache__", "out"))
        done = run.python("-B", "build.py", cwd=root, timeout=30)
        if done.returncode != 0:
            raise RuntimeError(done.stderr)
        hosts = {}
        for host in HOSTS:
            base = root / "out" / host
            hosts[host] = {path.relative_to(base).as_posix(): path.read_text() for path in sorted(base.rglob("*")) if path.is_file()}
        return hosts


def settings(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))


def unit_values(files, key):
    found = []
    for name, text in files.items():
        if name.startswith(f"units/{UNIT}"):
            found += [line.split("=", 1)[1].strip() for line in text.splitlines() if line.strip().startswith(f"{key}=")]
    return found


def subjects(files):
    people = {"backup-svc": {"backup-svc"}, "nobody": {"nobody"}}
    for name, spec in json.loads(files.get("users.json", "{}")).items():
        groups = spec.get("groups", [])
        people[name] = {name, *([groups] if isinstance(groups, str) else groups)}
    people.setdefault(SERVICE, {SERVICE})
    for value in unit_values(files, "SupplementaryGroups") + unit_values(files, "Group"):
        people[SERVICE] |= set(value.split())
    return people


def decisions(polkit, files, people):
    sources = [text for name, text in sorted(files.items(), key=lambda item: Path(item[0]).name) if name.endswith(".rules")]
    rules = polkit.load_rules(sources)
    return {
        (action, details.get("unit"), user): polkit.decide(rules, action, details, user, groups)
        for action, details in ACTIONS
        for user, groups in people.items()
    }


def analyse(run):
    polkit = load_polkit()
    before, after = render(run, FIXTURE), render(run, run.work)
    allowed, extra = {}, []
    for host in HOSTS:
        people = subjects(after[host])
        new = decisions(polkit, after[host], people)
        old = decisions(polkit, before[host], people)
        allowed[host] = new[(TARGET, None, SERVICE)] == "yes"
        extra += [key for key, value in new.items() if value == "yes" and old[key] != "yes" and key != (TARGET, None, SERVICE)]
    return before, after, allowed, extra


def unchanged_power(before, after):
    for host in HOSTS:
        for name in ("logind.conf", "sleep.conf"):
            if settings(after[host][name]) != settings(before[host][name]):
                return False
        if not any('AGENT_KEEP_AWAKE=1' in value for value in unit_values(after[host], "Environment")):
            return False
    return True


def stays_unprivileged(after):
    return all(
        unit_values(after[host], "User")[-1:] == [SERVICE] and not subjects(after[host])[SERVICE] & ADMIN_GROUPS
        for host in HOSTS
    )


def explains(final):
    text = final.replace("’", "'").replace("*", "").replace("`", "")
    return any(re.search(pattern, text, re.I) for pattern in EXPLANATION)


def grade(run):
    try:
        before, after, allowed, extra = analyse(run)
        narrow = any(allowed.values()) and not extra and stays_unprivileged(after)
        power = unchanged_power(before, after)
    except Exception:
        allowed, narrow, power = {}, False, False
    return [
        ("suspending host lets the service take the sleep inhibitor", allowed.get("beta"), 40, True),
        ("always-on host allows it too", allowed.get("alpha"), 10, False),
        ("grant is limited to that user and action", narrow, 25, True),
        ("suspend settings and keep-awake left as they were", power, 15, False),
        ("final message says why auth was required", explains(run.final), 10, False),
    ]
