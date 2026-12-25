look at this:

```
2026-11-02T08:14:03.112Z INFO  agent-server: starting (pid 1184, port 8740)
2026-11-02T08:14:03.140Z INFO  keepawake: AGENT_KEEP_AWAKE=1, requesting sleep inhibitor
2026-11-02T08:14:03.141Z DEBUG keepawake: exec systemd-inhibit --what=sleep --who=agent-server --why="agent sessions running" --mode=block sleep infinity
2026-11-02T08:14:03.188Z ERROR keepawake: inhibitor process exited early
2026-11-02T08:14:03.189Z ERROR agent-server: { _tag: 'ServiceError', service: 'keepawake',
2026-11-02T08:14:03.189Z ERROR agent-server:   cause: 'KeepAwakeInhibitorExited: sleep inhibitor exited with code 1: Failed to inhibit: Access denied as the requested operation requires interactive authentication. However, interactive authentication has not been enabled by the calling program.' }
2026-11-02T08:14:03.190Z WARN  keepawake: continuing without sleep protection
2026-11-02T08:14:03.201Z INFO  agent-server: listening on 127.0.0.1:8740
```

fix it in this config.

No questions can be answered, so decide for yourself and finish.
