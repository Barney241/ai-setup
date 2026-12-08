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

## Channels

| Id | Name | Use |
|---|---|---|
| `GTCGKLVB6` | #devs (private) | Dev team: platform (web, iOS, Android) and backend reports |
| `C04N06N7RMZ` | alerts channel | Grafana alert messages the user forwards for triage |
| `C04TWMVA9JA` | unresolved | Bug and verification threads |
| `C0BMQ7YRFMH` | unresolved | Often linked |
| `C019PMW7E7R` | unresolved | |
| `C0CGA4VST35` | unresolved | |
| `G015YKB34KZ` | unresolved (private) | |
| `C0CNM5VR2DB` | unresolved | |
| `C077R5DBT4Z` | unresolved | |
| `C0B22DL6LFN` | unresolved | |
| `C09NYB6PUQJ` | unresolved | |
| `C01H5K829J8` | unresolved | |
| `CL195EH7F` | unresolved | |
| `C03R09E0KMZ` | unresolved | |
| `CL3L25F2L` | unresolved | |
| `C04DS5FJ3QB` | unresolved | |

When Slack tools are loaded and a row says "unresolved", look the id up and
replace it with the channel name and purpose, then `ai-setup push`.

Grafana alert contact points (Steller BE Critical, Steller BE Warning,
Infrastructure, monitoring-alerts-frontend) post through incoming webhooks, so
their channels are not visible from Grafana.

## People

User ids live in `~/.config/ai-setup/slack-users.json`
(`{"<github login or name>": "<slack id>"}`); add new ones there.

| Person | Role | Slack id |
|---|---|---|
| Adam Trn (`AdamTrn`) | Backend dev | `U07UFLU6R99` |
| Jindřich Jakubíčka | Infra owner (cluster, Elasticsearch, add-ons) | look up, then add to the json |
