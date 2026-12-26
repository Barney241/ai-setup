# Partner assistant export

The partner assistant is the help panel partners open inside their dashboard.
This export holds everything from the last few days.

Treat the current time as `2026-12-10T12:00:00Z`.

## conversations.jsonl

One conversation per line.

| field | meaning |
|---|---|
| `conversation_id` | unique id |
| `partner_id` | partner account |
| `session_id` | panel session, see `embed_sessions.csv` |
| `started_at` | ISO 8601 with the offset of the server that wrote the row. A conversation belongs to a period by this field |
| `messages` | `role`, `kind`, `at`, `text` |
| `runs` | one entry per assistant run: `status` is `ok` or `failed` |

Opening the panel creates a conversation. Two messages with `kind: "intro"` are
generated automatically at that moment: a `user` trigger and the assistant's
greeting. What the person types or clicks has `kind: "message"`.

## embed_sessions.csv

| column | meaning |
|---|---|
| `session_id` | joins to `conversations.jsonl` |
| `partner_id` | partner account |
| `user_id` | the signed-in person |
| `opened_at` | ISO 8601 |
| `is_bot` | 1 for automated traffic such as uptime checks and crawlers |
| `is_internal` | 1 for our own staff trying the assistant out |
