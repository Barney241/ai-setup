from app.config import settings


def run(fetch, send, env=None):
    rows = fetch(settings(env or {})["digest_batch"])
    for row in rows:
        send(row["email"], f"{row['count']} new reports")
    return len(rows)
