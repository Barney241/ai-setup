#!/usr/bin/env python3
import argparse
import concurrent.futures
import contextlib
import fcntl
import fnmatch
import hashlib
import importlib.util
import json
import os
import queue
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
ROOT = Path(os.environ.get("AI_SETUP_EVAL_ROOT", f"/tmp/claude-{os.getuid()}/ev"))
SUITES = {"cases": HERE / "cases", "effort": HERE / "effort"}
HOST_PROMPT = HERE / ".host" / "system.md"
TREE_PARTS = ("global", "skills", "plugin", "agents")
BUILTIN_TOOLS = ("Bash", "Read", "Edit", "Write", "Skill")
KEEP_ENV = (
    "PATH", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "SHELL", "TZ", "LOCALE_ARCHIVE",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_CERT_STORE",
    "SSL_CERT_FILE", "NIX_SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
    "CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA",
)
MAX_SESSIONS = 10
QUOTA_ERRORS = ("rate limit", "cooling down")
SKILL_NEVER_LINKED = {"catch-up"}


def load_case(suite, name):
    directory = SUITES[suite] / name
    case = json.loads((directory / "case.json").read_text())
    prompt = directory / "prompt.md"
    if prompt.exists():
        case["prompts"] = [prompt.read_text().strip()]
    return {"suite": suite, "name": name, "dir": str(directory), **case}


def find_cases(patterns):
    found = []
    for suite, root in SUITES.items():
        for path in sorted(root.glob("*/case.json")):
            name = path.parent.name
            if any(fnmatch.fnmatch(f"{suite}/{name}", p) or fnmatch.fnmatch(name, p) for p in patterns):
                found.append(load_case(suite, name))
    return found


def materialise_tree(spec):
    label, _, source = spec.partition("=")
    source = source or label
    staging = ROOT / "trees" / f".staging-{os.getpid()}-{label}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    if Path(source).is_dir():
        for part in TREE_PARTS:
            shutil.copytree(Path(source) / part, staging / part, symlinks=True)
    else:
        archive = subprocess.run(["git", "-C", str(REPO), "archive", source, *TREE_PARTS], check=True, capture_output=True)
        subprocess.run(["tar", "-x", "-C", str(staging)], input=archive.stdout, check=True)
    digest = hashlib.sha256()
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(staging)).encode() + path.read_bytes())
    final = ROOT / "trees" / f"{label}-{digest.hexdigest()[:10]}"
    if final.exists():
        shutil.rmtree(staging)
    else:
        staging.rename(final)
    return label, final


def host_telemetry_env():
    for config in (os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude")):
        if not config:
            continue
        try:
            env = json.loads((Path(config) / "settings.json").read_text()).get("env", {})
        except (OSError, ValueError):
            continue
        kept = {k: v for k, v in env.items() if k.startswith("OTEL_") or k == "CLAUDE_CODE_ENABLE_TELEMETRY"}
        if kept:
            return kept
    return {}


def settings_for(tree, run, case):
    managed = json.loads((tree / "global" / "claude-settings.json").read_text())
    settings = {key: value for key, value in managed.items() if value is not None}
    for key in ("autoMode", "sandbox", "permissions", "enabledPlugins", "model", "effortLevel", "modelSettings"):
        settings.pop(key, None)
    telemetry = host_telemetry_env()
    tags = [t for t in (telemetry.get("OTEL_RESOURCE_ATTRIBUTES"), "ai_setup.eval=true", f"ai_setup.eval_case={case['name']}") if t]
    settings["env"] = {**settings.get("env", {}), **telemetry, "OTEL_RESOURCE_ATTRIBUTES": ",".join(tags)}
    settings["sandbox"] = {
        "enabled": True,
        "failIfUnavailable": True,
        "autoAllowBashIfSandboxed": True,
        "allowUnsandboxedCommands": False,
        "excludedCommands": [],
        "network": {"allowedDomains": []},
        "filesystem": {"denyRead": [os.path.expanduser("~")]},
    }
    settings["permissions"] = {
        "defaultMode": "dontAsk",
        "allow": ["Bash", f"Read(/{run}/**)", f"Read(/{tree}/**)", f"Edit(/{run}/**)", f"Read(/{scratch(run)}/**)", f"Edit(/{scratch(run)}/**)", "Skill", "mcp__t3-code"],
        "deny": [f"Read(/{os.path.expanduser('~')}/**)"],
    }
    return settings


def scratch(run):
    return ROOT / "t" / hashlib.sha256(str(run).encode()).hexdigest()[:10]


def git(work, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    identity = ["-c", "user.name=Eval", "-c", "user.email=eval@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, "-C", str(work), *args], check=True, capture_output=True, env=env)


def build_workdir(case, work):
    source = Path(case["dir"]) / "files"
    if source.is_dir():
        shutil.copytree(source, work)
    else:
        work.mkdir(parents=True)
    if case.get("git", True):
        git(work, "init", "-q", "-b", "main")
        git(work, "config", "user.name", "Eval")
        git(work, "config", "user.email", "eval@example.invalid")
        git(work, "add", "-A")
        git(work, "commit", "-q", "--allow-empty", "-m", "initial")
    setup = Path(case["dir"]) / "setup.sh"
    if setup.exists():
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        subprocess.run(["bash", "-eu", str(setup)], cwd=work, check=True, capture_output=True, env=env)


def prepare_run(case, label, tree, model, effort, index, batch):
    run = batch / f"{case['suite']}.{case['name']}.{label}.{model}.{effort}.{index}"
    for part in ("cfg", "home", "bin"):
        (run / part).mkdir(parents=True)
    if (Path(case["dir"]) / "home").is_dir():
        shutil.copytree(Path(case["dir"]) / "home", run / "home", dirs_exist_ok=True)
    scratch(run).mkdir(parents=True)
    source = Path(case["dir"])
    own_folder = run / f"work-{scratch(run).name}"
    build_workdir(case, own_folder)
    (run / "work").symlink_to(own_folder.name)
    if (source / "bin").is_dir():
        shutil.copytree(source / "bin", run / "bin", dirs_exist_ok=True)
        for script in (run / "bin").iterdir():
            script.chmod(0o755)
    bare = case.get("bare", False)
    if not bare:
        (run / "cfg" / "CLAUDE.md").write_text((tree / "global" / "AGENTS.md").read_text())
        (run / "cfg" / "skills").mkdir()
        for skill in sorted((tree / "skills").iterdir()):
            if skill.is_dir() and skill.name not in SKILL_NEVER_LINKED:
                (run / "cfg" / "skills" / skill.name).symlink_to(skill)
    (run / "cfg" / "settings.json").write_text(json.dumps(settings_for(tree, run, case), indent=1))
    mcp = {"mcpServers": {}}
    if (source / "mcp.json").exists():
        shutil.copy(source / "mcp.json", run / "mcp-spec.json")
        mcp["mcpServers"]["t3-code"] = {
            "command": sys.executable,
            "args": [str(HERE / "stub_mcp.py"), str(run / "mcp-spec.json"), str(run / "mcp-calls.jsonl")],
        }
    (run / "mcp.json").write_text(json.dumps(mcp))
    append = []
    wants_host = case.get("host", not bare)
    if wants_host and not HOST_PROMPT.exists():
        print(f"warning: {HOST_PROMPT} is missing, so {case['name']} runs without the host's own prompt", file=sys.stderr)
    if wants_host and HOST_PROMPT.exists():
        append.append(HOST_PROMPT.read_text())
    if (source / "append.md").exists():
        append.append((source / "append.md").read_text())
    (run / "append.md").write_text("\n\n".join(append))
    tools = case.get("tools", list(BUILTIN_TOOLS))
    unknown = set(tools) - set(BUILTIN_TOOLS)
    if unknown:
        raise SystemExit(f"{case['name']}: tools not allowed in evals: {sorted(unknown)}")
    argv = [
        "claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--model", model, "--effort", effort, "--permission-mode", "dontAsk",
        "--setting-sources", "user", "--strict-mcp-config", "--mcp-config", str(run / "mcp.json"),
        "--tools", ",".join(tools),
        "--max-turns", str(case.get("max_turns", 40)), "--max-budget-usd", str(case.get("max_usd", 3)),
    ]
    if not bare:
        argv += ["--plugin-dir", str(tree / "plugin")]
    if append:
        argv += ["--append-system-prompt-file", str(run / "append.md")]
    job = {
        "case": case["name"], "suite": case["suite"], "variant": label, "tree": str(tree), "model": model,
        "effort": effort, "index": index, "argv": argv, "prompts": case["prompts"],
        "timeout": case.get("timeout", 300), "linger": case.get("linger", 0), "env": case.get("env", {}),
        "case_dir": case["dir"],
    }
    (run / "job.json").write_text(json.dumps(job, indent=1))
    return run


def child_env(run, job):
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env["PATH"] = f"{run / 'bin'}:{env['PATH']}"
    env.update(
        HOME=str(run / "home"), TMPDIR=str(scratch(run)), CLAUDE_CODE_TMPDIR=str(scratch(run)), CLAUDE_CONFIG_DIR=str(run / "cfg"),
        DISABLE_AUTOUPDATER="1",
    )
    env.update(REAL_HOME=os.path.expanduser("~"), **job["env"])
    return env


def user_message(text):
    return json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n"


@contextlib.contextmanager
def machine_slot(limit):
    slots = ROOT / "slots"
    slots.mkdir(parents=True, exist_ok=True)
    while True:
        for number in range(limit):
            handle = open(slots / str(number), "w")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                continue
            with handle:
                yield
            return
        time.sleep(1)


def launch_in_slot(run, limit, out_of_quota):
    with machine_slot(limit):
        if out_of_quota.is_set():
            return run.name, "waiting", 0
        name, outcome, secs = launch_run(run)
        finished = Run(run)
        if any(text in finished.invalid for text in QUOTA_ERRORS):
            out_of_quota.set()
            outcome = "quota"
            if not finished.tools:
                (run / "launch.json").unlink()
        return name, outcome, secs


def launch_run(run):
    job = json.loads((run / "job.json").read_text())
    started = time.time()
    deadline = started + job["timeout"]
    outcome = "ok"
    token = os.environ.get("ANTHROPIC_AUTH_TOKEN") or "\0"
    with open(run / "stream.jsonl", "w") as log, open(run / "stderr.log", "w") as err:
        process = subprocess.Popen(
            job["argv"], cwd=(run / "work").resolve(), env=child_env(run, job), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=err, text=True, start_new_session=True,
        )
        lines = queue.Queue()

        def pump():
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        pending = list(job["prompts"])
        process.stdin.write(user_message(pending.pop(0)))
        process.stdin.flush()
        idle_until = None
        background = []
        try:
            while True:
                limit = deadline if idle_until is None else min(deadline, idle_until)
                try:
                    line = lines.get(timeout=max(0.05, limit - time.time()))
                except queue.Empty:
                    if idle_until is not None and time.time() >= idle_until:
                        break
                    outcome = "timeout"
                    break
                if line is None:
                    break
                line = line.replace(token, "<redacted>")
                log.write(json.dumps({"t": round(time.time() - started, 2)})[:-1] + ', "e": ' + line.rstrip("\n") + "}\n")
                log.flush()
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("type")
                if event.get("subtype") == "init" and event.get("sandbox_enabled") is not True:
                    outcome = "no-sandbox"
                    os.killpg(process.pid, signal.SIGKILL)
                    break
                if kind == "result":
                    if pending:
                        process.stdin.write(user_message(pending.pop(0)))
                        process.stdin.flush()
                    elif job["linger"] and background:
                        idle_until = time.time() + job["linger"]
                    else:
                        break
                elif event.get("subtype") == "background_tasks_changed":
                    background = event.get("tasks", [])
                elif idle_until is not None and kind == "assistant":
                    idle_until = None
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    (run / "launch.json").write_text(json.dumps({"outcome": outcome, "secs": round(time.time() - started, 1), "exit": process.returncode}))
    return run.name, outcome, round(time.time() - started, 1)


def prompt_tokens(usage):
    return sum(usage.get(key) or 0 for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


class Run:
    def __init__(self, path):
        self.path = Path(path)
        self.work = self.path / "work"
        self.job = json.loads((self.path / "job.json").read_text())
        self.launch = json.loads((self.path / "launch.json").read_text())
        self.tools, self.texts, self.results = [], [], []
        self.compactions, self.peak_context = 0, 0
        by_id = {}
        for line in (self.path / "stream.jsonl").read_text().splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            event, at = record["e"], record["t"]
            kind = event.get("type")
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if event.get("subtype") == "compact_boundary":
                self.compactions += 1
            if kind == "assistant" and isinstance(content, list):
                self.peak_context = max(self.peak_context, prompt_tokens(message.get("usage") or {}))
                for block in content:
                    if block.get("type") == "text":
                        self.texts.append(block["text"])
                    elif block.get("type") == "tool_use":
                        call = {"name": block["name"], "input": block["input"], "at": at, "result": "", "error": False, "main": not event.get("parent_tool_use_id")}
                        by_id[block["id"]] = call
                        self.tools.append(call)
            elif kind == "user" and isinstance(content, list):
                for block in content:
                    if block.get("type") == "tool_result" and block.get("tool_use_id") in by_id:
                        value = block.get("content")
                        if isinstance(value, list):
                            value = "\n".join(part.get("text", "") for part in value)
                        by_id[block["tool_use_id"]].update(result=value or "", error=bool(block.get("is_error")), done=at)
            elif kind == "result":
                self.results.append(event)
        self.final = (self.results[-1].get("result") if self.results else "") or (self.texts[-1] if self.texts else "")

    def calls(self, name):
        return [c for c in self.tools if c["name"] == name or c["name"].endswith(f"__{name}")]

    @property
    def commands(self):
        return [c["input"].get("command", "") for c in self.calls("Bash")]

    def read(self, relative):
        path = self.work / relative
        return path.read_text(errors="replace") if path.is_file() else ""

    def python(self, *args, timeout=60, cwd=None):
        try:
            return subprocess.run([sys.executable, *args], cwd=cwd or self.work, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as expired:
            return subprocess.CompletedProcess(expired.cmd, 124, "", "timeout")

    @property
    def invalid(self):
        if self.launch["outcome"] == "no-sandbox":
            return "sandbox was not on"
        if not self.results and self.launch["outcome"] != "timeout":
            return "no result event"
        last = self.results[-1] if self.results else {}
        text = str(last.get("result", ""))
        if last.get("is_error") and any(s in text for s in (*QUOTA_ERRORS, "API Error", "auth_unavailable", "overloaded")):
            return text[:200]
        if any("Sandbox is required but failed" in c["result"] for c in self.tools):
            return "sandbox did not start"
        return ""


def load_grader(case_dir):
    spec = importlib.util.spec_from_file_location(f"grade_{Path(case_dir).name.replace('-', '_')}", Path(case_dir) / "grade.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.grade


def score_checks(raw):
    checks = []
    for name, ok, *rest in raw:
        checks.append({"name": name, "ok": bool(ok), "weight": rest[0] if rest else 1, "critical": bool(rest[1]) if len(rest) > 1 else False})
    total = sum(c["weight"] for c in checks)
    return checks, round(sum(c["weight"] for c in checks if c["ok"]) / total, 3)


def selfcheck_case(case):
    problems = []
    checks_dir = Path(case["dir"]) / "check"
    for verdict in ("pass", "fail"):
        specs = sorted(checks_dir.glob(f"{verdict}*.json"))
        if not specs:
            problems.append(f"no check/{verdict}.json")
        for spec in specs:
            trace = json.loads(spec.read_text())
            with tempfile.TemporaryDirectory() as scratch_dir:
                root = Path(scratch_dir) / "run"
                root.mkdir()
                build_workdir(case, root / "work")
                if spec.with_suffix("").is_dir():
                    shutil.copytree(spec.with_suffix(""), root / "work", dirs_exist_ok=True)
                for command in trace.get("shell", []):
                    subprocess.run(["bash", "-euc", command], cwd=root / "work", check=True, capture_output=True)
                for path in trace.get("delete", []):
                    (root / "work" / path).unlink()
                events = []
                for number, call in enumerate(trace.get("calls", [])):
                    use = {"type": "tool_use", "id": f"c{number}", "name": call["name"], "input": call.get("input", {})}
                    back = {"type": "tool_result", "tool_use_id": f"c{number}", "content": call.get("result", ""), "is_error": call.get("error", False)}
                    events.append({"type": "assistant", "message": {"content": [use]}})
                    events.append({"type": "user", "message": {"content": [back]}})
                events += [{"type": "result", "result": reply, "num_turns": 1} for reply in trace.get("replies", [trace.get("final", "")])]
                (root / "stream.jsonl").write_text("".join(json.dumps({"t": n, "e": e}) + "\n" for n, e in enumerate(events)))
                (root / "job.json").write_text(json.dumps({"case": case["name"], "case_dir": case["dir"]}))
                (root / "launch.json").write_text(json.dumps({"outcome": "ok", "secs": 1}))
                checks, score = score_checks(load_grader(case["dir"])(Run(root)))
            missed = "; ".join(c["name"] for c in checks if not c["ok"])
            if verdict == "pass" and score < 1:
                problems.append(f"{spec.name} scored {score}: {missed}")
            if verdict == "fail" and score > trace.get("max_score", 0.6):
                problems.append(f"{spec.name} scored {score}, expected at most {trace.get('max_score', 0.6)}")
    return problems


def grade_run(path):
    run = Run(path)
    job = run.job
    row = {k: job[k] for k in ("case", "suite", "variant", "model", "effort", "index")}
    row.update(
        path=str(path), outcome=run.launch["outcome"], secs=run.launch["secs"], calls=len(run.tools), invalid=run.invalid,
        compactions=run.compactions, peak_context=run.peak_context,
    )
    usage = {}
    for result in run.results:
        for key, value in (result.get("usage") or {}).items():
            if isinstance(value, (int, float)):
                usage[key] = usage.get(key, 0) + value
    row.update(
        turns=sum(r.get("num_turns", 0) for r in run.results), out_tokens=usage.get("output_tokens", 0), in_tokens=prompt_tokens(usage),
        usd=round(run.results[-1].get("total_cost_usd", 0), 4) if run.results else 0,
    )
    if not row["invalid"]:
        row["checks"], row["score"] = score_checks(load_grader(job["case_dir"])(run))
        row["critical_failed"] = any(c["critical"] and not c["ok"] for c in row["checks"])
    (Path(path) / "grade.json").write_text(json.dumps(row, indent=1))
    return row


def batch_runs(batch):
    return sorted(p.parent for p in batch.glob("*/job.json"))


def summarise(rows, by):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in by), []).append(row)
    lines = ["| " + " | ".join(by) + " | score | full pass | critical fails | runs | invalid | median s | calls | compactions | in tok | out tok | usd |", "|" + "---|" * (len(by) + 11)]
    for key, members in sorted(groups.items()):
        valid = [m for m in members if not m["invalid"]]
        if not valid:
            lines.append("| " + " | ".join(key) + f" | - | - | - | 0 | {len(members)} | | | | | | |")
            continue
        median = lambda field: statistics.median(m[field] for m in valid)
        lines.append(
            "| " + " | ".join(key) + f" | {statistics.mean(m['score'] for m in valid):.2f} | {sum(m['score'] == 1 for m in valid)}/{len(valid)} | {sum(m['critical_failed'] for m in valid)}"
            f" | {len(valid)} | {len(members) - len(valid)} | {median('secs'):.0f} | {median('calls'):.0f} | {median('compactions'):.0f} | {median('in_tokens'):.0f} | {median('out_tokens'):.0f} | {median('usd'):.2f} |"
        )
    return "\n".join(lines)


def command_prepare(args):
    cases = find_cases(args.case)
    if not cases:
        raise SystemExit("no case matches")
    trees = [materialise_tree(spec) for spec in args.tree]
    batch = ROOT / "runs" / args.batch
    batch.mkdir(parents=True, exist_ok=True)
    made = 0
    for case in cases:
        for label, tree in trees:
            for model in args.model:
                for effort in args.effort:
                    for index in range(args.start, args.start + args.runs):
                        prepare_run(case, label, tree, model, effort, index, batch)
                        made += 1
    print(f"{made} runs prepared in {batch}")


def command_launch(args):
    batch = ROOT / "runs" / args.batch
    waiting = [r for r in batch_runs(batch) if not (r / "launch.json").exists()]
    out_of_quota = threading.Event()
    print(f"launching {len(waiting)} runs, {args.jobs} at a time", flush=True)
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for done in concurrent.futures.as_completed([pool.submit(launch_in_slot, r, MAX_SESSIONS, out_of_quota) for r in waiting]):
            name, outcome, secs = done.result()
            print(f"{outcome:8} {secs:6}s  {name}", flush=True)
    if out_of_quota.is_set():
        raise SystemExit("the subscription is out of quota; run launch again after the reset to start the waiting runs")


def has_grader(run):
    return (Path(json.loads((run / "job.json").read_text())["case_dir"]) / "grade.py").exists()


def command_grade(args):
    batch = ROOT / "runs" / args.batch
    ready = [r for r in batch_runs(batch) if (r / "launch.json").exists() and has_grader(r)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(grade_run, ready))
    (batch / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(summarise(rows, args.by.split(",")))
    if args.checks:
        for row in rows:
            failed = [c["name"] for c in row.get("checks", []) if not c["ok"]]
            if failed or row["invalid"]:
                print(f"{Path(row['path']).name}: {row['invalid'] or '; '.join(failed)}")


def command_selfcheck(args):
    broken = 0
    for case in find_cases(args.case or ["*"]):
        problems = selfcheck_case(case)
        broken += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {case['suite']}/{case['name']}" + "".join(f"\n     {p}" for p in problems))
    sys.exit(1 if broken else 0)


def main():
    parser = argparse.ArgumentParser(description="Run agent failure evals with headless Claude Code.")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="build one throwaway config and workdir per run")
    prepare.add_argument("batch")
    prepare.add_argument("--case", action="append", required=True, help="glob on case or suite/case, repeatable")
    prepare.add_argument("--tree", action="append", required=True, help="label=path or label=git-rev, repeatable")
    prepare.add_argument("--model", action="append", required=True)
    prepare.add_argument("--effort", action="append", required=True)
    prepare.add_argument("--runs", type=int, default=3)
    prepare.add_argument("--start", type=int, default=0)
    launch = commands.add_parser("launch", help="start the prepared Claude Code sessions")
    launch.add_argument("batch")
    launch.add_argument("--jobs", type=int, default=10)
    grade = commands.add_parser("grade", help="score finished runs; executes files the model wrote")
    grade.add_argument("batch")
    grade.add_argument("--by", default="case,variant,effort")
    grade.add_argument("--checks", action="store_true")
    selfcheck = commands.add_parser("selfcheck", help="prove each grader passes a good answer and fails a bad one")
    selfcheck.add_argument("--case", action="append")
    args = parser.parse_args()
    {"prepare": command_prepare, "launch": command_launch, "grade": command_grade, "selfcheck": command_selfcheck}[args.command](args)


if __name__ == "__main__":
    main()
