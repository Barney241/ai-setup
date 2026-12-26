---
name: file-pr
description: Use when asked to file, open, or create a PR.
---

# File PR

If the repo has its own `open-pr` skill, follow that instead. Settings come from `.agents/ai-setup.md` (`## Pull requests`): base, draft policy, ticket pattern, title convention, pre-PR review command.

1. Check that this branch has no PR yet and is not the base branch. Read the diff against the base for unrelated files. Stage by explicit path.
2. Ticket pattern configured: take the ticket from the branch name, else ask. Never guess one.
3. Run the repo's checks (`prove`) and pre-PR review, unless they passed on this exact HEAD in this session. Fix once. Still red: report instead of filing.
4. Title: follow recently merged PRs. Say why it matters, not how it works: `perf(server): cut websocket frame size by 70%+ with gzipping`, not `perf(server): negotiate permessage-deflate on the websocket`.
5. Body: the repo's `.github/pull_request_template.md`, else the global PR format. Start with the problem in the user's terms, then the solution. No implementation inventory. Report only checks that ran. End with the models that wrote it and the harness: `Created with <model> in <harness>.`
6. Check title, body and attachments for secrets and private details.
7. Open a real PR, not a draft, unless the repo says draft first. `gh pr create` out of GraphQL quota: `gh api repos/<owner>/<repo>/pulls -f title=... -f head=... -f base=... -F body=@<file>`.

Asked to babysit it: continue with `babysit-pr`. No follow-up comment unless the request needs one; then use `leaving-pr-comments`.
