# encode-worker

Takes encode jobs off the `encode` queue, hands them to the hosted encoder and waits for the result.

    python -m unittest discover -s tests

- `worker/` consumer and encoder client
- `config/broker.toml` queue settings
- `logs/jobs.jsonl` production worker log since 1 December
- `metrics/broker.txt` broker counter scrape covering the same period
- `billing.csv` line items exported from the encoder vendor
