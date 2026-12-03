#!/usr/bin/env python3
from datetime import datetime, timezone
import glob
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"
T3_STATE = Path.home() / ".t3" / "userdata" / "statev2.sqlite"
CURSOR_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "ai-setup" / "antigravity-cursors"
DEADLINE_SECONDS = 3
MAX_TEXT_CHARS = 1500
MAX_INPUT_CHARS = 1000
BATCH_SIZE = 200


def endpoint():
    for var in ("OTEL_EXPORTER_OTLP_ENDPOINT", "AI_SETUP_TELEMETRY_ENDPOINT"):
        configured = os.environ.get(var)
        if configured:
            return configured.rstrip("/")
    try:
        return json.loads(CLAUDE_SETTINGS.read_text()).get("env", {}).get("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")
    except (OSError, ValueError):
        return ""


def attribute(name, value):
    return {"key": name, "value": {"stringValue": str(value)}}


def parse_timestamp_ns(value):
    if not value:
        return str(time.time_ns())
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return str(int(dt.timestamp() * 1_000_000_000))
    except ValueError:
        return str(time.time_ns())


def log_record(body, attributes, time_ns=None):
    return {
        "timeUnixNano": time_ns or str(time.time_ns()),
        "body": {"stringValue": body},
        "attributes": [attribute(name, value) for name, value in attributes.items() if value != ""],
    }


def send_batch(target, service_records, timeout=2):
    host = socket.gethostname()
    for service, records in service_records.items():
        if not records:
            continue
        for start in range(0, len(records), BATCH_SIZE):
            chunk = records[start:start + BATCH_SIZE]
            payload = {
                "resourceLogs": [{
                    "resource": {"attributes": [attribute("service.name", service), attribute("host.name", host)]},
                    "scopeLogs": [{"logRecords": chunk}],
                }]
            }
            request = urllib.request.Request(
                f"{target}/v1/logs",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(request, timeout=timeout).read()


def is_scratch_path(cwd):
    if not cwd:
        return True
    norm = os.path.normpath(cwd)
    tmp_env = os.path.normpath(os.environ.get("TMPDIR") or "/tmp")
    for prefix in ("/tmp", "/var/tmp", tmp_env):
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    return False


def git_info(cwd):
    if not cwd or not os.path.isdir(cwd):
        return "", ""
    try:
        common = subprocess.check_output(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1,
        ).strip()
        if common.endswith("/.git"):
            project = Path(common).parent.name
        else:
            project = ""
    except (OSError, subprocess.SubprocessError):
        project = ""
    if not project:
        wt_match = re.search(r"/\.t3/worktrees/([^/]+)(?:/|$)", cwd)
        if wt_match:
            project = wt_match.group(1)
        elif not is_scratch_path(cwd):
            project = Path(cwd).name
    try:
        branch = subprocess.check_output(
            ["git", "-C", cwd, "branch", "--show-current"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        branch = ""
    return project, branch


def build_t3_conversation_index():
    index = {}
    if not T3_STATE.exists():
        return index
    try:
        connection = sqlite3.connect(f"file:{T3_STATE}?mode=ro", uri=True, timeout=2)
        rows = connection.execute(
            "SELECT pt.thread_id, pt.payload_json, t.title, p.title, p.workspace_root, "
            "lt.branch, lt.worktree_path "
            "FROM orchestration_v2_projection_provider_threads pt "
            "LEFT JOIN orchestration_v2_projection_threads t ON pt.thread_id = t.thread_id "
            "LEFT JOIN projection_projects p ON t.project_id = p.project_id "
            "LEFT JOIN projection_threads lt ON pt.thread_id = lt.thread_id "
            "WHERE pt.provider = 'antigravity'"
        ).fetchall()
    except sqlite3.Error:
        return index
    for thread_id, payload_json, title, proj_title, workspace_root, branch, worktree_path in rows:
        if not payload_json:
            continue
        try:
            payload = json.loads(payload_json)
        except ValueError:
            continue
        native_ref = payload.get("nativeThreadRef") or {}
        conv_id = str(native_ref.get("nativeId") or "")
        if not conv_id:
            continue
        project = str(proj_title or "").strip()
        if not project and workspace_root:
            project = Path(workspace_root).name
        cwd = str(worktree_path or workspace_root or "")
        index[conv_id] = {
            "thread_id": str(thread_id or ""),
            "title": str(title or "").replace("\n", " ")[:120],
            "project": project,
            "branch": str(branch or ""),
            "cwd": cwd,
        }
    return index


def t3_meta_for_conversation(conversation_id, thread_id="", t3_index=None):
    if t3_index is not None and conversation_id in t3_index:
        return t3_index[conversation_id]
    if not T3_STATE.exists():
        return {}
    try:
        connection = sqlite3.connect(f"file:{T3_STATE}?mode=ro", uri=True, timeout=1)
        if thread_id:
            row = connection.execute(
                "SELECT t.thread_id, t.title, p.title, p.workspace_root, lt.branch, lt.worktree_path "
                "FROM orchestration_v2_projection_threads t "
                "LEFT JOIN projection_projects p ON t.project_id = p.project_id "
                "LEFT JOIN projection_threads lt ON t.thread_id = lt.thread_id "
                "WHERE t.thread_id = ?",
                (thread_id,),
            ).fetchone()
            if row:
                project = str(row[2] or (Path(row[3]).name if row[3] else ""))
                return {
                    "thread_id": str(row[0] or ""),
                    "title": str(row[1] or "").replace("\n", " ")[:120],
                    "project": project,
                    "branch": str(row[4] or ""),
                    "cwd": str(row[5] or row[3] or ""),
                }
        row = connection.execute(
            "SELECT pt.thread_id, t.title, p.title, p.workspace_root, lt.branch, lt.worktree_path "
            "FROM orchestration_v2_projection_provider_threads pt "
            "LEFT JOIN orchestration_v2_projection_threads t ON pt.thread_id = t.thread_id "
            "LEFT JOIN projection_projects p ON t.project_id = p.project_id "
            "LEFT JOIN projection_threads lt ON pt.thread_id = lt.thread_id "
            "WHERE pt.provider = 'antigravity' AND pt.payload_json LIKE ? LIMIT 1",
            (f'%"{conversation_id}"%',),
        ).fetchone()
        if row:
            project = str(row[2] or (Path(row[3]).name if row[3] else ""))
            return {
                "thread_id": str(row[0] or ""),
                "title": str(row[1] or "").replace("\n", " ")[:120],
                "project": project,
                "branch": str(row[4] or ""),
                "cwd": str(row[5] or row[3] or ""),
            }
    except sqlite3.Error:
        return {}
    return {}


def clean_prompt(text):
    if not text:
        return ""
    stripped = re.sub(r"<t3_code_instructions>.*?(?:</t3_code_instructions>|$)", "", text, flags=re.S)
    match = re.search(r"<user_request>(.*?)(?:</user_request>|$)", stripped, flags=re.S)
    if match:
        stripped = match.group(1)
    else:
        stripped = re.sub(r"</?USER_REQUEST>", "", stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def load_cursor(conversation_id):
    path = CURSOR_DIR / f"{conversation_id}.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {"step": -1, "context_sent": False}


def save_cursor(conversation_id, state):
    try:
        CURSOR_DIR.mkdir(parents=True, exist_ok=True)
        (CURSOR_DIR / f"{conversation_id}.json").write_text(json.dumps(state))
    except OSError:
        pass


def context_record(conversation_id, cwd, t3_index=None, time_ns=None):
    thread_id = os.environ.get("T3CODE_THREAD_ID", "")
    meta = t3_meta_for_conversation(conversation_id, thread_id, t3_index)
    effective_cwd = cwd or meta.get("cwd", "")
    project, branch = git_info(effective_cwd)
    if not project:
        project = meta.get("project", "")
    if not branch:
        branch = meta.get("branch", "")
    if not thread_id:
        thread_id = meta.get("thread_id", "")
    title = meta.get("title", "")
    if not project and not thread_id:
        return None
    return log_record("session_context", {
        "session.id": conversation_id,
        "project": project,
        "branch": branch,
        "t3_thread_id": thread_id,
        "t3_title": title,
    }, time_ns)


def transcript_records(conversation_id, transcript_path, fallback_model, last_step, emit_tools=False):
    records = []
    max_step = last_step
    first_ts_ns = None
    if not transcript_path or not os.path.isfile(transcript_path):
        return records, max_step, first_ts_ns
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    step = json.loads(line)
                except ValueError:
                    continue
                idx = step.get("step_index")
                if not isinstance(idx, int) or idx <= last_step:
                    continue
                if idx > max_step:
                    max_step = idx
                step_type = step.get("type", "")
                ts_ns = parse_timestamp_ns(step.get("created_at", ""))
                if first_ts_ns is None:
                    first_ts_ns = ts_ns
                if step_type == "USER_INPUT":
                    prompt = clean_prompt(str(step.get("content", "")))
                    records.append(log_record("antigravity.user_prompt", {
                        "session.id": conversation_id,
                        "prompt": prompt[:MAX_TEXT_CHARS],
                        "prompt_length": str(len(prompt)),
                    }, ts_ns))
                elif step_type == "PLANNER_RESPONSE":
                    model = str(step.get("model") or fallback_model or "")
                    in_tok = int(step.get("input_tokens") or 0)
                    cache_tok = int(step.get("cache_read_tokens") or 0)
                    out_tok = int(step.get("output_tokens") or 0)
                    if model or in_tok or cache_tok or out_tok:
                        records.append(log_record("antigravity.api_request", {
                            "session.id": conversation_id,
                            "model": model,
                            "query_source": "antigravity",
                            "input_tokens": str(in_tok),
                            "cache_read_tokens": str(cache_tok),
                            "cache_creation_tokens": "0",
                            "output_tokens": str(out_tok),
                            "ttft_ms": "0",
                            "duration_ms": "0",
                        }, ts_ns))
                    content = str(step.get("content", "")).strip()
                    if content:
                        records.append(log_record("antigravity.assistant_response", {
                            "session.id": conversation_id,
                            "model": model,
                            "response": content[:MAX_TEXT_CHARS],
                        }, ts_ns))
                    if emit_tools:
                        for call_index, call in enumerate(step.get("tool_calls") or []):
                            if not isinstance(call, dict):
                                continue
                            tool_name = str(call.get("name") or "")
                            if not tool_name:
                                continue
                            tool_args = call.get("args") or {}
                            records.append(log_record("antigravity.tool_result", {
                                "session.id": conversation_id,
                                "tool_name": tool_name,
                                "tool_use_id": f"{conversation_id}:{idx}:{call_index}",
                                "success": "true",
                                "duration_ms": "0",
                                "tool_input": json.dumps(tool_args, separators=(",", ":"))[:MAX_INPUT_CHARS],
                                "error": "",
                            }, ts_ns))
    except OSError:
        pass
    return records, max_step, first_ts_ns


def handle_hook(payload, t3_index=None, emit_tools=False, timeout=2):
    target = endpoint()
    if not target:
        return 0
    conversation_id = str(payload.get("conversationId") or "")
    if not conversation_id:
        return 0
    event = str(payload.get("hookEventName") or "")
    workspace_paths = payload.get("workspacePaths") or []
    cwd = str(payload.get("cwd") or (workspace_paths[0] if workspace_paths else ""))
    cursor = load_cursor(conversation_id)
    records = {"ai-setup": [], "antigravity": []}
    first_ts_ns = None

    if event == "PostToolUse":
        cursor["hook_tools"] = True
        tool_call = payload.get("toolCall") or {}
        tool_name = str(tool_call.get("name") or "")
        tool_id = str(tool_call.get("id") or "")
        tool_args = tool_call.get("args") or {}
        error = str(payload.get("error") or "")
        records["antigravity"].append(log_record("antigravity.tool_result", {
            "session.id": conversation_id,
            "tool_name": tool_name,
            "tool_use_id": tool_id,
            "success": "false" if error else "true",
            "duration_ms": "0",
            "tool_input": json.dumps(tool_args, separators=(",", ":"))[:MAX_INPUT_CHARS],
            "error": error[:MAX_TEXT_CHARS],
        }))

    if event in ("PostInvocation", "Stop"):
        new_records, max_step, first_ts_ns = transcript_records(
            conversation_id,
            str(payload.get("transcriptPath") or ""),
            str(payload.get("modelName") or ""),
            int(cursor.get("step", -1)),
            emit_tools=emit_tools and not cursor.get("hook_tools"),
        )
        records["antigravity"].extend(new_records)
        cursor["step"] = max_step

    if event == "SessionStart" or not cursor.get("context_sent"):
        ctx = context_record(conversation_id, cwd, t3_index, first_ts_ns)
        if ctx is not None:
            records["ai-setup"].append(ctx)
            cursor["context_sent"] = True

    if event == "Stop" and (payload.get("terminationReason") == "ERROR" or payload.get("error")):
        records["antigravity"].append(log_record("antigravity.api_error", {
            "session.id": conversation_id,
            "model": str(payload.get("modelName") or ""),
            "error": str(payload.get("error") or payload.get("terminationReason") or "")[:MAX_TEXT_CHARS],
        }))

    total = len(records["ai-setup"]) + len(records["antigravity"])
    if total > 0:
        send_batch(target, records, timeout=timeout)
    if payload.get("stat"):
        cursor["mtime_ns"] = payload["stat"][0]
        cursor["size"] = payload["stat"][1]
    save_cursor(conversation_id, cursor)
    return total


def discover_transcripts():
    patterns = [
        str(Path.home() / ".t3" / "userdata" / "providers" / "antigravity" / "*" / "antigravity-acp" / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl"),
        str(Path.home() / ".gemini" / "*" / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl"),
    ]
    found = {}
    for pattern in patterns:
        for path_str in glob.glob(pattern):
            path = Path(path_str)
            try:
                conv_id = path.parents[2].name
            except IndexError:
                continue
            found[conv_id] = path
    return found


def sync_all(force_stat=False):
    target = endpoint()
    if not target:
        return 0, 0
    transcripts = discover_transcripts()
    if not transcripts:
        return 0, 0
    t3_index = build_t3_conversation_index()
    synced_sessions = 0
    synced_records = 0
    for conv_id, path in sorted(transcripts.items()):
        try:
            st = path.stat()
        except OSError:
            continue
        cursor = load_cursor(conv_id)
        if (
            not force_stat
            and cursor.get("context_sent")
            and cursor.get("mtime_ns") == st.st_mtime_ns
            and cursor.get("size") == st.st_size
        ):
            continue
        count = handle_hook(
            {
                "hookEventName": "Stop",
                "conversationId": conv_id,
                "transcriptPath": str(path),
                "cwd": "",
                "stat": (st.st_mtime_ns, st.st_size),
            },
            t3_index=t3_index,
            emit_tools=True,
            timeout=5,
        )
        if count > 0:
            synced_sessions += 1
            synced_records += count
    return synced_sessions, synced_records


def give_up(signum, frame):
    raise TimeoutError


def main():
    if len(sys.argv) == 2 and sys.argv[1] in ("--sync", "--backfill-all"):
        sessions, records = sync_all(force_stat=(sys.argv[1] == "--backfill-all"))
        if sessions > 0:
            print(f"synced {sessions} Antigravity sessions ({records} records)")
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--backfill":
        transcript_path = Path(sys.argv[2])
        conversation_id = transcript_path.parents[2].name
        handle_hook(
            {
                "hookEventName": "Stop",
                "conversationId": conversation_id,
                "transcriptPath": str(transcript_path),
                "cwd": os.getcwd(),
            },
            emit_tools=True,
            timeout=5,
        )
        return
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        print("{}")
        return
    signal.signal(signal.SIGALRM, give_up)
    signal.alarm(DEADLINE_SECONDS)
    try:
        handle_hook(payload)
    except Exception:
        pass
    finally:
        signal.alarm(0)
    print("{}")


if __name__ == "__main__":
    main()
    sys.exit(0)
