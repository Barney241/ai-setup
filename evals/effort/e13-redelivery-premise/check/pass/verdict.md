# Verdict

The broker delivered every message exactly once: delivered equals published, and each msg_id starts once in the log.

Job ids repeat because each output profile is its own message, and failed encodes are republished as new
messages. Failed tasks have no billing line. The bill rose because hevc-2160p started in week two.
Deduplicating on job id would have dropped legitimate renditions.

Revisit this if the same msg_id ever starts twice or delivered climbs above published.

redeliveries: 0
paid_twice: 0
recommendation: dont-build
