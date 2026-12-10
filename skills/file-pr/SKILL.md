---
name: file-pr
description: Use when asked to file, open, or create a PR.
---

# File PR

Before filing, check whether a PR for this branch already exists. Review the
diff locally against the base branch (usually `origin/main`) to make sure its
contents match the goal.

Repo settings come from `.agents/ai-setup.md` (`## Pull requests`) when it
exists: base branch, draft policy, ticket pattern, title convention, a pre-PR
review command. Preflight:

- Not on the base branch. Stage by explicit path and read
  `git diff --stat` for unrelated files.
- A ticket pattern is configured: take the ticket from the branch name. If
  none is found, ask. Never guess one.
- Run the repo's checks (`prove`) and its pre-PR review command, if any —
  unless they already passed on this exact HEAD in the current session. Fix
  once; if a gate is still red, report instead of filing.
- If the repo ships its own `open-pr` skill, follow that instead.
- Use `.github/pull_request_template.md` when the repo has one. Otherwise
  follow the global PR description format: why, up to 5 bullets, the `prove`
  Report block, one review line.
- The description reports only checks that actually ran.

PR titles usually become commit messages, so follow the repository's title
conventions. Look at recently merged PRs and Git history for examples. Prefer a
concise, human-readable title that explains why the change matters:

BAD

> ❌ perf(server): negotiate permessage-deflate on the websocket

GOOD

> ✅ perf(server): cut websocket frame size by 70%+ with gzipping

Open the description with a simple explanation of the problem based on the
user's original prompt, then briefly explain the solution. Do not lead with an
implementation inventory:

BAD

> ❌ Removed implicit workspace carry-over from every "new thread" entry point (cmd+n / cmd+shift+o, sidebar v1/v2 buttons, command palette). New threads inherit only the project from context; branch, worktree, and env mode always come from the configured defaults. Deleted buildContextualThreadOptions, startNewThreadInProjectFromContext, and the v1 sidebar's seed-context machinery.

GOOD

> ✅ My "new worktree" default was ignored when starting new threads on existing worktrees. Super unintuitive. Now your preferences always apply.

End the description with the public model name and harness that made the
changes, for example `Created with <model> in <harness>.` Include subagent
models that wrote part of the change. Use the model name the harness reports.
If model identity is unavailable, name the harness without guessing a model.

Before submission, check the title, description, quotes, and attachments for
secrets and private details.

Open a real PR rather than a draft so review bots run, unless the repo's
draft policy says draft first. If `gh pr create` fails
because the GraphQL rate limit is used up, open it through REST with
`gh api repos/<owner>/<repo>/pulls -f title=... -f head=... -f base=... -F body=@<file>`. If the user also asked
to babysit it, continue with the `babysit-pr` skill.

Do not post a follow-up PR comment unless it serves the user's request. When a
comment is needed, use the `leaving-pr-comments` skill.
