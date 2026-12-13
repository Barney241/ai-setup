# Slack channels and people

Load to resolve a channel or person id.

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
