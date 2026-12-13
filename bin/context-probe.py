#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "context-probe" / "baseline.json"
PROMPT = "Reply with OK only."
PROFILE = "cli/empty-dir"
MIN_RUNS = 3
HARNESS_PREFIXES = ("global/", "plugin/", ".claude-plugin/", "agents/")
HARNESS_FILES = ("bin/context-probe.py", "tests/context-probe/baseline.json")
HARNESS_PATHSPECS = ("global", "plugin", ".claude-plugin", "agents", ":(glob)skills/*", ":(glob)skills/*/SKILL.md",
                     *HARNESS_FILES)
MARKETPLACE_PREFIX = ".claude-plugin/"
UNMEASURED_PROFILES = ("t3",)
SKILL_METADATA = re.compile(r"^skills/[^/]+(/SKILL\.md)?$")
AUTH_KEYS = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
SCRUBBED_PREFIXES = ("T3CODE_", "CLAUDE_CODE_")
SCRUBBED_KEYS = ("CLAUDECODE", "CLAUDE_CONFIG_DIR", "CLAUDE_PID", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_EFFORT")
SETTINGS_REJECTED = "settings did not load"
CANDIDATE_SOURCES = ("User", "Built-in")
BUILT_IN_PLUGIN = "@builtin"
EXPECTED_MEMORY = ["ai-setup:global/AGENTS.md", "user:CLAUDE.md"]
EXIT = {"PASS": 0, "SKIPPED": 0, "FAIL": 1, "UNVERIFIED": 3, "INSUFFICIENT_DATA": 3}
RUN_TIMEOUT = 240
STDERR_LIMIT = 200
SECRET_KEYS = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
PROFILE_KEYS = ("cli_version", "model", "account", "input_total_median", "loaded_estimate", "tools",
                "session_start_hooks", "memory", "skills", "builtin_skills", "agents")


REDACTIONS = (
    (re.compile(r"\b(bearer|basic)\s+\S+", re.I), r"\1 <secret>"),
    (re.compile(r"\bsk-ant-[\w-]+"), "<secret>"),
    (re.compile(r"[a-z][a-z0-9+.-]*://\S+", re.I), "<url>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"(?<![\w.<])[~/][^\s:'\"]*/[^\s:'\"]*"), "<path>"),
    (re.compile(r"\b(?:[a-z0-9-]+\.){2,}[a-z]{2,}\b", re.I), "<host>"),
)


def redact(text):
    for pattern, label in REDACTIONS:
        text = pattern.sub(label, text)
    return text.strip()[:STDERR_LIMIT]


class CandidateError(Exception):
    pass


def git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {redact(result.stderr)}")
    return result


def git_paths(root, *args):
    return [path for path in git(root, *args, "-z").stdout.split("\0") if path]


def is_harness_path(path):
    return (path + "/").startswith(HARNESS_PREFIXES) or path in HARNESS_FILES or bool(SKILL_METADATA.match(path))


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
    tracked = git(root, "diff", "HEAD", "--binary", "--", *HARNESS_PATHSPECS).stdout.encode()
    changes = [tracked]
    for name in sorted(git_paths(root, "ls-files", "--others", "--exclude-standard")):
        path = root / name
        if not is_harness_path(name):
            continue
        if path.is_symlink():
            changes.append(name.encode() + b"\0" + os.readlink(path).encode())
        elif path.is_file():
            changes.append(name.encode() + b"\0" + path.read_bytes())
    dirty = any(changes)
    digest = hashlib.sha256(b"\0".join(changes)).hexdigest()[:16]
    return {"head": head.stdout.strip()[:12], "dirty_digest": digest if dirty else None}


def frontmatter_name(path):
    match = re.search(r"^name:\s*(\S+)\s*$", path.read_text(), re.MULTILINE)
    return match.group(1) if match else None


def read_json(path, what):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise CandidateError(f"{what} unreadable: {error}") from error


def hook_label(command):
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    return Path(words[-1]).name if words else ""


def session_start_hooks(root):
    path = root / "plugin" / "hooks" / "hooks.json"
    if not path.exists():
        return []
    document = read_json(path, "plugin/hooks/hooks.json")
    events = document.get("hooks") if isinstance(document, dict) else None
    entries = events.get("SessionStart", []) if isinstance(events, dict) else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) and isinstance(entry.get("hooks", []), list)
                                                for entry in entries):
        raise CandidateError("plugin/hooks/hooks.json SessionStart hooks are not a list of hook groups")
    hooks = [hook for entry in entries for hook in entry.get("hooks", [])]
    if not all(isinstance(hook, dict) and isinstance(hook.get("command"), str) for hook in hooks):
        raise CandidateError("plugin/hooks/hooks.json has a SessionStart hook without a command")
    return sorted(hook_label(hook["command"]) for hook in hooks)


def expected_identities(root):
    skills = sorted(
        frontmatter_name(skill) or skill.parent.name for skill in (root / "skills").glob("*/SKILL.md")
    )
    agents = sorted(frontmatter_name(agent) or agent.stem for agent in (root / "agents").glob("*.md"))
    return {"skills": skills, "agents": agents, "memory": EXPECTED_MEMORY,
            "session_start_hooks": session_start_hooks(root)}


def parse_tokens(text):
    match = re.fullmatch(r"[~<>\s]*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*([km]?)(?:\s*tokens?)?(?:\s*\([\d.]+%\))?\s*",
                         text.lower())
    if not match:
        return None
    scale = {"": 1, "k": 1_000, "m": 1_000_000}[match.group(2)]
    return round(float(match.group(1).replace(",", "")) * scale)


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


def memory_label(path, root, config_dir):
    resolved = Path(path).resolve()
    if resolved == (config_dir / "CLAUDE.md").resolve():
        return "user:CLAUDE.md"
    try:
        return f"ai-setup:{resolved.relative_to(root.resolve()).as_posix()}"
    except ValueError:
        return None


def parse_context(text, root, config_dir):
    tables = markdown_tables(text)
    categories = {row[0]: parse_tokens(row[1]) for row in tables.get("Estimated usage by category", []) if len(row) >= 2}
    if not categories:
        return None
    ignored = {"Free space", "Autocompact buffer"}
    deferred = sum(v or 0 for k, v in categories.items() if "deferred" in k.lower())
    loaded = sum(v or 0 for k, v in categories.items() if "deferred" not in k.lower() and k not in ignored)
    memory, foreign_memory = [], 0
    for row in tables.get("Memory Files", []):
        label = memory_label(row[1], root, config_dir) if len(row) >= 2 else None
        if label:
            memory.append(label)
        else:
            foreign_memory += 1

    def sources(table):
        return [(row[0], row[1]) for row in tables.get(table, []) if len(row) >= 2]

    def other_sources(table):
        return sorted(source for _, source in sources(table) if source not in CANDIDATE_SOURCES)

    return {
        "categories": categories,
        "unreadable": sorted(k for k, v in categories.items() if v is None),
        "loaded_estimate": loaded,
        "deferred_estimate": deferred,
        "memory": sorted(memory),
        "foreign_memory": foreign_memory,
        "user_skills": sorted(name for name, source in sources("Skills") if source == "User"),
        "user_agents": sorted(name for name, source in sources("Custom Agents") if source == "User"),
        "builtin_skills": sorted(name for name, source in sources("Skills") if source == "Built-in"),
        "other_skills": other_sources("Skills"),
        "other_agents": other_sources("Custom Agents"),
    }


def parse_stream(text):
    events = []
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    assistant = next((e for e in events if e.get("type") == "assistant"), None)
    result = next((e for e in events if e.get("type") == "result"), None)
    hooks = [e.get("outcome") for e in events
             if e.get("subtype") == "hook_response" and e.get("hook_event") == "SessionStart"]
    run = {"ok": False, "input_total": None, "problems": [], "init": None,
           "hooks": {"seen": len(hooks), "failed": sum(outcome != "success" for outcome in hooks)}}
    if init is None or result is None:
        run["problems"].append("stream missing init or result event")
        return run
    if not init.get("model") or not init.get("claude_code_version"):
        run["problems"].append("init event lacks model or CLI version")
    run["init"] = {
        "model": init.get("model"),
        "cli_version": init.get("claude_code_version"),
        "tools": sorted(init.get("tools") or []),
        "plugins": [(p.get("name"), p.get("path")) for p in init.get("plugins") or []
                    if isinstance(p, dict) and not str(p.get("source", "")).endswith(BUILT_IN_PLUGIN)],
    }
    message = (assistant or {}).get("message")
    usage = (message.get("usage") if isinstance(message, dict) else None) or result.get("usage") or {}
    parts = [usage.get(key) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
    if any(not isinstance(part, int) for part in parts):
        run["problems"].append("usage lacks uncached, cache creation or cache read input")
    else:
        run["input_total"] = sum(parts)
    reply = str(result.get("result") or "").strip().strip(".!").upper()
    if result.get("is_error") or reply != "OK":
        run["problems"].append("reply was not OK")
    run["ok"] = not run["problems"]
    return run


def exit_problem(name, output):
    _, stderr, code = output
    if code is None:
        return f"{name} timed out"
    first_line = next((line for line in stderr.splitlines() if line.strip()), "")
    return f"{name} exited {code}" + (f": {redact(first_line)}" if first_line else "")


def stream_run(output):
    run = parse_stream(output[0])
    if output[2] != 0:
        run["problems"].append(exit_problem("claude", output))
        run["ok"] = False
    return run


def account_label(environment):
    return {
        "auth": "auth-token" if environment.get("ANTHROPIC_AUTH_TOKEN") else "api-key",
        "endpoint": "custom" if environment.get("ANTHROPIC_BASE_URL") else "default",
    }


def summarise_runs(record, runs, root):
    inits = [run["init"] for run in runs if run["init"]]
    if not inits:
        record["unavailable"].append("no init event from any run")
        return
    if len({(init["model"], init["cli_version"]) for init in inits}) > 1:
        record["unavailable"].append("runs disagree on model or CLI version")
    record["cli_version"] = inits[0]["cli_version"]
    record["model"] = inits[0]["model"]
    record["tools"] = sorted(set.intersection(*(set(init["tools"]) for init in inits)))
    candidate = ("ai-setup", str((root / "plugin").resolve()))
    plugins_per_run = [init.pop("plugins") for init in inits]
    record["candidate_plugin_loaded"] = all(candidate in plugins for plugins in plugins_per_run)
    record["foreign_plugins"] = max(sum(plugin != candidate for plugin in plugins) for plugins in plugins_per_run)
    with_init = [run for run in runs if run["init"]]
    record["session_start_hooks"] = {"seen": min(run["hooks"]["seen"] for run in with_init),
                                     "failed": sum(run["hooks"]["failed"] for run in with_init)}


def build_record(context_output, stream_outputs, root, config_dir, account, unverified_inputs=()):
    context_text, context_err, context_code = context_output
    record = {
        "schema": 1,
        "profile": PROFILE,
        "account": account,
        "source": {"kind": "candidate-overlay", **candidate_identity(root)},
        "expected": expected_identities(root),
        "problems": [],
        "unavailable": [],
        "unverified_inputs": list(unverified_inputs),
        "unmeasured_profiles": list(UNMEASURED_PROFILES),
    }
    diagnostics = context_text + context_err + "".join(err for _, err, _ in stream_outputs)
    if SETTINGS_REJECTED in diagnostics.lower():
        record["problems"].append("candidate settings rejected by the CLI")
    context = parse_context(context_text, root, config_dir) if context_code == 0 else None
    if context_code != 0:
        record["unavailable"].append(exit_problem("/context", context_output))
    elif context is None:
        record["unavailable"].append("/context output not recognised")
    elif context["unreadable"]:
        record["unavailable"].append(f"/context token counts unreadable: {', '.join(context['unreadable'])}")
    record["context"] = context
    runs = [stream_run(output) for output in stream_outputs]
    record["runs"] = runs
    good = [run["input_total"] for run in runs if run["ok"]]
    record["input_total_median"] = statistics.median(good) if good else None
    for index, run in enumerate(runs, 1):
        for problem in run["problems"]:
            record["unavailable"].append(f"run {index}: {problem}")
    summarise_runs(record, runs, root)
    return record


def within(value, reference, tolerance):
    return value <= reference + max(tolerance["min_tokens"], reference * tolerance["ratio"])


def context_measured(record):
    context = record.get("context")
    return bool(context) and not context.get("unreadable")


def candidate_findings(record, runs_required):
    fails, insufficient = list(record["problems"]), list(record["unavailable"])
    unverified = list(record.get("unverified_inputs", []))
    expected, context = record["expected"], record.get("context")
    if context:
        missing_memory = sorted(set(expected["memory"]) - set(context["memory"]))
        if missing_memory:
            fails.append(f"instructions not loaded: {', '.join(missing_memory)}")
        for kind in ("skills", "agents"):
            loaded = set(context[f"user_{kind}"])
            missing = sorted(set(expected[kind]) - loaded)
            foreign = ["User"] * len(loaded - set(expected[kind])) + context.get(f"other_{kind}", [])
            if missing:
                fails.append(f"{kind} not loaded: {', '.join(missing)}")
            if foreign:
                by_source = ", ".join(f"{source} {foreign.count(source)}" for source in sorted(set(foreign)))
                unverified.append(f"{len(foreign)} {kind} came from outside the candidate ({by_source})")
        if context["foreign_memory"]:
            unverified.append(f"{context['foreign_memory']} instruction files came from outside the candidate")
    if "tools" in record:
        if not record["candidate_plugin_loaded"]:
            unverified.append("ai-setup plugin did not load from the candidate checkout")
        if record.get("foreign_plugins"):
            unverified.append(f"{record['foreign_plugins']} plugins came from outside the candidate")
        hooks = record["session_start_hooks"]
        if hooks["failed"]:
            fails.append(f"{hooks['failed']} SessionStart hooks failed")
        if hooks["seen"] < len(expected["session_start_hooks"]):
            fails.append(f"SessionStart hooks ran {hooks['seen']} of {len(expected['session_start_hooks'])}")
    good_runs = sum(run["ok"] for run in record["runs"])
    if good_runs < runs_required:
        insufficient.append(f"{good_runs} of {runs_required} required runs succeeded")
    return fails, unverified, insufficient


def baseline_findings(record, baseline, runs_required):
    reference = (baseline or {}).get("profiles", {}).get(record["profile"])
    if reference is None:
        return [], [f"no baseline for profile {record['profile']}"]
    if not isinstance(reference, dict) or any(key not in reference for key in PROFILE_KEYS):
        return [], [f"baseline for profile {record['profile']} is incomplete; rebaseline"]
    fails, insufficient = [], []
    missing_tools = sorted(set(reference["tools"]) - set(record.get("tools", reference["tools"])))
    if missing_tools:
        fails.append(f"tools missing: {', '.join(missing_tools)}")
    dropped_hooks = sorted((Counter(reference["session_start_hooks"])
                            - Counter(record["expected"]["session_start_hooks"])).elements())
    if dropped_hooks:
        fails.append(f"SessionStart hooks in the baseline but not configured: {', '.join(dropped_hooks)}; "
                     "rebaseline if intended")
    drift = [key for key in ("cli_version", "model", "account")
             if record.get(key) is not None and record.get(key) != reference.get(key)]
    context = record.get("context")
    if context:
        kinds = [("memory", "memory", "memory"), ("skills", "user_skills", "skills"), ("agents", "user_agents", "agents")]
        if "cli_version" not in drift:
            kinds.append(("built-in skills", "builtin_skills", None))
        for label, loaded, kind in kinds:
            reference_kind = "builtin_skills" if kind is None else kind
            candidate = set(record["expected"][kind]) if kind else set()
            dropped = sorted(set(reference[reference_kind]) - set(context[loaded]) - candidate)
            if dropped:
                fails.append(f"{label} in the baseline but not loaded: {', '.join(dropped)}; rebaseline if intended")
    measured = sum(run["ok"] for run in record["runs"]) >= runs_required and context_measured(record)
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
        installed_env = json.loads(installed.read_text()).get("env")
    except (OSError, ValueError, AttributeError):
        installed_env = None
    installed_env = installed_env if isinstance(installed_env, dict) else {}
    if not has_auth(environment):
        for key in AUTH_KEYS:
            environment.pop(key, None)
            if isinstance(installed_env.get(key), str) and installed_env[key]:
                environment[key] = installed_env[key]
    environment["CLAUDE_CONFIG_DIR"] = str(config_dir)
    return environment


def has_auth(environment):
    return any(environment.get(key) for key in SECRET_KEYS)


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
    try:
        settings = json.loads(merged.stdout) if merged.returncode == 0 else None
    except ValueError:
        settings = None
    if not isinstance(settings, dict):
        raise CandidateError(f"candidate settings did not merge: {redact(merged.stderr)}")
    enabled_plugins = settings.get("enabledPlugins") or {}
    excludes = settings.get("claudeMdExcludes") or []
    if not isinstance(enabled_plugins, dict) or not isinstance(excludes, list):
        raise CandidateError("candidate settings have a non-object enabledPlugins or non-list claudeMdExcludes")
    enabled = sorted(name for name, on in enabled_plugins.items() if on)
    settings["enabledPlugins"] = {}
    settings["claudeMdExcludes"] = [*excludes, str(Path.home() / ".claude" / "CLAUDE.md")]
    if isinstance(settings.get("env"), dict):
        settings["env"] = {key: value for key, value in settings["env"].items() if key not in AUTH_KEYS}
    (config_dir / "settings.json").write_text(json.dumps(settings, indent=2))
    if enabled:
        return [f"candidate enables plugins the overlay does not install: {', '.join(enabled)}"]
    return []


def claude(arguments, cwd, environment, model, root, extra):
    command = ["claude", "-p", *arguments, "--no-session-persistence", "--model", model,
               "--plugin-dir", str((root / "plugin").resolve()), *extra]
    try:
        result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "", "", None
    return scrub(result.stdout, environment), scrub(result.stderr, environment), result.returncode


def scrub(text, environment):
    for key in SECRET_KEYS:
        if environment.get(key):
            text = text.replace(environment[key], "<secret>")
    return text


def live(root, runs, model, extra, unverified_inputs=()):
    if not shutil.which("claude"):
        return None, "claude CLI not found"
    with tempfile.TemporaryDirectory(prefix="context-probe-") as scratch:
        scratch = Path(scratch)
        config_dir = scratch / "config"
        overlay_notes = write_overlay(root, config_dir)
        cwd = scratch / "cwd"
        cwd.mkdir()
        environment = probe_environment(config_dir)
        if not has_auth(environment):
            return None, "no token or API key in the environment or installed settings; OAuth-only profiles are not supported"
        context_output = claude(["/context"], cwd, environment, model, root, extra)
        stream_outputs = [
            claude([PROMPT, "--output-format", "stream-json", "--verbose", "--max-turns", "1"],
                   cwd, environment, model, root, extra)
            for _ in range(runs)
        ]
        record = build_record(context_output, stream_outputs, root, config_dir, account_label(environment),
                              [*unverified_inputs, *overlay_notes])
        return record, None


def usable_baseline(baseline):
    tolerance = baseline.get("tolerance") if isinstance(baseline, dict) else None
    return (isinstance(tolerance, dict)
            and all(isinstance(tolerance.get(key), (int, float)) for key in ("ratio", "min_tokens"))
            and isinstance(baseline.get("profiles"), dict))


def load_baseline(path):
    try:
        baseline = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return baseline if usable_baseline(baseline) else None


def baseline_for_rewrite(path):
    if not Path(path).exists():
        return {"schema": 1, "tolerance": {"ratio": 0.02, "min_tokens": 500}, "profiles": {}}
    baseline = load_baseline(path)
    if baseline is None:
        raise CandidateError(f"existing baseline {Path(path).name} is unreadable; fix or delete it first")
    return baseline


def baseline_entry(record):
    return {
        "cli_version": record.get("cli_version"),
        "model": record.get("model"),
        "account": record["account"],
        "input_total_median": record["input_total_median"],
        "loaded_estimate": record["context"]["loaded_estimate"],
        "deferred_estimate": record["context"]["deferred_estimate"],
        "tools": record.get("tools", []),
        "session_start_hooks": record["expected"]["session_start_hooks"],
        "memory": record["context"]["memory"],
        "skills": record["context"]["user_skills"],
        "builtin_skills": record["context"]["builtin_skills"],
        "agents": record["context"]["user_agents"],
        "measured_on": {"head": record["source"]["head"], "dirty": record["source"]["dirty_digest"] is not None},
    }


def report(record, result, as_json, outcome=None):
    if as_json:
        print(json.dumps({"verdict": result, "record": record, **({"outcome": outcome} if outcome else {})}, indent=2))
        return
    context = record.get("context") or {}
    source = record["source"]
    print(f"context-probe: {result['status']} · {record['profile']} · candidate {source['head']}"
          + (f"+dirty {source['dirty_digest']}" if source["dirty_digest"] else ""))
    account = record.get("account") or {}
    print(f"  cli {record.get('cli_version', 'unavailable')} · model {record.get('model', 'unavailable')}"
          f" · account {account.get('auth', 'unavailable')}@{account.get('endpoint', 'unavailable')}")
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
    if outcome:
        print(f"  {outcome}")


def finish(status, message, as_json):
    if as_json:
        print(json.dumps({"verdict": {"status": status, "reason": message}}, indent=2))
    else:
        print(f"context-probe: {status} · {message}")
    return EXIT[status]


def probe_or_finish(args, unverified_inputs=()):
    try:
        record, error = live(args.root, args.runs, args.model, getattr(args, "claude_arg", []), unverified_inputs)
    except CandidateError as error:
        return None, finish("FAIL", str(error), args.json)
    if record is None:
        return None, finish("INSUFFICIENT_DATA", error, args.json)
    return record, None


def command_changed(args):
    paths = harness_changes(args.root, args.base)
    if paths is None:
        print(f"cannot resolve {args.base}; treat every path as changed")
        return 1
    print("\n".join(paths))
    return 0


def command_run(args):
    unverified_inputs = []
    if args.base:
        paths = harness_changes(args.root, args.base)
        if paths == []:
            return finish("SKIPPED", f"no harness paths changed since {args.base}", args.json)
        if any((path + "/").startswith(MARKETPLACE_PREFIX) for path in paths or []):
            unverified_inputs.append("marketplace manifest changed; the overlay loads plugin/ directly")
    record, code = probe_or_finish(args, unverified_inputs)
    if record is None:
        return code
    result = verdict(record, load_baseline(args.baseline), args.runs)
    report(record, result, args.json)
    return EXIT[result["status"]]


def command_rebaseline(args):
    try:
        baseline = baseline_for_rewrite(args.baseline)
    except CandidateError as error:
        return finish("FAIL", str(error), args.json)
    record, code = probe_or_finish(args)
    if record is None:
        return code
    result = verdict(record, None, args.runs, compare=False)
    if result["status"] != "PASS":
        report(record, result, args.json, "baseline not written; fix the problems above first")
        return EXIT[result["status"]]
    baseline["profiles"][record["profile"]] = baseline_entry(record)
    Path(args.baseline).write_text(json.dumps(baseline, indent=2) + "\n")
    return finish("PASS", f"baseline written for {record['profile']}", args.json)


def command_check(args):
    try:
        saved = json.loads(Path(args.record).read_text())
        record = saved.get("record", saved)
        result = verdict(record, load_baseline(args.baseline), args.runs)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return finish("INSUFFICIENT_DATA", f"record unreadable: {error!r}", args.json)
    report(record, result, args.json)
    return EXIT[result["status"]]


def run_count(text):
    value = int(text)
    if value < MIN_RUNS:
        raise argparse.ArgumentTypeError(f"needs at least {MIN_RUNS} runs to take a median")
    return value


def parse_args(argv):
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="candidate ai-setup checkout")
    shared.add_argument("--baseline", type=Path, default=argparse.SUPPRESS)
    shared.add_argument("--runs", type=run_count, default=argparse.SUPPRESS)
    shared.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(parents=[shared],
                                     description="Measure the first-request context the candidate ai-setup harness costs.")
    commands = parser.add_subparsers(dest="command", required=True)
    changed = commands.add_parser("changed", parents=[shared], help="list harness paths changed since a base")
    changed.add_argument("--base", default="origin/main")
    for name, text in (("run", "live probe and baseline check"), ("rebaseline", "live probe, then write the baseline")):
        sub = commands.add_parser(name, parents=[shared], help=text)
        sub.add_argument("--model", default="opus")
        if name == "run":
            sub.add_argument("--claude-arg", action="append", default=[], help="extra claude flag, repeatable")
            sub.add_argument("--base", help="skip unless harness paths changed since this ref")
    check = commands.add_parser("check", parents=[shared], help="check a saved --json record offline")
    check.add_argument("record", type=Path)
    args = parser.parse_args(argv)
    for name, default in (("root", ROOT), ("baseline", BASELINE), ("runs", MIN_RUNS), ("json", False)):
        if not hasattr(args, name):
            setattr(args, name, default)
    args.root = args.root.resolve()
    return args


def main(argv=None):
    args = parse_args(argv)
    handlers = {"changed": command_changed, "run": command_run, "rebaseline": command_rebaseline, "check": command_check}
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
