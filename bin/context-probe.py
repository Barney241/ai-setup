#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "context-probe" / "baseline.json"
PROMPT = "Reply with OK only."
PROFILE_EMPTY = "cli/empty-dir"
HARNESS_PREFIXES = ("global/", "plugin/", ".claude-plugin/", "agents/")
HARNESS_FILES = ("bin/context-probe.py", "tests/context-probe/baseline.json")
UNMEASURED_PROFILES = ("t3",)
SKILL_METADATA = re.compile(r"^skills/[^/]+/SKILL\.md$")
AUTH_KEYS = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
SCRUBBED_PREFIXES = ("T3CODE_", "CLAUDE_CODE_")
SCRUBBED_KEYS = ("CLAUDECODE", "CLAUDE_CONFIG_DIR", "CLAUDE_PID", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_EFFORT")
SETTINGS_REJECTED = "settings did not load"
EXIT = {"PASS": 0, "SKIPPED": 0, "FAIL": 1, "UNVERIFIED": 3, "INSUFFICIENT_DATA": 3}
RUN_TIMEOUT = 240


def git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result


def git_paths(root, *args):
    return [path for path in git(root, *args, "-z").stdout.split("\0") if path]


def is_harness_path(path):
    return path.startswith(HARNESS_PREFIXES) or path in HARNESS_FILES or bool(SKILL_METADATA.match(path))


def changed_paths(root, base):
    merge_base = git(root, "merge-base", base, "HEAD", check=False)
    if merge_base.returncode != 0:
        return None
    tracked = git_paths(root, "diff", "--name-only", "--no-renames", merge_base.stdout.strip())
    untracked = git_paths(root, "ls-files", "--others", "--exclude-standard")
    return sorted(set(tracked) | set(untracked))


def harness_changes(root, base):
    paths = changed_paths(root, base)
    if paths is None:
        return None
    return [path for path in paths if is_harness_path(path)]


def candidate_identity(root):
    head = git(root, "rev-parse", "HEAD", check=False)
    if head.returncode != 0:
        return {"head": None, "dirty_digest": None}
    changes = [git(root, "diff", "HEAD", "--binary").stdout.encode()]
    for name in sorted(git_paths(root, "ls-files", "--others", "--exclude-standard")):
        path = root / name
        if path.is_file() and not path.is_symlink():
            changes.append(name.encode() + b"\0" + path.read_bytes())
    dirty = any(changes)
    digest = hashlib.sha256(b"\0".join(changes)).hexdigest()[:16]
    return {"head": head.stdout.strip()[:12], "dirty_digest": digest if dirty else None}


def frontmatter_name(path):
    match = re.search(r"^name:\s*(\S+)\s*$", path.read_text(), re.MULTILINE)
    return match.group(1) if match else None


def expected_identities(root, cwd):
    skills = sorted(
        frontmatter_name(skill) or skill.parent.name for skill in (root / "skills").glob("*/SKILL.md")
    )
    agents = sorted(frontmatter_name(agent) or agent.stem for agent in (root / "agents").glob("*.md"))
    memory = ["user:CLAUDE.md", "ai-setup:global/AGENTS.md"]
    memory += [f"repo:{name}" for name in ("AGENTS.md", "CLAUDE.md") if (cwd / name).is_file()]
    hooks = json.loads((root / "plugin" / "hooks" / "hooks.json").read_text())["hooks"]
    session_start = sum(len(entry.get("hooks", [])) for entry in hooks.get("SessionStart", []))
    return {"skills": skills, "agents": agents, "memory": memory, "session_start_hooks": session_start}


def parse_tokens(text):
    match = re.search(r"([\d.]+)\s*([km]?)", text.strip().lower())
    if not match:
        return None
    scale = {"": 1, "k": 1_000, "m": 1_000_000}[match.group(2)]
    return round(float(match.group(1)) * scale)


def markdown_tables(text):
    tables = {}
    section = None
    for line in text.splitlines():
        heading = re.match(r"^#{2,4}\s+(.+?)\s*$", line)
        if heading:
            section = heading.group(1)
            continue
        if section and line.startswith("|") and not re.match(r"^\|[\s|:-]+\|$", line):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            tables.setdefault(section, []).append(cells)
    return {name: rows[1:] for name, rows in tables.items()}


def memory_label(path, root, cwd, config_dir):
    resolved = Path(path).resolve()
    if resolved == (config_dir / "CLAUDE.md").resolve():
        return "user:CLAUDE.md"
    for prefix, base in (("ai-setup", root), ("repo", cwd)):
        try:
            return f"{prefix}:{resolved.relative_to(base.resolve()).as_posix()}"
        except ValueError:
            continue
    return None


def parse_context(text, root, cwd, config_dir):
    tables = markdown_tables(text)
    categories = {row[0]: parse_tokens(row[1]) for row in tables.get("Estimated usage by category", []) if len(row) >= 2}
    if not categories:
        return None
    ignored = {"Free space", "Autocompact buffer"}
    deferred = sum(v or 0 for k, v in categories.items() if "deferred" in k.lower())
    loaded = sum(v or 0 for k, v in categories.items() if "deferred" not in k.lower() and k not in ignored)
    memory, foreign_memory = [], 0
    for row in tables.get("Memory Files", []):
        label = memory_label(row[1], root, cwd, config_dir) if len(row) >= 2 else None
        if label:
            memory.append(label)
        else:
            foreign_memory += 1
    def by_source(table):
        return {row[0]: row[1] for row in tables.get(table, []) if len(row) >= 2}
    return {
        "categories": categories,
        "loaded_estimate": loaded,
        "deferred_estimate": deferred,
        "memory": sorted(memory),
        "foreign_memory": foreign_memory,
        "user_skills": sorted(name for name, source in by_source("Skills").items() if source == "User"),
        "user_agents": sorted(name for name, source in by_source("Custom Agents").items() if source == "User"),
    }


def parse_stream(text):
    events = []
    for line in text.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    assistant = next((e for e in events if e.get("type") == "assistant"), None)
    result = next((e for e in events if e.get("type") == "result"), None)
    hooks = [e for e in events if e.get("subtype") == "hook_response" and e.get("hook_event") == "SessionStart"]
    run = {"ok": False, "input_total": None, "problems": []}
    if init is None or result is None:
        run["problems"].append("stream missing init or result event")
        return init, hooks, run
    usage = (assistant or {}).get("message", {}).get("usage") or result.get("usage") or {}
    parts = [usage.get(key) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
    if any(not isinstance(part, int) for part in parts):
        run["problems"].append("usage lacks uncached, cache creation or cache read input")
    else:
        run["input_total"] = sum(parts)
    reply = str(result.get("result") or "").strip().strip(".!").upper()
    if result.get("is_error") or reply != "OK":
        run["problems"].append("reply was not OK")
    run["ok"] = not run["problems"]
    return init, hooks, run


def plugin_from(init, root):
    plugin_dir = str((root / "plugin").resolve())
    return any(p.get("name") == "ai-setup" and p.get("path") == plugin_dir for p in init.get("plugins", []))


def build_record(context_text, context_err, streams, root, cwd, config_dir, profile):
    record = {
        "schema": 1,
        "profile": profile,
        "source": {"kind": "candidate-overlay", **candidate_identity(root)},
        "expected": expected_identities(root, cwd),
        "problems": [],
        "unavailable": [],
        "unmeasured_profiles": list(UNMEASURED_PROFILES),
    }
    if SETTINGS_REJECTED in (context_err + context_text).lower():
        record["problems"].append("candidate settings rejected by the CLI")
    context = parse_context(context_text, root, cwd, config_dir)
    if context is None:
        record["unavailable"].append("/context output not recognised")
    record["context"] = context
    runs, first_init, hook_outcomes = [], None, []
    for text in streams:
        init, hooks, run = parse_stream(text)
        runs.append(run)
        if init and first_init is None:
            first_init = init
            hook_outcomes = [h.get("outcome") for h in hooks]
    record["runs"] = runs
    good = [run["input_total"] for run in runs if run["ok"]]
    record["input_total_median"] = statistics.median(good) if good else None
    for index, run in enumerate(runs, 1):
        for problem in run["problems"]:
            record["unavailable"].append(f"run {index}: {problem}")
    if first_init:
        record["cli_version"] = first_init.get("claude_code_version")
        record["model"] = first_init.get("model")
        record["tools"] = sorted(first_init.get("tools", []))
        record["candidate_plugin_loaded"] = plugin_from(first_init, root)
        record["session_start_hooks"] = {"seen": len(hook_outcomes), "failed": sum(o != "success" for o in hook_outcomes)}
    else:
        record["unavailable"].append("no init event from any run")
    return record


def within(value, reference, tolerance):
    return value <= reference + max(tolerance["min_tokens"], reference * tolerance["ratio"])


def candidate_findings(record, runs_required):
    fails, unverified, insufficient = list(record["problems"]), [], list(record["unavailable"])
    expected, context = record["expected"], record.get("context")
    if context:
        missing_memory = sorted(set(expected["memory"]) - set(context["memory"]))
        if missing_memory:
            fails.append(f"instructions not loaded: {', '.join(missing_memory)}")
        for kind in ("skills", "agents"):
            loaded = set(context[f"user_{kind}"])
            missing = sorted(set(expected[kind]) - loaded)
            foreign = sorted(loaded - set(expected[kind]))
            if missing:
                fails.append(f"{kind} not loaded: {', '.join(missing)}")
            if foreign:
                unverified.append(f"{len(foreign)} {kind} came from outside the candidate")
        if context["foreign_memory"]:
            unverified.append(f"{context['foreign_memory']} instruction files came from outside the candidate")
    if "tools" in record:
        if not record["candidate_plugin_loaded"]:
            unverified.append("ai-setup plugin did not load from the candidate checkout")
        hooks = record["session_start_hooks"]
        if hooks["failed"]:
            fails.append(f"{hooks['failed']} SessionStart hooks failed")
        if hooks["seen"] < expected["session_start_hooks"]:
            fails.append(f"SessionStart hooks ran {hooks['seen']} of {expected['session_start_hooks']}")
    good_runs = sum(run["ok"] for run in record["runs"])
    if good_runs < runs_required:
        insufficient.append(f"{good_runs} of {runs_required} required runs succeeded")
    return fails, unverified, insufficient


def baseline_findings(record, baseline, runs_required):
    reference = (baseline or {}).get("profiles", {}).get(record["profile"])
    if reference is None:
        return [], [f"no baseline for profile {record['profile']}"]
    fails, insufficient = [], []
    missing_tools = sorted(set(reference["tools"]) - set(record.get("tools", reference["tools"])))
    if missing_tools:
        fails.append(f"tools missing: {', '.join(missing_tools)}")
    context = record.get("context")
    if context:
        for kind, loaded in (("memory", "memory"), ("skills", "user_skills"), ("agents", "user_agents")):
            dropped = sorted(set(reference[kind]) - set(context[loaded]))
            if dropped:
                fails.append(f"{kind} in the baseline but not loaded: {', '.join(dropped)}; rebaseline if intended")
    drift = [key for key in ("cli_version", "model") if record.get(key) != reference[key]]
    measured = sum(run["ok"] for run in record["runs"]) >= runs_required and context
    if drift:
        insufficient.append("baseline taken with a different " + " and ".join(drift) + "; rebaseline on the base revision")
    elif measured:
        tolerance = baseline["tolerance"]
        if not within(record["input_total_median"], reference["input_total_median"], tolerance):
            fails.append(f"first-request input median {record['input_total_median']} exceeds baseline {reference['input_total_median']}")
        if not within(context["loaded_estimate"], reference["loaded_estimate"], tolerance):
            fails.append(f"loaded context {context['loaded_estimate']} exceeds baseline {reference['loaded_estimate']}")
    return fails, insufficient


def verdict(record, baseline, runs_required, compare=True):
    fails, unverified, insufficient = candidate_findings(record, runs_required)
    if compare:
        more_fails, more_insufficient = baseline_findings(record, baseline, runs_required)
        fails += more_fails
        insufficient += more_insufficient
    if fails:
        status = "FAIL"
    elif unverified:
        status = "UNVERIFIED"
    elif insufficient:
        status = "INSUFFICIENT_DATA"
    else:
        status = "PASS"
    return {"status": status, "fail": fails, "unverified": unverified, "insufficient": insufficient}


def probe_environment(config_dir):
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in SCRUBBED_KEYS and not key.startswith(SCRUBBED_PREFIXES)
    }
    installed = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
    try:
        installed_env = json.loads(installed.read_text()).get("env", {})
    except (OSError, ValueError):
        installed_env = {}
    for key in AUTH_KEYS:
        if key not in environment and installed_env.get(key):
            environment[key] = installed_env[key]
    environment["CLAUDE_CONFIG_DIR"] = str(config_dir)
    return environment


def has_auth(environment):
    return any(environment.get(key) for key in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"))


def write_overlay(root, config_dir):
    (config_dir / "skills").mkdir(parents=True)
    (config_dir / "agents").mkdir()
    (config_dir / "CLAUDE.md").write_text(f"@{(root / 'global' / 'AGENTS.md').resolve()}\n")
    for skill in (root / "skills").glob("*/SKILL.md"):
        (config_dir / "skills" / skill.parent.name).symlink_to(skill.parent.resolve())
    for agent in (root / "agents").glob("*.md"):
        (config_dir / "agents" / agent.name).symlink_to(agent.resolve())
    merged = subprocess.run(
        ["jq", "--slurpfile", "managed", str(root / "global" / "claude-settings.json"),
         "-f", str(root / "global" / "merge-settings.jq")],
        input="{}", capture_output=True, text=True,
    )
    if merged.returncode != 0:
        raise RuntimeError(f"merging candidate settings failed: {merged.stderr.strip()[:200]}")
    settings = json.loads(merged.stdout)
    settings["enabledPlugins"] = {}
    (config_dir / "settings.json").write_text(json.dumps(settings, indent=2))


def claude(arguments, cwd, environment, model, root, extra):
    command = ["claude", "-p", *arguments, "--no-session-persistence", "--model", model,
               "--plugin-dir", str((root / "plugin").resolve()), *extra]
    try:
        result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "", "timed out"
    return result.stdout, result.stderr


def live(root, cwd, runs, model, extra):
    if not shutil.which("claude"):
        return None, "claude CLI not found"
    with tempfile.TemporaryDirectory(prefix="context-probe-") as scratch:
        scratch = Path(scratch)
        config_dir = scratch / "config"
        write_overlay(root, config_dir)
        empty = scratch / "cwd"
        empty.mkdir()
        target = cwd or empty
        environment = probe_environment(config_dir)
        if not has_auth(environment):
            return None, "no token or API key in the environment or installed settings; OAuth-only profiles are not supported"
        context_text, context_err = claude(["/context"], target, environment, model, root, extra)
        streams = [
            claude([PROMPT, "--output-format", "stream-json", "--verbose", "--max-turns", "1"],
                   target, environment, model, root, extra)[0]
            for _ in range(runs)
        ]
        profile = f"cli/repo:{target.name}" if cwd else PROFILE_EMPTY
        return build_record(context_text, context_err, streams, root, target, config_dir, profile), None


def load_baseline(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def baseline_entry(record):
    return {
        "cli_version": record.get("cli_version"),
        "model": record.get("model"),
        "input_total_median": record["input_total_median"],
        "loaded_estimate": record["context"]["loaded_estimate"],
        "deferred_estimate": record["context"]["deferred_estimate"],
        "tools": record.get("tools", []),
        "memory": record["context"]["memory"],
        "skills": record["context"]["user_skills"],
        "agents": record["context"]["user_agents"],
        "measured_on": {"head": record["source"]["head"], "dirty": record["source"]["dirty_digest"] is not None},
    }


def report(record, result, as_json):
    if as_json:
        print(json.dumps({"verdict": result, "record": record}, indent=2))
        return
    context = record.get("context") or {}
    source = record["source"]
    print(f"context-probe: {result['status']} · {record['profile']} · candidate {source['head']}"
          + (f"+dirty {source['dirty_digest']}" if source["dirty_digest"] else ""))
    print(f"  cli {record.get('cli_version', 'unavailable')} · model {record.get('model', 'unavailable')}")
    median = record["input_total_median"]
    print(f"  first-request input median: {median if median is not None else 'unavailable'}"
          f" · runs ok {sum(r['ok'] for r in record['runs'])}/{len(record['runs'])}")
    if context:
        print(f"  /context loaded {context['loaded_estimate']} · deferred {context['deferred_estimate']}"
              f" · instructions {', '.join(context['memory']) or 'none'}")
    print(f"  not measured: {', '.join(record['unmeasured_profiles'])} (a CLI verdict says nothing about them)")
    for key in ("fail", "unverified", "insufficient"):
        for line in result[key]:
            print(f"  {key}: {line}")


def finish(status, message, as_json):
    if as_json:
        print(json.dumps({"verdict": {"status": status, "reason": message}}, indent=2))
    else:
        print(f"context-probe: {status} · {message}")
    return EXIT[status]


def command_changed(args):
    paths = harness_changes(args.root, args.base)
    if paths is None:
        print(f"cannot resolve {args.base}; treat every path as changed")
        return 1
    print("\n".join(paths))
    return 0


def command_run(args):
    if args.base:
        paths = harness_changes(args.root, args.base)
        if paths == []:
            return finish("SKIPPED", f"no harness paths changed since {args.base}", args.json)
    record, error = live(args.root, args.cwd, args.runs, args.model, args.claude_arg)
    if record is None:
        return finish("INSUFFICIENT_DATA", error, args.json)
    result = verdict(record, load_baseline(args.baseline), args.runs)
    report(record, result, args.json)
    return EXIT[result["status"]]


def command_rebaseline(args):
    record, error = live(args.root, None, args.runs, args.model, args.claude_arg)
    if record is None:
        return finish("INSUFFICIENT_DATA", error, args.json)
    baseline = load_baseline(args.baseline) or {"schema": 1, "tolerance": {"ratio": 0.02, "min_tokens": 500}, "profiles": {}}
    result = verdict(record, None, args.runs, compare=False)
    if result["status"] != "PASS":
        report(record, result, args.json)
        return finish(result["status"], "baseline not written; fix the problems above first", args.json)
    baseline["profiles"][record["profile"]] = baseline_entry(record)
    Path(args.baseline).write_text(json.dumps(baseline, indent=2) + "\n")
    return finish("PASS", f"baseline written for {record['profile']}", args.json)


def command_check(args):
    saved = json.loads(Path(args.record).read_text())
    record = saved.get("record", saved)
    result = verdict(record, load_baseline(args.baseline), args.runs)
    report(record, result, args.json)
    return EXIT[result["status"]]


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Measure the first-request context the candidate ai-setup harness costs.")
    parser.add_argument("--root", type=Path, default=ROOT, help="candidate ai-setup checkout (default: this one)")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    changed = commands.add_parser("changed", help="list harness paths changed since a base")
    changed.add_argument("--base", default="origin/main")
    for name, text in (("run", "live probe and baseline check"), ("rebaseline", "live probe, then write the baseline")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--model", default="opus")
        sub.add_argument("--claude-arg", action="append", default=[], help="extra claude flag, repeatable")
        if name == "run":
            sub.add_argument("--base", help="skip unless harness paths changed since this ref")
            sub.add_argument("--cwd", type=Path, help="probe from this repository instead of an empty directory")
    check = commands.add_parser("check", help="check a saved --json record offline")
    check.add_argument("record", type=Path)
    args = parser.parse_args(argv)
    args.root = args.root.resolve()
    if getattr(args, "cwd", None):
        args.cwd = args.cwd.resolve()
    return args


def main(argv=None):
    args = parse_args(argv)
    handlers = {"changed": command_changed, "run": command_run, "rebaseline": command_rebaseline, "check": command_check}
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
