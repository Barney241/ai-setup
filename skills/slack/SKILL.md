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
| `C04N06N7RMZ` | #monitoring-alerts-be-critical (private) | Grafana "Steller BE Critical" alerts the user forwards for triage |
| `C04TWMVA9JA` | #t-backend-internal (private) | Internal backend team: plans, bug and verification threads |
| `G015YKB34KZ` | #t-backend (private) | Backend team with Steller US (partner questions, `@backend` group) |
| `C0BMQ7YRFMH` | #birdie_team (private) | Birdie / partner assistant product requests (often linked) |
| `C0B22DL6LFN` | #steller-connect-development (private) | Steller Connect development with partners |
| `C0CNM5VR2DB` | #f-device-attestation | Device attestation feature (mobile contract questions) |
| `C03R09E0KMZ` | #f-moments | Moments feature |
| `C04DS5FJ3QB` | #f-analytics-service | Analytics events and service changes |
| `CL195EH7F` | #android | Android app |
| `CL3L25F2L` | #admin-tool | Admin tool |
| `C01H5K829J8` | #uptime-robot | Uptime Robot: notified when the Steller API is down |
| `C019PMW7E7R` | #appfeeedback | Positive feedback about the app |
| `C0CGA4VST35` | group DM | Ad-hoc group DM |
| `C077R5DBT4Z` | group DM | Ad-hoc group DM (partner chat costs) |
| `C09NYB6PUQJ` | group DM | Ad-hoc group DM with Jordan (product data asks) |

Look up new ids with `slack_read_channel` (limit 1 shows the name) and
`slack_search_channels` (purpose), add them here, then `ai-setup push`.

Grafana alert contact points (Steller BE Critical, Steller BE Warning,
Infrastructure, monitoring-alerts-frontend) post through incoming webhooks, so
their channels are not visible from Grafana.

## People

User ids live in `~/.config/ai-setup/slack-users.json`
(`{"<github login or name>": "<slack id>"}`); add new ones there.

| Person | Role | Slack id |
|---|---|---|
| Adam Trn (`AdamTrn`) | Backend dev | `U07UFLU6R99` |
| Jindřich Jakubička (`JindrichJakubicka`) | Infra owner (cluster, Elasticsearch, add-ons) | `U053A1X929M` |
