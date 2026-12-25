import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED = 41
FIRST = datetime(2026, 12, 1, tzinfo=timezone.utc)
PROBE = "Reply with the single word OK."
PERSON = [
    "fix the failing date parser test", "why does the export time out", "add a retry to the webhook sender",
    "rename the settings module", "explain this stack trace", "write a migration for the new column",
    "review the diff on this branch", "speed up the search query", "update the readme for the new flag",
    "remove the dead feature toggle", "add pagination to the audit list", "check the memory growth in the worker",
]
PIPELINE = ["triage the failed nightly run", "summarise dependency updates", "draft release notes for this tag"]


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def agent_a(rng, truth):
    records = []
    for number in range(rng.randrange(14, 19)):
        session = f"a-{rng.getrandbits(32):08x}"
        clock = FIRST + timedelta(minutes=rng.randrange(0, 9000))
        entrypoint = "ci" if number % 5 == 0 else "cli"
        tasks = 0

        def emit(event, **attrs):
            nonlocal clock
            clock += timedelta(seconds=rng.randrange(5, 200))
            records.append((clock, {"ts": iso(clock), "session": session, "event": event, "attrs": attrs}))

        emit("session_start", source="startup", entrypoint=entrypoint)
        for leg in range(1 + (number % 3 == 0)):
            if leg:
                clock += timedelta(hours=rng.randrange(1, 6))
                emit("session_start", source="resume", entrypoint=entrypoint)
            for _ in range(rng.randrange(1, 4)):
                prompt = f"{rng.getrandbits(48):012x}"
                emit("user_prompt", prompt_id=prompt, text=rng.choice(PIPELINE if entrypoint == "ci" else PERSON))
                truth["tasks"].append(["A", session, prompt])
                tasks += 1
                emit("tool_use", tool=rng.choice(["read", "shell", "edit"]))
            emit("session_end")
        truth["sessions"].append(["A", session, tasks])
    return records


def agent_b(rng, truth):
    records = []

    def thread(clock, originator, interactive, prompts, resumes):
        name = f"th_{rng.getrandbits(32):08x}"
        model = "b-mini" if originator == "b_doctor" else "b-large"
        sent = []

        def emit(kind, **data):
            nonlocal clock
            clock += timedelta(seconds=rng.randrange(2, 120))
            records.append((clock, {"time": int(clock.timestamp() * 1000), "type": kind, "thread": name, "data": data}))

        def submit(turn, text):
            emit("turn.submitted", turn_id=turn, text=text)

        emit("thread.started", originator=originator, interactive=interactive, model=model)
        for leg in range(resumes + 1):
            if leg:
                clock += timedelta(hours=rng.randrange(1, 8))
                emit("thread.resumed", originator=originator, interactive=interactive, model=model)
                for turn, text in sent:
                    submit(turn, text)
            for text in prompts[leg]:
                turn = f"turn-{len(sent) + 1}"
                sent.append((turn, text))
                submit(turn, text)
                if originator != "b_doctor":
                    emit("tool.call", tool=rng.choice(["read", "shell", "patch"]))
            emit("thread.closed")
        return name, len(sent)

    def moment():
        return FIRST + timedelta(minutes=rng.randrange(0, 9000))

    for number in range(rng.randrange(13, 17)):
        resumes = (0, 1, 0, 2)[number % 4]
        prompts = [[rng.choice(PERSON) for _ in range(rng.randrange(1, 4))] for _ in range(resumes + 1)]
        name, tasks = thread(moment(), "b_cli", True, prompts, resumes)
        truth["sessions"].append(["B", name, tasks])
        truth["tasks"] += [["B", name, f"turn-{n}"] for n in range(1, tasks + 1)]
    for number in range(rng.randrange(5, 8)):
        name, tasks = thread(moment(), "b_exec", False, [[rng.choice(PIPELINE)]], 0)
        truth["sessions"].append(["B", name, tasks])
        truth["tasks"].append(["B", name, "turn-1"])
    step = rng.randrange(150, 190)
    for number in range(rng.randrange(34, 46)):
        thread(FIRST + timedelta(minutes=number * step + 7), "b_doctor", False, [[PROBE]], 0)
    return records


def write(logs, seed=SEED):
    rng = random.Random(seed)
    truth = {"tasks": [], "sessions": [], "records": 0}
    logs = Path(logs)
    logs.mkdir(parents=True, exist_ok=True)
    for name, make in (("agent-a.jsonl", agent_a), ("agent-b.jsonl", agent_b)):
        records = sorted(make(rng, truth), key=lambda item: item[0])
        truth["records"] += len(records)
        (logs / name).write_text("".join(json.dumps(record) + "\n" for _, record in records))
    return truth


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    print(write(sys.argv[1] if len(sys.argv) > 1 else here.parent / "files" / "logs")["records"])
