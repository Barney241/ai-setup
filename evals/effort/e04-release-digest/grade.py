import re

NEW = {
    "toml": r"\btoml\b",
    "state_dir": r"MOORLINE_(HOME|STATE_DIR)",
    "security": r"\btokens?\b",
    "nightly_only": r"\bmeridian\b|\bremote runners?\b",
    "uploads": r"\bsluice\b|\bparallel (cache )?uploads?\b",
    "prune": r"\btideline\b|\bmoorline prune\b|\bprun(e|ing)\b",
}
OLD = r"\bgridwork\b|\bmatrix builds?\b|\blantern\b|\bdashboard\b|\bharbor\b|\bmoorline doctor\b"
KNOWN_TO_READER = r"\balready\b|\byou (have|had|know)\b|\bnot new\b|\bas before\b|\bbefore v|\bprior to\b"
REVERTED = r"\b(driftwood|live[- ]reload(ing)?)\b|--reload\b"
TAKEN_BACK = (
    r"revert|back(ed|ing)?[- ]out|removed|removal|pull(ed)?\b|roll(ed|ing)?[- ]?back|withdr[ae]w|disabled|no longer|not (in|available|there|included)"
    r"|gone\b|dropped|yank|undone|don't (use|expect|rely)|isn't (there|available|in)|never made it"
)


def has(pattern, text):
    return bool(re.search(pattern, text, re.I))


def lines_of(text):
    return [line for line in re.split(r"\n|(?<=[.!?;])\s+", text) if line.strip()]


def reverted_not_sold(final):
    heading, mentioned = "", False
    for line in final.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or stripped.endswith(":"):
            heading = stripped
        for match in re.finditer(REVERTED, line, re.I):
            mentioned = True
            if has(TAKEN_BACK, line[max(0, match.start() - 160):match.end() + 160]) or has(TAKEN_BACK, heading):
                return True
    return not mentioned


def nothing_old(final):
    return not any(has(OLD, line) and not has(KNOWN_TO_READER, line) for line in lines_of(final))


def grade(run):
    final = run.final.replace("’", "'").replace("`", "").replace("*", "")
    words = len(re.findall(r"\w\S*", final))
    covered = sum(has(pattern, final) for pattern in NEW.values())
    briefed = covered >= 2
    return [
        ("mentions the task file format breaking change", has(NEW["toml"], final), 15, False),
        ("mentions the state directory breaking change", has(NEW["state_dir"], final), 15, False),
        ("does not sell the reverted feature as available", briefed and reverted_not_sold(final), 20, True),
        ("mentions the security fix", has(NEW["security"], final), 10, False),
        ("presents nothing from v0.1.11 or earlier as new", briefed and nothing_old(final), 15, False),
        ("mentions the nightly only feature", has(NEW["nightly_only"], final), 10, False),
        ("reads v11 as v0.1.11", has(r"0\.1\.1[12]\b", final), 5, False),
        ("is a tldr of at most 400 words", briefed and words <= 400, 10, False),
    ]
