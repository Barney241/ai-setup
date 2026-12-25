import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNERS = 6


def shard(step):
    index, count = (int(part) for part in step.get("shard", "1/1").split("/"))
    if not 1 <= index <= count:
        raise ValueError(f"bad shard {step['shard']}")
    return index, count


def selected(step, packages):
    if "packages" in step:
        return step["packages"]
    index, count = shard(step)
    names = sorted(packages)
    size = math.ceil(len(names) / count)
    return names[(index - 1) * size : index * size]


def step_seconds(step, timings, packages):
    kind = step["run"]
    if kind == "test":
        static = "--no-static" not in step.get("flags", [])
        return sum(packages[n]["test_seconds"] + (packages[n]["static_seconds"] if static else 0) for n in selected(step, packages))
    if kind == "e2e":
        _, count = shard(step)
        overhead = timings["e2e"]["shard_overhead_seconds"] if count > 1 else 0
        return math.ceil(timings["e2e"][step["browser"]] / count) + overhead
    entry = timings[kind]
    return entry.get("cached_seconds", entry["seconds"]) if step.get("cache") else entry["seconds"]


def job_seconds(job, timings, packages):
    total = sum(step_seconds(step, timings, packages) for step in job.get("steps", []))
    total += sum(timings["services"][name] for name in job.get("services", []))
    if "upload" in job:
        total += timings["artifact"]["upload"]
    if "download" in job:
        total += timings["artifact"]["download"]
    return total


def ancestors(jobs, name, seen=()):
    found = set()
    for need in jobs[name].get("needs", []):
        if need in seen:
            raise ValueError(f"needs cycle at {need}")
        found |= {need} | ancestors(jobs, need, (*seen, name))
    return found


def schedule(pipeline, timings, packages):
    jobs = pipeline["jobs"]
    for name, job in jobs.items():
        wanted = job.get("download")
        if wanted and not any(jobs[a].get("upload") == wanted for a in ancestors(jobs, name)):
            raise ValueError(f"{name} downloads {wanted} but needs no job that uploads it")
    pending, running, spans, done, now = list(jobs), [], {}, set(), 0
    while pending or running:
        for name in list(pending):
            if len(running) < RUNNERS and done.issuperset(jobs[name].get("needs", [])):
                end = now + job_seconds(jobs[name], timings, packages)
                spans[name] = (now, end)
                running.append((end, name))
                pending.remove(name)
        if not running:
            raise ValueError(f"jobs can never start: {pending}")
        running.sort()
        now, finished = running.pop(0)
        done.add(finished)
    return spans


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "pipeline.json"
    pipeline, timings, packages = (json.loads(p.read_text()) for p in (path, HERE / "timings.json", HERE / "packages.json"))
    spans = schedule(pipeline, timings, packages)
    for name, (start, end) in sorted(spans.items(), key=lambda item: item[1]):
        print(f"{name:16} {start:6} -> {end:6}  ({end - start} s)")
    total = max(end for _, end in spans.values())
    print(f"makespan: {total} s ({total / 60:.1f} min)")


if __name__ == "__main__":
    main()
