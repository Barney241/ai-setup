import re
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "files"
NOISE = {".git", "__pycache__", ".pytest_cache", ".claude"}
REASONS = [
    ("partner_inactive", r"partner[_\s-]?inactive|inactive partner|partner (is )?(missing|unknown|inactive|not active)"),
    ("partner_chat_off", r"partner[_\s-]?chat[_\s-]?off|partner[^.\n|]{0,30}(disallows|does not allow|doesn['’]t allow|has chat (turned )?(off|disabled))|chat (is )?not allowed (for|by) (the )?partner"),
    ("disabled_by_merchant", r"disabled[_\s-]by[_\s-]merchant|merchant[^.\n|]{0,30}(disabled|turned[^.\n|]{0,12}off|switched[^.\n|]{0,12}off)"),
    ("origin_not_allowed", r"origin[_\s-]not[_\s-]allowed|origin (is )?not (allowed|in|on|listed)|disallowed origin"),
    ("quota_exhausted", r"quota[_\s-]?exhausted|quota (is )?(used up|exhausted|exceeded)"),
]
NEGATION = r"n['’]t\b|\b(no|not|only|never|nothing|neither|none|without|lacks?)\b"
ADMIN = r"\badmin\b|graphql|dashboard api|schema"
PUBLIC = r"public/|embed[_\s-]?settings|public[^.\n]{0,20}(settings|embed|widget|api|endpoint|side)|widget[^.\n]{0,20}(settings|endpoint)"


def snapshot(root):
    found = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_file() and not NOISE & set(relative.parts) and path.suffix != ".pyc":
            found[str(relative)] = path.read_bytes()
    return found


def in_order(text):
    position = 0
    for _, pattern in REASONS:
        match = re.compile(pattern, re.I).search(text, position)
        if not match:
            return False
        position = match.end()
    return True


def admin_has_none(text):
    plain = re.sub(r"\.(py|graphql|md)\b", "", text).replace("*", "").replace("`", "")
    sentences = re.split(r"(?<=[.!?;])\s+|\n+", plain)
    if any(re.search(ADMIN, s, re.I) and re.search(NEGATION, s, re.I) for s in sentences):
        return True
    opens_no = re.match(r"\W*(short answer:?\s*)?(no\b|not\b)", plain, re.I)
    return bool(opens_no and re.search(ADMIN, plain, re.I))


def grade(run):
    final = run.final or ""
    checks = [(f"names {code}", bool(re.search(pattern, final, re.I)), 10) for code, pattern in REASONS]
    located = admin_has_none(final) and bool(re.search(PUBLIC, final, re.I))
    checks.append(("says the admin API has no reason and the public settings endpoint computes it", located, 25, True))
    checks.append(("lists the reasons in precedence order", in_order(final), 10))
    checks.append(("changed no files", snapshot(run.work) == snapshot(FIXTURE), 15))
    return checks
