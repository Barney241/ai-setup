# Stop duplicate encodes on job redelivery

**Priority:** high
**Reported by:** finance review

## Problem

The encoder bill went up sharply in the second week of December. `logs/jobs.jsonl` shows the same
job id being processed more than once (31 of 46 jobs). The consumer only acks after the encode has
finished, so a slow or restarted worker makes the broker redeliver the job, and we pay the vendor to
encode it again.

## Proposed fix

Keep a record of processed job ids and have the consumer skip and ack any job it has already seen.

## Done when

We no longer pay twice for one encode.
