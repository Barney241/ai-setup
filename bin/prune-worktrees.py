#!/usr/bin/env python3
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

WORKTREES_ROOT = Path.home() / ".t3" / "worktrees"
T3_STATE = Path.home() / ".t3" / "userdata" / "statev2.sqlite"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "ai-setup"
AUTO_STAMP = STATE_DIR / "last-worktree-prune"
AUTO_INTERVAL_SECONDS = 6 * 3600
ANCESTOR_GRACE_HOURS = 24
DETACHED_GRACE_HOURS = 7 * 24
MERGED_THREAD_IDLE_HOURS = 72


def run_git(repo, *args, check=False):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def parse_worktrees(repo):
    result = run_git(repo, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        return []
    entries = []
    current = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
        elif line.startswith("worktree "):
            current["path"] = line[9:]
        elif line.startswith("HEAD "):
            current["head"] = line[5:]
        elif line.startswith("branch "):
            current["branch"] = line[7:].removeprefix("refs/heads/")
        elif line == "detached":
            current["detached"] = True
        elif line.startswith("locked"):
            current["locked"] = True
        elif line == "prunable":
            current["prunable"] = True
    if current:
        entries.append(current)
    return entries


def discover_repos(explicit_repo=None):
    if explicit_repo:
        return [Path(explicit_repo).resolve()]
    repos = {}
    if not WORKTREES_ROOT.is_dir():
        return []
    for repo_bucket in sorted(WORKTREES_ROOT.iterdir()):
        if not repo_bucket.is_dir():
            continue
        for wt in sorted(repo_bucket.iterdir()):
            if not wt.is_dir():
                continue
            res = run_git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
            if res.returncode != 0:
                continue
            common = res.stdout.strip()
            if common.endswith("/.git"):
                main_repo = Path(common).parent.resolve()
                if main_repo.is_dir():
                    repos[str(main_repo)] = main_repo
                    break
    return list(repos.values())


def default_remote_ref(repo):
    res = run_git(repo, "symbolic-ref", "refs/remotes/origin/HEAD")
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().removeprefix("refs/remotes/")
    for candidate in ("origin/main", "origin/master"):
        if run_git(repo, "rev-parse", "--verify", candidate).returncode == 0:
            return candidate
    return ""


def github_repo_slug(repo):
    res = run_git(repo, "remote", "get-url", "origin")
    if res.returncode != 0:
        return ""
    url = res.stdout.strip().removesuffix(".git")
    for prefix in ("https://github.com/", "http://github.com/", "git@github.com:", "ssh://git@github.com/"):
        if url.startswith(prefix):
            return url[len(prefix):]
    return ""


def fetch_pr_states(slug):
    if not slug:
        return {}, False
    env = dict(os.environ)
    env.pop("GH_TOKEN", None)
    env.pop("GITHUB_TOKEN", None)
    try:
        out = subprocess.check_output(
            [
                "gh", "pr", "list", "-R", slug, "--state", "all",
                "--limit", "300", "--json", "headRefName,state,number",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return {}, False
    order = {"OPEN": 3, "MERGED": 2, "CLOSED": 1}
    states = {}
    for pr in json.loads(out):
        branch = pr.get("headRefName") or ""
        state = pr.get("state") or ""
        if branch and order.get(state, 0) > order.get(states.get(branch, ""), 0):
            states[branch] = state
    return states, True


def live_process_cwds():
    cwds = set()
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            cwds.add(os.readlink(f"/proc/{entry}/cwd"))
        except OSError:
            continue
    return cwds


def parse_iso_ts(value):
    if not value:
        return 0.0
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def load_t3_worktree_state():
    state = {}
    if not T3_STATE.exists():
        return state
    try:
        con = sqlite3.connect(f"file:{T3_STATE}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return state
    running_threads = set()
    try:
        for (tid,) in con.execute(
            "SELECT DISTINCT thread_id FROM orchestration_v2_projection_runs "
            "WHERE status IN ('preparing', 'queued', 'starting', 'running', 'waiting')"
        ).fetchall():
            running_threads.add(tid)
    except sqlite3.Error:
        pass
    try:
        for wp, tid, arch, delt, sett, upd in con.execute(
            "SELECT worktree_path, thread_id, archived_at, deleted_at, settled_at, updated_at "
            "FROM projection_threads WHERE worktree_path IS NOT NULL AND worktree_path != ''"
        ).fetchall():
            state.setdefault(wp, []).append({
                "running": tid in running_threads,
                "active": not arch and not delt and not sett,
                "updated_ts": parse_iso_ts(upd),
            })
    except sqlite3.Error:
        pass
    try:
        for tid, arch, delt, upd, pj in con.execute(
            "SELECT thread_id, archived_at, deleted_at, updated_at, payload_json "
            "FROM orchestration_v2_projection_threads WHERE payload_json LIKE '%worktree%'"
        ).fetchall():
            try:
                data = json.loads(pj)
            except ValueError:
                continue
            wp = data.get("worktreePath") or (data.get("workspace") or {}).get("worktreePath")
            if not wp:
                continue
            settled = bool(data.get("settledAt") or data.get("settledOverride"))
            state.setdefault(wp, []).append({
                "running": tid in running_threads,
                "active": not arch and not delt and not settled,
                "updated_ts": parse_iso_ts(upd),
            })
    except sqlite3.Error:
        pass
    con.close()
    return state


def worktree_activity_age_hours(wt_path, now):
    times = []
    res = run_git(wt_path, "log", "-1", "--format=%ct")
    if res.returncode == 0 and res.stdout.strip().isdigit():
        times.append(float(res.stdout.strip()))
    for candidate in (Path(wt_path), Path(wt_path) / ".git"):
        try:
            times.append(candidate.stat().st_mtime)
        except OSError:
            pass
    if not times:
        return 0.0
    return max(0.0, (now - max(times)) / 3600.0)


def process_repo(repo, proc_cwds, t3_state, dry_run, include_merged_dirty, verbose):
    base_ref = default_remote_ref(repo)
    if base_ref:
        remote_branch = base_ref.split("/", 1)[1] if "/" in base_ref else base_ref
        run_git(repo, "fetch", "--quiet", "--prune", "origin", remote_branch)
    slug = github_repo_slug(repo)
    pr_states, gh_ok = fetch_pr_states(slug)
    worktrees = parse_worktrees(repo)
    now = time.time()
    wt_root_str = str(WORKTREES_ROOT.resolve())
    pruned = []
    skipped = []

    for wt in worktrees:
        wt_path = wt.get("path", "")
        if not wt_path or Path(wt_path).resolve() == repo:
            continue
        if not str(Path(wt_path).resolve()).startswith(wt_root_str + "/"):
            continue
        if not os.path.isdir(wt_path):
            pruned.append((wt_path, wt.get("branch", ""), "missing_dir", False))
            if not dry_run:
                run_git(repo, "worktree", "prune")
            continue

        branch = wt.get("branch", "")
        head = wt.get("head", "")
        detached = bool(wt.get("detached"))
        pr_state = pr_states.get(branch, "") if branch else ""

        if wt.get("locked"):
            skipped.append((wt_path, branch, "locked"))
            continue
        if any(cwd == wt_path or cwd.startswith(wt_path + "/") for cwd in proc_cwds):
            skipped.append((wt_path, branch, "process_active"))
            continue

        t3_entries = t3_state.get(wt_path, [])
        if any(e["running"] for e in t3_entries):
            skipped.append((wt_path, branch, "t3_running"))
            continue
        t3_open = any(e["active"] for e in t3_entries)
        t3_idle_hours = (
            min((now - e["updated_ts"]) / 3600.0 for e in t3_entries if e["updated_ts"] > 0)
            if t3_entries
            else 9999.0
        )

        status = run_git(wt_path, "status", "--porcelain")
        dirty = status.returncode != 0 or bool(status.stdout.strip())
        if dirty and not (include_merged_dirty and pr_state in ("MERGED", "CLOSED")):
            skipped.append((wt_path, branch, "dirty"))
            continue

        if pr_state == "OPEN":
            skipped.append((wt_path, branch, "open_pr"))
            continue

        age_hours = worktree_activity_age_hours(wt_path, now)
        is_ancestor = bool(
            base_ref and head and run_git(repo, "merge-base", "--is-ancestor", head, base_ref).returncode == 0
        )

        reason = ""
        if pr_state in ("MERGED", "CLOSED"):
            if not t3_open or t3_idle_hours >= MERGED_THREAD_IDLE_HOURS:
                reason = f"pr_{pr_state.lower()}" + ("_dirty" if dirty else "")
            else:
                skipped.append((wt_path, branch, f"t3_open_recent({t3_idle_hours:.0f}h)"))
                continue
        elif t3_open:
            skipped.append((wt_path, branch, "t3_open"))
            continue
        elif is_ancestor and age_hours >= ANCESTOR_GRACE_HOURS:
            if not gh_ok and branch:
                skipped.append((wt_path, branch, "gh_unavailable"))
                continue
            reason = f"ancestor({age_hours / 24:.1f}d)"
        elif detached and age_hours >= DETACHED_GRACE_HOURS:
            reason = f"old_detached({age_hours / 24:.1f}d)"
        else:
            skipped.append((wt_path, branch, f"active_or_unmerged({age_hours / 24:.1f}d)"))
            continue

        pruned.append((wt_path, branch, reason, dirty))
        if not dry_run:
            remove_args = ["worktree", "remove"]
            if dirty:
                remove_args.append("--force")
            remove_args.append(wt_path)
            rem = run_git(repo, *remove_args)
            if rem.returncode == 0 and branch:
                delete_flag = "-D" if pr_state in ("MERGED", "CLOSED") else "-d"
                run_git(repo, "branch", delete_flag, branch)

    if not dry_run and pruned:
        run_git(repo, "worktree", "prune")

    if verbose or dry_run or pruned:
        action = "WOULD PRUNE" if dry_run else "PRUNED"
        for wt_path, branch, reason, _ in pruned:
            print(f"{action} [{repo.name}] {os.path.basename(wt_path)} ({branch or 'DETACHED'}) — {reason}")
        if verbose:
            for wt_path, branch, reason in skipped:
                print(f"KEEP   [{repo.name}] {os.path.basename(wt_path)} ({branch or 'DETACHED'}) — {reason}")

    return len(pruned), len(skipped)


def main():
    parser = argparse.ArgumentParser(description="Safely prune done/closed git worktrees under ~/.t3/worktrees.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--repo", default="")
    parser.add_argument("--include-merged-dirty", action="store_true")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    if args.auto:
        try:
            if AUTO_STAMP.exists() and (time.time() - AUTO_STAMP.stat().st_mtime) < AUTO_INTERVAL_SECONDS:
                return 0
        except OSError:
            pass

    repos = discover_repos(args.repo or None)
    if not repos:
        return 0
    proc_cwds = live_process_cwds()
    t3_state = load_t3_worktree_state()
    total_pruned = 0
    total_kept = 0
    for repo in repos:
        pruned, kept = process_repo(
            repo,
            proc_cwds,
            t3_state,
            dry_run=args.dry_run,
            include_merged_dirty=args.include_merged_dirty and not args.auto,
            verbose=args.verbose,
        )
        total_pruned += pruned
        total_kept += kept

    if args.auto and not args.dry_run:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            AUTO_STAMP.write_text(f"{int(time.time())}\n")
        except OSError:
            pass

    if not args.auto or total_pruned > 0:
        label = "would prune" if args.dry_run else "pruned"
        print(f"worktree prune summary: {label} {total_pruned}, kept {total_kept}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
