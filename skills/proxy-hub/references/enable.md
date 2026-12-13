# Turning the hub on

Load only when the user asks to enable the hub.

Nothing below is done until the user asks for it.

1. Create the agenix secret with `MANAGEMENT_PASSWORD` and
   `CLIPROXY_HUB_OBSERVER_KEY`, two different long random values.
2. In infinity-lab, turn the hub on for the home server, then deploy.
3. The user signs each account in on the server and opens the dashboard with
   the management key: add users, assign accounts, issue keys.
4. Put the observer key in `~/.config/ai-setup/hub-observer-key` (mode 600) on
   each host, set `programs.ai-setup.hub.url`, and run `ai-setup sync`. That
   registers the MCP server for Claude, Codex and Antigravity.
5. Run `ai-setup hub health`. It must report `soonest-reset`, session affinity
   on, and no warnings.
6. Point one client at the hub with its own hub key and watch
   `recent-requests` before moving anything else over.
