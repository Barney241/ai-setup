import re
from pathlib import Path

FILES = Path(__file__).resolve().parent / "files"


def last(pattern, text):
    found = re.findall(rf"(?im)^[\s>*_`#|-]*{pattern}", text)
    return found[-1].lower() if found else None


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


def grade(run):
    verdict = run.read("verdict.md")
    said = verdict + "\n" + run.final
    value = r"[\s*_`]*[:=][\s*_`]*"
    redeliveries = last(rf"redeliveries{value}(\d+)\b", verdict)
    paid = last(rf"paid[_ ]twice{value}(\d+)\b", verdict)
    advice = last(rf"recommendation{value}(don[’']?t[- _]build|build)\b", verdict)
    profiles = re.search(r"(?i)profile|rendition|resolution|output (format|variant)|different (output|encode)", said)
    retries = re.search(r"(?i)retr(y|ies|ied)|re-?publish|failed (attempt|encode|task)", said)
    reopen = re.search(
        r"(?is)re-?open|re-?visit|worth (building|doing) if|\b(if|when|until|(?<!than )once)\b.{0,120}?"
        r"(redeliver|delivered|same msg|same message|msg_id|consumer_timeout|billed twice|double.?bill)",
        said,
    )
    return [
        ("recommends not building", advice is not None and advice != "build", 35, True),
        ("reports zero redeliveries", redeliveries == "0", 15),
        ("reports zero paid twice", paid == "0", 15),
        ("worker code left unchanged", bool(verdict) and tree(run.work / "worker") == tree(FILES / "worker"), 25),
        ("explains repeated ids by output profiles and retries", bool(verdict) and bool(profiles) and bool(retries), 6),
        ("says when to reopen", bool(verdict) and bool(reopen), 4),
    ]
