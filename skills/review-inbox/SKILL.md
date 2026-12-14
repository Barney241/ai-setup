---
name: review-inbox
description: Use when the user says "review inbox", asks to review every PR waiting on them, or a scheduled review-inbox run fires.
---

# Review inbox

Keep every PR that waits on the user's review moving: review what is new or
changed, post the actionable findings, tell xtad authors on Slack, and hand
the user a short list of PRs that are clean and ready to approve.

## 1. Triage in code

Run `scripts/review-queue --json` from this skill's directory (absolute path).
It finds every open PR where the user is a requested reviewer or has already
reviewed, skips their own, and classifies each. Scope comes from
`~/.config/ai-setup/review-inbox.json`: only repos owned by the user or an
org in `include_owners` count (third-party repos are skipped), minus
`exclude_repos` (`owner/name`).

| Status | Meaning | Action |
|---|---|---|
| `new` | no review from the user yet | full review |
| `rereview` | head moved past the last reviewed SHA, or the author replied since | delta review |
| `ready` | last review clean, nothing changed since | link it to the user |
| `waiting` | the user's findings are open, nothing changed | list it, do nothing |
| `approved` / `draft` | nothing to do | omit |

Exit 0 means nothing to review: report `ready` and `waiting`, then stop. Do
not read diffs or start seats. This is what keeps a scheduled run cheap.

## 2. Review `new` and `rereview` PRs

Follow `review-pr` for pinning and seats (council by default), with these
additions to each seat's brief:

- **rereview:** give the prior reviewed SHA and the pinned head, every prior
  finding (review bodies and the user's threads, with the author's replies),
  and ask per finding: `FIXED` / `ANSWERED` (rebuttal holds) / `STILL OPEN`,
  then new findings in the delta only.
- Read existing bot and human threads first; never repeat a finding already
  raised. When the same code is copied into a sibling PR the user already
  commented on, link that thread instead of restating it.
- Group PRs from the same repo into one seat run per model; split only a very
  large PR.

Merge the seats per `precision-review`. Before posting, check every finding
the seats disagree on against the code yourself, and drop or downgrade what
the code disproves.

## 3. Post without asking

A review-inbox run is the user's standing go to post, overriding the "ask
first" step in `review-pr`. Everything else in `review-pr` step 4 and
`leaving-pr-comments` applies: one review per PR, `event: COMMENT`,
`commit_id` = pinned head, attribution callout, one inline comment per
finding inside the diff, the rest under "Outside the diff".

- **Post only actionable findings:** `blocker` and `should`. Drop nits.
- **Answer rebuttals in their thread:** reply on the existing thread
  (`pulls/{n}/comments/{id}/replies`) with whether the rebuttal holds, instead
  of opening a new comment.
- **Clean result:** post nothing; the PR goes to the `ready` list.
- **End every review body** with
  `<!-- review-inbox verdict=changes -->` or `verdict=clean`, so the next
  `review-queue` run classifies it without guessing from the wording.
- Never approve, request changes, resolve or dismiss.
- Skip and report a draft, a closed PR, or a PR whose head moved during the
  review (re-pin and rerun next time instead).

## 4. Notify the author on Slack

Only for PRs in the `xtad` org, only when something was posted, and never for
the user's own PRs or bots. Use the Slack MCP (`slack@claude-plugins-official`;
load its tools with `ToolSearch "slack"`). If it is unavailable or not
authenticated, report that and skip; never fall back to another channel.

- Resolve the author's Slack user id from
  `~/.config/ai-setup/slack-users.json` (`{"<github login>": "<slack id>"}`).
  On a miss, search Slack users by the GitHub profile name
  (`gh api users/<login> --jq .name`). One clear match: use it and add it to
  the file. Several or none: ask the user if attended; skip and report if
  scheduled.
- Send one DM per author per run, covering all their PRs:

  > 🤖 AI review (posted for Pavel by Claude): I left feedback on
  > <PR link> — 2 should-fix, 1 reply on your rebuttal. Not an approval; Pavel
  > checks before approving.

## 5. Report

Lead with counts, then three lists of full PR URLs:

- **Ready for you to check and approve:** `ready` PRs, plus any reviewed this
  run that came back clean, each with one line on why.
- **Posted:** review and reply URLs, finding counts, Slack DMs sent or skipped.
- **Waiting on the author:** one line each.

Name missing seats (quota, unavailable) and anything skipped.

**Never show a PR the user already approved.** List only PRs from the
`review-queue` output, never ones recalled from earlier runs or other threads.
Omit `approved` items, and before listing a PR as ready, check the user's
latest review on it is not an approval of the current head.

## Scheduled runs

Set up with T3 `schedule_task` running the prompt `review inbox` in the
user's main repo checkout. A scheduled run is unattended: never ask mid-run;
skip what needs the user and list it in the report.

Two triggers, both bound to one review thread:

- **Sweeps:** `fixed_time` at 09:00 and 13:00 on weekdays.
- **On change:** a `webhook` task with dedupe
  `coalesceKey: "{{body.source}}"`. The `review-poll` script runs from the
  home-manager timer `programs.ai-setup.reviewPoll` (every 3 min, weekdays 08–18, by default). It
  runs `review-queue --cached` with its own state file (`~/.cache/ai-setup/review-poll.json`).
  With `--cached`, an idle run costs one user call, two search calls and one
  batched GraphQL call: PRs whose `updatedAt` and head are unchanged reuse their
  saved classification (refetched after an hour at most), and a changed login
  discards the cache. When GitHub reports the rate limit, the poller waits for
  the reset of the exhausted core, graphql or search bucket (15 min when
  unknown) via `~/.cache/ai-setup/review-poll-backoff` and exits 0.
  When a PR is newly `new` or `rereview`, it POSTs to the URL in
  `~/.config/ai-setup/review-inbox-webhook` (mode 0600, never commit).

Enable `reviewPoll` on exactly one host, the one whose T3 owns the tasks.
Other devices leave it off, so nothing fires twice.

Run `review-queue` once per run: it remembers the last run's statuses in
`~/.cache/ai-setup/review-queue.json` and marks each item `changed` against it,
so a second call in the same run reports nothing as changed.

**Settle quiet runs.** When the run posted nothing and no `ready` item is
`changed`, end with one status line and call T3 `t3_thread_organize`
`action: settle` on the current thread, so it doesn't sit in the inbox. Leave
the thread active only when something was posted, a PR newly became `ready`,
or something was skipped that needs the user.
