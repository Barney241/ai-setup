---
name: slack
description: Use when posting, drafting, or reading Slack for the Steller workspace, or when you need a channel or person's Slack id.
---

# Slack (Steller workspace)

Workspace: `stellerstoriesapp.slack.com`. Links look like
`https://stellerstoriesapp.slack.com/archives/<channel id>/p<ts>`.

## Tools

- Slack MCP plugin `slack@claude-plugins-official` is off globally and on only in
  print-api-v2's `.claude/settings.json`. Load its tools with `ToolSearch "slack"`.
  If they are missing, say so and hand the user the text; never post another way.
- The claude.ai Slack connector (`mcp__claude_ai_Slack__*`) is read-only search.

## Posting rules

- Channels: create a **draft** unless the user said to post. DMs: send only when
  the user asked to send them.
- Short and to the point: problem, evidence (numbers, time window), the ask.
  Mention people with `<@USERID>`.
- Messages sent on the user's behalf start with `🤖 (posted for Pavel by Claude)`.

## Channels and people

Ids for known channels and people (and the note that Grafana alert contact points post through webhooks, so their channels are not visible from Grafana): [references/directory.md](references/directory.md); load it when you need one. Look up a new channel id with `slack_read_channel` (limit 1 shows the name) and `slack_search_channels` (purpose), add it to that file, then `ai-setup push`. User ids also live in `~/.config/ai-setup/slack-users.json` (`{"<github login or name>": "<slack id>"}`); add new ones there.
